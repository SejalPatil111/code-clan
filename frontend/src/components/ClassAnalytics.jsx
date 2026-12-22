import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  Award,
  BarChart3,
  BookOpen,
  ChevronLeft,
  ChevronRight,
  Clock,
  Download,
  FileCode2,
  Percent,
  RefreshCw,
  Users,
  Zap,
} from "lucide-react";
import { fetchCourses, fetchTeacherClassAnalytics, syncAllPenalties } from "../api";
import { BarChart } from "./AnalyticsCharts";
import { downloadAllVisibleCharts } from "./chartExport";
import ExportReportsModal from "./ExportReportsModal";
import StudentAnalytics from "./StudentAnalytics";
import { EmptyState, SectionCard, StatCard } from "./ui";
import { formatDate } from "./format";
import "./dashboard.css";

function rollSortTuple(rn) {
  if (!rn) return [2, 0, ""];
  const s = String(rn).trim();
  if (/^\d+$/.test(s)) return [0, parseInt(s, 10), s];
  return [1, 0, s.toLowerCase()];
}

const TABLE_SORTS = {
  roll_number: {
    label: "Roll Number",
    fn: (a, b) => {
      const ka = rollSortTuple(a.roll_number);
      const kb = rollSortTuple(b.roll_number);
      if (ka[0] !== kb[0]) return ka[0] - kb[0];
      if (ka[1] !== kb[1]) return ka[1] - kb[1];
      if (ka[2] !== kb[2]) return ka[2].localeCompare(kb[2]);
      return a.name.localeCompare(b.name);
    },
  },
  name: { label: "Student Name", fn: (a, b) => a.name.localeCompare(b.name) },
  xp: { label: "XP (High to Low)", fn: (a, b) => b.xp - a.xp },
  submission_pct: { label: "Submission % (High to Low)", fn: (a, b) => b.overall_submission_pct - a.overall_submission_pct },
  avg_marks: { label: "Average Marks (High to Low)", fn: (a, b) => b.average_marks - a.average_marks },
  incomplete_first: {
    label: "Incomplete / Overdue First",
    fn: (a, b) => (b.overdue_activities - a.overdue_activities) || (b.pending_activities - a.pending_activities) || (a.overall_submission_pct - b.overall_submission_pct),
  },
};

const PAGE_SIZE = 25;

