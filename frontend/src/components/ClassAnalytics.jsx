import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  Award,
  BarChart3,
  BookOpen,
  Clock,
  Download,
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

export default function ClassAnalytics() {
  const [period, setPeriod] = useState("monthly");
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [courseId, setCourseId] = useState("");
  const [courses, setCourses] = useState([]);
  const [studentId, setStudentId] = useState("");
  const [assignmentId, setAssignmentId] = useState("");
  const [practicalId, setPracticalId] = useState("");
  const [codingTestId, setCodingTestId] = useState("");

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
    [period, startDate, endDate, courseId, studentId, assignmentId, practicalId, codingTestId]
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

  if (selectedStudentId) {
    return (
      <StudentAnalytics
        studentId={selectedStudentId}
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
              <BarChart3 size={20} color="#4f46e5" /> Class Performance Analytics
            </h2>
            <p style={{ color: "var(--text-muted)", fontSize: 13, margin: "4px 0 0" }}>
              {data ? `Window: ${data.start_date} to ${data.end_date}` : "Class-wide marks, completion rates, XP distribution, and attention alerts"}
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
          <select className="form-select" value={courseId} onChange={(e) => setCourseId(e.target.value)}>
            <option value="">All My Courses</option>
            {courses.map((c) => (
              <option key={c.id} value={c.id}>{c.name}</option>
            ))}
          </select>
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
        <StatCard icon={Users} label="Students (Active)" value={s ? `${s.total_students} (${s.active_students})` : "…"} hint="Active in last 14 days" color="#2563eb" />
        <StatCard icon={Award} label="Average Class Marks" value={s ? `${s.average_class_marks}%` : "…"} hint="Includes penalty adjustments" color="#0ea5e9" />
        <StatCard icon={BookOpen} label="Assignment Completion" value={s ? `${s.assignment_completion_rate}%` : "…"} hint={s ? `Practicals: ${s.practical_completion_rate}%` : ""} color="#10b981" />
        <StatCard icon={Clock} label="Coding Test Avg Score" value={s ? `${s.coding_test_avg_score}%` : "…"} hint={s ? `Completion: ${s.coding_test_completion_rate}%` : ""} color="#f59e0b" />
        <StatCard icon={AlertTriangle} label="Needs Attention" value={s ? s.students_needing_attention_count : "…"} hint={s ? `${s.total_missed_deadlines} missed · ${s.total_late_submissions} late` : ""} color="#ef4444" />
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
                      {st.name}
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

      {/* Student-wise Comparison Table */}
      <SectionCard title="Student-Wise Performance Comparison (click a student to inspect)">
        {!data || data.student_comparison.length === 0 ? (
          <EmptyState>{loading ? "Loading comparison…" : "No student data found."}</EmptyState>
        ) : (
          <div className="table-container">
            <table className="clan-table">
              <thead>
                <tr>
                  <th>Student</th>
                  <th>XP</th>
                  <th>Avg Marks</th>
                  <th>Accuracy</th>
                  <th>Assignments</th>
                  <th>Practicals</th>
                  <th>Tests</th>
                  <th>Late / Missed</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {data.student_comparison.map((st) => (
                  <tr key={st.student_id}>
                    <td>
                      <div style={{ fontWeight: 600 }}>{st.name}</div>
                      <div style={{ fontSize: 11, color: "var(--text-muted)" }}>{st.email}</div>
                    </td>
                    <td>
                      <span style={{ fontWeight: 700, color: "var(--primary)", display: "inline-flex", alignItems: "center", gap: 3 }}>
                        <Zap size={12} /> {st.xp}
                      </span>
                    </td>
                    <td style={{ fontWeight: 600 }}>{st.average_marks}%</td>
                    <td>{st.accuracy}%</td>
                    <td>{st.assignment_completion_pct}%</td>
                    <td>{st.practical_completion_pct}%</td>
                    <td>{st.coding_test_completion_pct}%</td>
                    <td>{st.late_submissions} / {st.missed_deadlines}</td>
                    <td>
                      <button className="btn btn-outline btn-sm" onClick={() => setSelectedStudentId(st.student_id)}>
                        View Analytics
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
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