export default function ClassAnalytics() {
  const [period, setPeriod] = useState("monthly");
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [courseId, setCourseId] = useState("");
  const [academicYear, setAcademicYear] = useState("");
  const [division, setDivision] = useState("");
  const [rollNumber, setRollNumber] = useState("");
  const [activityType, setActivityType] = useState("");
  const [courses, setCourses] = useState([]);
  const [studentId, setStudentId] = useState("");
  const [assignmentId, setAssignmentId] = useState("");
  const [practicalId, setPracticalId] = useState("");
  const [codingTestId, setCodingTestId] = useState("");

  const [sortBy, setSortBy] = useState("roll_number");
  const [onlyIncomplete, setOnlyIncomplete] = useState(false);
  const [page, setPage] = useState(1);

  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [syncing, setSyncing] = useState(false);
  const [showExport, setShowExport] = useState(false);
  const [selectedStudentId, setSelectedStudentId] = useState(null);
  const chartsRootRef = useRef(null);

  useEffect(() => {
    fetchCourses({ status: "active" })
      .then((rows) => setCourses(rows || []))
      .catch(() => {});
  }, []);

  const fetchData = useCallback(
    () =>
      fetchTeacherClassAnalytics({
        period,
        startDate,
        endDate,
        courseId,
        academicYear,
        division,
        rollNumber,
        activityType,
        studentId,
        assignmentId,
        practicalId,
        codingTestId,
      })
        .then((res) => {
          setData(res);
          setError(null);
        })
        .catch((err) => setError(err.message))
        .finally(() => setLoading(false)),
    [period, startDate, endDate, courseId, academicYear, division, rollNumber, activityType, studentId, assignmentId, practicalId, codingTestId]
  );

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  const load = () => {
    setLoading(true);
    fetchData();
  };

  const handleSyncPenalties = async () => {
    setSyncing(true);
    try {
      await syncAllPenalties();
      load();
    } catch (err) {
      setError(err.message);
    } finally {
      setSyncing(false);
    }
  };

  const sortedStudents = useMemo(() => {
    const raw = data?.student_comparison || [];
    const filtered = onlyIncomplete
      ? raw.filter((st) => (st.pending_activities || 0) > 0 || (st.overdue_activities || 0) > 0)
      : raw;
    return [...filtered].sort(TABLE_SORTS[sortBy].fn);
  }, [data, sortBy, onlyIncomplete]);

  const totalPages = Math.max(1, Math.ceil(sortedStudents.length / PAGE_SIZE));
  const currentPage = Math.min(page, totalPages);
  const pagedStudents = sortedStudents.slice((currentPage - 1) * PAGE_SIZE, currentPage * PAGE_SIZE);

  if (selectedStudentId) {
    return (
      <StudentAnalytics
        studentId={selectedStudentId}
        courseId={courseId ? Number(courseId) : null}
        isTeacherView={true}
        onClose={() => setSelectedStudentId(null)}
      />
    );
  }

  const s = data?.summary;
  const f = data?.filters;

  return (
    <div className="dash" ref={chartsRootRef}>
      {/* Header & Filters */}
      <div className="card">
        <div className="section-head" style={{ flexWrap: "wrap", gap: 10 }}>
          <div>
            <h2 style={{ fontSize: 20, display: "flex", alignItems: "center", gap: 8, margin: 0 }}>
              <BarChart3 size={20} color="#4f46e5" /> Overall Class Progress &amp; Performance Report
            </h2>
            <p style={{ color: "var(--text-muted)", fontSize: 13, margin: "4px 0 0" }}>
              {data ? `Window: ${data.start_date} to ${data.end_date}` : "Class-wide marks, submission percentages, XP distribution, and student-wise tracking"}
            </p>
          </div>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <button className="btn btn-outline btn-sm" onClick={handleSyncPenalties} disabled={syncing}>
              <Clock size={13} /> {syncing ? "Checking…" : "Sync Penalties"}
            </button>
            <button className="btn btn-outline btn-sm" onClick={load} disabled={loading}>
              <RefreshCw size={13} /> Refresh
            </button>
            <button className="btn btn-outline btn-sm" onClick={() => downloadAllVisibleCharts(chartsRootRef.current)}>
              <Download size={13} /> Download All Graphs
            </button>
            <button className="btn btn-primary btn-sm" onClick={() => setShowExport(true)}>
              <Download size={13} /> Export Reports
            </button>
          </div>
        </div>

        {/* Filter Bar */}
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))", gap: 8, marginTop: 12 }}>
          <select className="form-select" value={courseId} onChange={(e) => setCourseId(e.target.value)}>
            <option value="">All My Courses / Classes</option>
            {courses.map((c) => (
              <option key={c.id} value={c.id}>{c.name}</option>
            ))}
          </select>
          <select className="form-select" value={academicYear} onChange={(e) => setAcademicYear(e.target.value)}>
            <option value="">All Academic Years</option>
            {(f?.academic_years || []).map((ay) => (
              <option key={ay} value={ay}>{ay}</option>
            ))}
          </select>
          <select className="form-select" value={division} onChange={(e) => setDivision(e.target.value)}>
            <option value="">All Divisions</option>
            {(f?.divisions || []).map((div) => (
              <option key={div} value={div}>Div {div}</option>
            ))}
          </select>
          <input
            className="form-input"
            placeholder="Filter by Roll No."
            value={rollNumber}
            onChange={(e) => setRollNumber(e.target.value)}
          />
          <select className="form-select" value={activityType} onChange={(e) => setActivityType(e.target.value)}>
            <option value="">All Activity Types</option>
            <option value="coding_test">Coding Tests</option>
            <option value="assignment">Assignments</option>
            <option value="practical">Practicals</option>
          </select>
          <select className="form-select" value={period} onChange={(e) => setPeriod(e.target.value)}>
            <option value="weekly">Weekly (8 weeks)</option>
            <option value="monthly">Monthly (6 months)</option>
            <option value="custom">Custom Range</option>
          </select>
          {period === "custom" && (
            <>
              <input type="date" className="form-input" value={startDate} onChange={(e) => setStartDate(e.target.value)} />
              <input type="date" className="form-input" value={endDate} onChange={(e) => setEndDate(e.target.value)} />
            </>
          )}
          <select className="form-select" value={studentId} onChange={(e) => setStudentId(e.target.value)}>
            <option value="">All Students</option>
            {(f?.students || []).map((st) => (
              <option key={st.id} value={st.id}>{st.name}</option>
            ))}
          </select>
          <select className="form-select" value={assignmentId} onChange={(e) => setAssignmentId(e.target.value)}>
            <option value="">All Assignments</option>
            {(f?.assignments || []).map((a) => (
              <option key={a.id} value={a.id}>{a.title}</option>
            ))}
          </select>
          <select className="form-select" value={practicalId} onChange={(e) => setPracticalId(e.target.value)}>
            <option value="">All Practicals</option>
            {(f?.practicals || []).map((p) => (
              <option key={p.id} value={p.id}>{p.title}</option>
            ))}
          </select>
          <select className="form-select" value={codingTestId} onChange={(e) => setCodingTestId(e.target.value)}>
            <option value="">All Coding Tests</option>
            {(f?.coding_tests || []).map((t) => (
              <option key={t.id} value={t.id}>{t.title}</option>
            ))}
          </select>
        </div>
      </div>

      {error && <div className="auth-error">{error}</div>}

      {/* Class KPIs */}
      <div className="stat-grid">
        <StatCard icon={Users} label="Total Students" value={s ? `${s.total_students}` : "…"} hint={s ? `${s.active_students} active in 14d` : ""} color="#2563eb" />
        <StatCard icon={Clock} label="Coding Tests" value={s ? s.total_coding_tests : "…"} hint={s ? `Avg Score: ${s.coding_test_avg_score}%` : ""} color="#f59e0b" />
        <StatCard icon={BookOpen} label="Assignments" value={s ? s.total_assignments : "…"} hint={s ? `Completion: ${s.assignment_completion_rate}%` : ""} color="#10b981" />
        <StatCard icon={FileCode2} label="Practicals" value={s ? s.total_practicals : "…"} hint={s ? `Completion: ${s.practical_completion_rate}%` : ""} color="#6366f1" />
        <StatCard icon={Percent} label="Overall Submission %" value={s ? `${s.overall_submission_pct}%` : "…"} hint="Completed / Total Assigned" color="#0d9488" />
        <StatCard icon={Award} label="Average Class Perf." value={s ? `${s.average_class_marks}%` : "…"} hint="Includes penalty adjustments" color="#0ea5e9" />
        <StatCard icon={Zap} label="Total XP Distributed" value={s ? `${s.total_xp_distributed} XP` : "…"} hint="Across selected students" color="#8b5cf6" />
        <StatCard icon={AlertTriangle} label="Penalties Recorded" value={s ? s.total_penalties : "…"} hint={s ? `${s.total_missed_deadlines} missed · ${s.total_late_submissions} late` : ""} color="#ef4444" />
      </div>

      {/* Charts */}
      <div className="dash-grid-2">
        <SectionCard title="Weekly Class Submissions (Total vs Accepted)">
          <BarChart chartTitle="Weekly Class Submissions" data={data?.weekly_progress || []} labelKey="label" valueKey="submissions" secondaryKey="accepted" color="#4f46e5" secondaryColor="#10b981" />
        </SectionCard>
        <SectionCard title="Monthly Class Progress">
          <BarChart chartTitle="Monthly Class Progress" data={data?.monthly_progress || []} labelKey="label" valueKey="submissions" secondaryKey="active_students" color="#0ea5e9" secondaryColor="#f59e0b" />
        </SectionCard>
      </div>

      <div className="dash-grid-2">
        <SectionCard title="Class XP Distribution">
          <BarChart chartTitle="Class XP Distribution" data={data?.xp_distribution || []} labelKey="label" valueKey="count" color="#8b5cf6" />
        </SectionCard>

        <SectionCard title={`Students Requiring Attention (${data?.students_needing_attention?.length || 0})`}>
          {!data || data.students_needing_attention.length === 0 ? (
            <EmptyState>All students are on track.</EmptyState>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 8, maxHeight: 260, overflowY: "auto" }}>
              {data.students_needing_attention.map((st) => (
                <div
                  key={st.student_id}
                  className="list-row"
                  style={{ cursor: "pointer" }}
                  onClick={() => setSelectedStudentId(st.student_id)}
                >
                  <div>
                    <div className="title" style={{ display: "flex", alignItems: "center", gap: 6 }}>
                      {st.roll_number ? `[${st.roll_number}] ` : ""}{st.name}
                      <span className={`badge ${st.risk_level === "high" ? "badge-hard" : "badge-medium"}`}>
                        {st.risk_level}
                      </span>
                    </div>
                    <div className="meta">{st.reasons.join(" · ")}</div>
                  </div>
                  <button className="btn btn-outline btn-sm">Inspect</button>
                </div>
              ))}
            </div>
          )}
        </SectionCard>
      </div>

      {/* Detailed Student-Wise Performance Table */}
      <SectionCard
        title={`Student-Wise Performance Table (${sortedStudents.length})`}
        action={
          <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
            <label style={{ display: "inline-flex", alignItems: "center", gap: 5, fontSize: 12.5, cursor: "pointer" }}>
              <input
                type="checkbox"
                checked={onlyIncomplete}
                onChange={(e) => setOnlyIncomplete(e.target.checked)}
              />
              Incomplete / Overdue Only
            </label>
            <select className="form-select" style={{ fontSize: 12.5 }} value={sortBy} onChange={(e) => setSortBy(e.target.value)}>
              {Object.entries(TABLE_SORTS).map(([k, v]) => (
                <option key={k} value={k}>Sort: {v.label}</option>
              ))}
            </select>
          </div>
        }
      >
        {!data || pagedStudents.length === 0 ? (
          <EmptyState>{loading ? "Loading student performance…" : "No student data matches the current filters."}</EmptyState>
        ) : (
          <>
            <div className="table-container">
              <table className="clan-table">
                <thead>
                  <tr>
                    <th>Roll No.</th>
                    <th>Student Name</th>
                    <th>Total XP</th>
                    <th>Overall Sub. %</th>
                    <th>Coding Tests</th>
                    <th>Assignments</th>
                    <th>Practicals</th>
                    <th>Total Activities</th>
                    <th>Total Submissions</th>
                    <th>Pending</th>
                    <th>Overdue</th>
                    <th>Avg Marks</th>
                    <th>Last Activity Date</th>
                  </tr>
                </thead>
                <tbody>
                  {pagedStudents.map((st) => {
                    const hasOverdue = (st.overdue_activities || 0) > 0;
                    const hasPending = (st.pending_activities || 0) > 0;
                    return (
                      <tr key={st.student_id} style={hasOverdue ? { background: "#fffbeb" } : undefined}>
                        <td>
                          <button
                            type="button"
                            onClick={() => setSelectedStudentId(st.student_id)}
                            style={{
                              background: "none",
                              border: "none",
                              padding: 0,
                              cursor: "pointer",
                              fontFamily: "monospace",
                              fontWeight: 700,
                              color: st.roll_number ? "var(--primary)" : "var(--text-muted)",
                            }}
                          >
                            {st.roll_number || "—"}
                          </button>
                        </td>
                        <td>
                          <button
                            type="button"
                            onClick={() => setSelectedStudentId(st.student_id)}
                            style={{
                              background: "none",
                              border: "none",
                              padding: 0,
                              cursor: "pointer",
                              textAlign: "left",
                              fontWeight: 600,
                              color: "var(--primary)",
                            }}
                          >
                            {st.name}
                          </button>
                          <div style={{ fontSize: 11, color: "var(--text-muted)" }}>
                            {st.course_name || ""}{st.division && st.division !== "N/A" ? ` · Div ${st.division}` : ""}
                          </div>
                        </td>
                        <td>
                          <span style={{ fontWeight: 700, color: "var(--primary)", display: "inline-flex", alignItems: "center", gap: 3 }}>
                            <Zap size={12} /> {st.xp}
                          </span>
                        </td>
                        <td>
                          <span className={`badge ${st.overall_submission_pct >= 80 ? "badge-easy" : st.overall_submission_pct >= 50 ? "badge-medium" : "badge-hard"}`}>
                            {st.overall_submission_pct}%
                          </span>
                        </td>
                        <td style={{ fontFamily: "monospace", fontWeight: 600 }}>
                          {st.coding_tests_submitted}/{st.coding_tests_assigned}
                        </td>
                        <td style={{ fontFamily: "monospace", fontWeight: 600 }}>
                          {st.assignments_submitted}/{st.assignments_assigned}
                        </td>
                        <td style={{ fontFamily: "monospace", fontWeight: 600 }}>
                          {st.practicals_submitted}/{st.practicals_assigned}
                        </td>
                        <td>{st.total_assigned_activities}</td>
                        <td>{st.total_submitted_activities}</td>
                        <td style={{ fontWeight: hasPending ? 700 : 400, color: hasPending ? "#b45309" : "inherit" }}>
                          {st.pending_activities}
                        </td>
                        <td style={{ fontWeight: hasOverdue ? 700 : 400, color: hasOverdue ? "#dc2626" : "inherit" }}>
                          {st.overdue_activities || 0}
                        </td>
                        <td style={{ fontWeight: 600 }}>{st.average_marks}%</td>
                        <td style={{ fontSize: 12 }}>
                          {st.last_activity_date ? formatDate(st.last_activity_date, true) : "—"}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            {totalPages > 1 && (
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: 12, fontSize: 12.5 }}>
                <span style={{ color: "var(--text-muted)" }}>
                  Showing {(currentPage - 1) * PAGE_SIZE + 1}–{Math.min(currentPage * PAGE_SIZE, sortedStudents.length)} of {sortedStudents.length} students
                </span>
                <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
                  <button className="btn btn-outline btn-sm" disabled={currentPage <= 1} onClick={() => setPage((p) => p - 1)}>
                    <ChevronLeft size={14} /> Prev
                  </button>
                  <span>Page {currentPage} / {totalPages}</span>
                  <button className="btn btn-outline btn-sm" disabled={currentPage >= totalPages} onClick={() => setPage((p) => p + 1)}>
                    Next <ChevronRight size={14} />
                  </button>
                </div>
              </div>
            )}
          </>
        )}
      </SectionCard>

      {/* Pending & Overdue Activities */}
      <SectionCard title={`Pending & Overdue Activities (${data?.pending_overdue_activities?.length || 0})`}>
        {!data || data.pending_overdue_activities.length === 0 ? (
          <EmptyState>No pending or overdue activities.</EmptyState>
        ) : (
          <div className="table-container">
            <table className="clan-table">
              <thead>
                <tr>
                  <th>Type</th>
                  <th>Activity</th>
                  <th>Deadline</th>
                  <th>Status</th>
                  <th>Completed / Assigned</th>
                  <th>Pending</th>
                  <th>Late</th>
                </tr>
              </thead>
              <tbody>
                {data.pending_overdue_activities.map((a) => (
                  <tr key={`${a.activity_type}-${a.activity_id}`}>
                    <td style={{ textTransform: "capitalize" }}>{a.activity_type.replace("_", " ")}</td>
                    <td style={{ fontWeight: 600 }}>{a.title}</td>
                    <td style={{ fontSize: 12 }}>{a.deadline ? formatDate(a.deadline) : "No deadline"}</td>
                    <td>
                      <span className={`badge ${a.is_overdue ? "badge-hard" : "badge-medium"}`}>
                        {a.is_overdue ? "Overdue" : "Open"}
                      </span>
                    </td>
                    <td>{a.completed_count} / {a.total_assigned}</td>
                    <td style={{ fontWeight: 700 }}>{a.pending_count}</td>
                    <td>{a.late_count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </SectionCard>

      {showExport && (
        <ExportReportsModal
          students={f?.students || []}
          courseId={courseId ? Number(courseId) : null}
          courseName={courses.find((c) => String(c.id) === String(courseId))?.name || ""}
          defaultScope="class"
          onClose={() => setShowExport(false)}
        />
      )}
    </div>
  );
}
