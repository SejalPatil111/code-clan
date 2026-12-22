import { useCallback, useEffect, useState } from "react";
import {
  Award,
  BarChart3,
  BookOpen,
  CheckCircle2,
  Clock,
  Download,
  Flame,
  Percent,
  RefreshCw,
  ShieldCheck,
  Target,
  TrendingUp,
  User,
  Zap,
} from "lucide-react";
import {
  excuseStudentPenalty,
  fetchCourseStudentAnalytics,
  fetchMyCourseAnalytics,
  fetchStudentAnalytics,
  fetchTeacherStudentAnalytics,
  unexcuseStudentPenalty,
} from "../api";
import { ActivityHeatmap, AreaLineChart, BarChart, SubmissionBreakdownBar } from "./AnalyticsCharts";
import ExportReportsModal from "./ExportReportsModal";
import { EmptyState, SectionCard, StatCard, StatusBadge } from "./ui";
import { formatDate } from "./format";
import "./dashboard.css";

/**
 * Individual Student Academic Performance Page & Analytics Dashboard:
 * - Student mode (`isTeacherView = false`): loads `/student/analytics/summary`
 * - Teacher drill-down mode (`isTeacherView = true`, `studentId` set): loads `/teacher/analytics/student/{id}`,
 *   shows Student Information, Academic Performance, XP History, Submission History, Coding Test Performance,
 *   Assignment & Practical Performance, plus Excuse/Unexcuse penalty controls and Report Export.
 */
export default function StudentAnalytics({
  studentId = null,
  courseId = null,
  isTeacherView = false,
  onClose = null,
}) {
  const [period, setPeriod] = useState("monthly");
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [activityType, setActivityType] = useState("");
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [showExport, setShowExport] = useState(false);
  const [busyPenaltyId, setBusyPenaltyId] = useState(null);

  const fetchData = useCallback(() => {
    const params = { period, startDate, endDate, activityType };
    const req = isTeacherView && studentId
      ? courseId
        ? fetchCourseStudentAnalytics(courseId, studentId, params)
        : fetchTeacherStudentAnalytics(studentId, params)
      : courseId
      ? fetchMyCourseAnalytics(courseId, params)
      : fetchStudentAnalytics(params);
    return req
      .then((res) => {
        setData(res);
        setError(null);
      })
      .catch((err) => setError(err.message))
      .finally(() => setLoading(false));
  }, [isTeacherView, studentId, courseId, period, startDate, endDate, activityType]);

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  const load = () => {
    setLoading(true);
    fetchData();
  };

  const handleExcuseToggle = async (pen) => {
    setBusyPenaltyId(pen.id);
    try {
      if (pen.excused) {
        await unexcuseStudentPenalty(pen.id);
      } else {
        const reason = window.prompt("Reason for excusing this penalty (optional):", "Approved by instructor");
        if (reason === null) {
          setBusyPenaltyId(null);
          return;
        }
        await excuseStudentPenalty(pen.id, reason);
      }
      load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusyPenaltyId(null);
    }
  };

  const stu = data?.student;
  const s = data?.summary;
  const imp = s?.improvement;

  return (
    <div className="dash">
      {/* Header & Filters */}
      <div className="card" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 12 }}>
        <div>
          <h2 style={{ fontSize: 20, display: "flex", alignItems: "center", gap: 8, margin: 0 }}>
            <BarChart3 size={20} color="#4f46e5" />
            {isTeacherView && stu
              ? `Student Academic Profile: ${stu.name}${stu.roll_number ? ` (Roll No. ${stu.roll_number})` : ""}`
              : "My Performance Analytics"}
          </h2>
          <p style={{ color: "var(--text-muted)", fontSize: 13, margin: "4px 0 0" }}>
            {data ? `Analyzing ${data.start_date} to ${data.end_date}` : "Weekly and monthly progress, coding accuracy, and academic records"}
            {isTeacherView && stu?.email ? ` · ${stu.email}` : ""}
          </p>
        </div>

        <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
          <select className="form-select" value={activityType} onChange={(e) => setActivityType(e.target.value)}>
            <option value="">All Activity Types</option>
            <option value="coding_test">Coding Tests</option>
            <option value="assignment">Assignments</option>
            <option value="practical">Practicals</option>
          </select>

          <select
            className="form-select"
            value={period}
            onChange={(e) => {
              setPeriod(e.target.value);
              if (e.target.value !== "custom") {
                setStartDate("");
                setEndDate("");
              }
            }}
          >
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

          <button className="btn btn-outline btn-sm" onClick={load} disabled={loading}>
            <RefreshCw size={13} /> Refresh
          </button>

          {isTeacherView && stu && (
            <button className="btn btn-primary btn-sm" onClick={() => setShowExport(true)}>
              <Download size={13} /> Export Report
            </button>
          )}

          {onClose && (
            <button className="btn btn-outline btn-sm" onClick={onClose}>
              Back
            </button>
          )}
        </div>
      </div>

      {error && <div className="auth-error">{error}</div>}

      {/* Section A: Student Information */}
      {stu && (
        <SectionCard
          title={
            <span style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <User size={16} /> Student Information
            </span>
          }
        >
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(170px, 1fr))", gap: 12, fontSize: 13 }}>
            <div>
              <div style={{ color: "var(--text-muted)", fontSize: 11.5 }}>Student Name</div>
              <div style={{ fontWeight: 700 }}>{stu.name}</div>
            </div>
            <div>
              <div style={{ color: "var(--text-muted)", fontSize: 11.5 }}>Roll Number</div>
              <div style={{ fontWeight: 700, fontFamily: "monospace", color: "var(--primary)" }}>
                {stu.roll_number || "Unassigned"}
              </div>
            </div>
            <div>
              <div style={{ color: "var(--text-muted)", fontSize: 11.5 }}>Email</div>
              <div style={{ fontWeight: 600 }}>{stu.email}</div>
            </div>
            <div>
              <div style={{ color: "var(--text-muted)", fontSize: 11.5 }}>Course / Class</div>
              <div style={{ fontWeight: 600 }}>{stu.course_name || "Unenrolled"}</div>
            </div>
            <div>
              <div style={{ color: "var(--text-muted)", fontSize: 11.5 }}>Academic Year</div>
              <div style={{ fontWeight: 600 }}>{stu.academic_year || "N/A"}</div>
            </div>
            <div>
              <div style={{ color: "var(--text-muted)", fontSize: 11.5 }}>Division</div>
              <div style={{ fontWeight: 600 }}>{stu.division || "N/A"}</div>
            </div>
            <div>
              <div style={{ color: "var(--text-muted)", fontSize: 11.5 }}>Total XP</div>
              <div style={{ fontWeight: 800, color: "#8b5cf6" }}>{s ? `${s.total_xp} XP` : "—"}</div>
            </div>
            <div>
              <div style={{ color: "var(--text-muted)", fontSize: 11.5 }}>Account Status</div>
              <span className={`badge ${stu.account_status === "active" ? "badge-easy" : stu.account_status === "deactivated" ? "badge-hard" : "badge-medium"}`}>
                {stu.account_status || "active"}
              </span>
            </div>
          </div>
        </SectionCard>
      )}

      {/* Section B: Academic Performance Summary KPIs */}
      <div className="stat-grid">
        <StatCard
          icon={Percent}
          label="Overall Submission %"
          value={s ? `${s.overall_submission_pct ?? 0}%` : "…"}
          hint={s ? `${s.total_submitted_activities ?? 0} / ${s.total_assigned_activities ?? 0} assigned` : ""}
          color="#0d9488"
        />
        <StatCard
          icon={Award}
          label="Average Marks"
          value={s ? `${s.average_marks}%` : "…"}
          hint="After deadline adjustments"
          color="#0ea5e9"
        />
        <StatCard
          icon={Zap}
          label="Total XP"
          value={s ? `${s.total_xp} XP` : "…"}
          hint={s && s.xp_deducted > 0 ? `-${s.xp_deducted} XP penalty deducted` : "No XP deductions"}
          color="#8b5cf6"
        />
        <StatCard
          icon={BookOpen}
          label="Pending / Overdue"
          value={s ? `${s.pending_activities ?? 0} / ${s.overdue_activities ?? 0}` : "…"}
          hint={s ? `Late: ${s.late_submissions} · Missed: ${s.missed_deadlines}` : ""}
          color="#ef4444"
        />
        <StatCard
          icon={Clock}
          label="Tests / Assign. / Prac."
          value={s ? `${s.completed_coding_tests}/${s.total_coding_tests} · ${s.completed_assignments}/${s.total_assignments} · ${s.completed_practicals}/${s.total_practicals}` : "…"}
          hint="Completed / Assigned"
          color="#6366f1"
        />
        <StatCard
          icon={Target}
          label="Problems Solved"
          value={s ? `${s.total_problems_solved} / ${s.total_problems_attempted}` : "…"}
          hint={imp ? `${imp.solved_delta >= 0 ? "+" : ""}${imp.solved_delta} vs prev period` : ""}
          color="#2563eb"
        />
        <StatCard
          icon={CheckCircle2}
          label="Coding Accuracy"
          value={s ? `${s.coding_accuracy}%` : "…"}
          hint={imp ? `${imp.accuracy_delta >= 0 ? "+" : ""}${imp.accuracy_delta}% vs prev period` : ""}
          color="#10b981"
        />
        <StatCard
          icon={Flame}
          label="Coding Streak"
          value={s ? `${s.current_streak}d` : "…"}
          hint={s ? `Longest: ${s.longest_streak}d` : ""}
          color="#f97316"
        />
      </div>

      {/* Section D: Unified Submission History */}
      <SectionCard title={`Submission History (${data?.submission_history?.length || 0})`}>
        {!data || !data.submission_history || data.submission_history.length === 0 ? (
          <EmptyState>{loading ? "Loading submission history…" : "No assigned activities found."}</EmptyState>
        ) : (
          <div className="table-container">
            <table className="clan-table">
              <thead>
                <tr>
                  <th>Activity Name</th>
                  <th>Activity Type</th>
                  <th>Assignment Date</th>
                  <th>Submission Date</th>
                  <th>Submission Status</th>
                  <th>Marks Obtained</th>
                  <th>Max Marks</th>
                  <th>XP Earned</th>
                </tr>
              </thead>
              <tbody>
                {data.submission_history.map((item, idx) => (
                  <tr key={`${item.activity_type}-${item.activity_id}-${idx}`}>
                    <td style={{ fontWeight: 600 }}>{item.activity_name}</td>
                    <td>{item.activity_type}</td>
                    <td style={{ fontSize: 12 }}>{item.assigned_date ? formatDate(item.assigned_date, true) : "—"}</td>
                    <td style={{ fontSize: 12 }}>{item.submitted_at ? formatDate(item.submitted_at, true) : "—"}</td>
                    <td>
                      <span className={`badge ${item.is_overdue ? "badge-hard" : item.submitted_at ? "badge-easy" : "badge-medium"}`}>
                        {item.status}
                      </span>
                    </td>
                    <td style={{ fontWeight: 600 }}>{item.marks_obtained !== null && item.marks_obtained !== undefined ? item.marks_obtained : "—"}</td>
                    <td>{item.max_marks}</td>
                    <td style={{ fontWeight: 700, color: "#8b5cf6" }}>+{item.xp_earned || 0} XP</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </SectionCard>

      {/* Section E & F: Coding Test Performance + Assignment & Practical Performance */}
      <div className="dash-grid-2">
        <SectionCard title={`Coding Test Performance (${data?.coding_test_records?.length || 0})`}>
          {!data?.coding_test_records?.length ? (
            <EmptyState>No coding tests assigned.</EmptyState>
          ) : (
            <div className="table-container">
              <table className="clan-table">
                <thead>
                  <tr>
                    <th>Test</th>
                    <th>Status</th>
                    <th>Marks</th>
                    <th>%</th>
                    <th>Submitted</th>
                  </tr>
                </thead>
                <tbody>
                  {data.coding_test_records.map((ct) => {
                    const pct = ct.max_marks > 0 ? Math.round((ct.final_marks / ct.max_marks) * 100) : 0;
                    return (
                      <tr key={ct.id}>
                        <td style={{ fontWeight: 600 }}>{ct.title}</td>
                        <td>{ct.status}</td>
                        <td>{ct.final_marks} / {ct.max_marks}</td>
                        <td>{pct}%</td>
                        <td style={{ fontSize: 12 }}>{ct.submitted_at ? formatDate(ct.submitted_at, true) : "—"}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </SectionCard>

        <SectionCard title={`Assignment & Practical Performance (${(data?.assignment_records?.length || 0) + (data?.practical_records?.length || 0)})`}>
          {(!data?.assignment_records?.length && !data?.practical_records?.length) ? (
            <EmptyState>No assignments or practicals assigned.</EmptyState>
          ) : (
            <div className="table-container">
              <table className="clan-table">
                <thead>
                  <tr>
                    <th>Activity</th>
                    <th>Type</th>
                    <th>Status</th>
                    <th>Marks</th>
                    <th>Submitted</th>
                  </tr>
                </thead>
                <tbody>
                  {(data.assignment_records || []).map((a) => (
                    <tr key={`a-${a.id}`}>
                      <td style={{ fontWeight: 600 }}>{a.title}</td>
                      <td>Assignment</td>
                      <td>{a.status}</td>
                      <td>{a.final_marks} / {a.max_marks}</td>
                      <td style={{ fontSize: 12 }}>{a.submitted_at ? formatDate(a.submitted_at, true) : "—"}</td>
                    </tr>
                  ))}
                  {(data.practical_records || []).map((p) => (
                    <tr key={`p-${p.id}`}>
                      <td style={{ fontWeight: 600 }}>#{p.practical_number}: {p.title}</td>
                      <td>Practical</td>
                      <td>{p.status}</td>
                      <td>{p.final_marks} / {p.max_marks}</td>
                      <td style={{ fontSize: 12 }}>{p.submitted_at ? formatDate(p.submitted_at, true) : "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </SectionCard>
      </div>

      {/* Section C: XP History */}
      <SectionCard title={`XP History (${data?.xp_history?.length || 0})`}>
        {!data?.xp_history?.length ? (
          <EmptyState>No XP events recorded yet.</EmptyState>
        ) : (
          <div className="table-container">
            <table className="clan-table">
              <thead>
                <tr>
                  <th>Date</th>
                  <th>Activity</th>
                  <th>Type</th>
                  <th>Status</th>
                  <th>XP Change</th>
                </tr>
              </thead>
              <tbody>
                {data.xp_history.map((xh, i) => (
                  <tr key={i}>
                    <td style={{ fontSize: 12 }}>{xh.date ? formatDate(xh.date, true) : "—"}</td>
                    <td style={{ fontWeight: 600 }}>{xh.activity_name}</td>
                    <td>{xh.activity_type}</td>
                    <td>{xh.status}</td>
                    <td style={{ fontWeight: 700, color: xh.xp_change < 0 ? "#dc2626" : "#059669" }}>
                      {xh.xp_change > 0 ? `+${xh.xp_change}` : xh.xp_change} XP
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </SectionCard>

      {/* Weekly & Monthly Charts */}
      <div className="dash-grid-2">
        <SectionCard title="Weekly Progress (Submissions vs Accepted)">
          <BarChart
            chartTitle="Weekly Progress"
            data={data?.weekly_progress || []}
            labelKey="label"
            valueKey="submissions"
            secondaryKey="accepted"
            color="#6366f1"
            secondaryColor="#10b981"
          />
        </SectionCard>
        <SectionCard title="Monthly Progress (Submissions vs Solved)">
          <BarChart
            chartTitle="Monthly Progress"
            data={data?.monthly_progress || []}
            labelKey="label"
            valueKey="submissions"
            secondaryKey="problems_solved"
            color="#0ea5e9"
            secondaryColor="#8b5cf6"
          />
        </SectionCard>
      </div>

      {/* XP Growth & Activity Heatmap */}
      <div className="dash-grid-2">
        <SectionCard title="Cumulative XP Growth">
          <AreaLineChart chartTitle="Cumulative XP Growth" data={data?.xp_growth || []} labelKey="label" valueKey="cumulative_xp" color="#8b5cf6" />
        </SectionCard>
        <SectionCard title="Coding Activity Heatmap (Last 12 Weeks)">
          <ActivityHeatmap data={data?.activity_heatmap || []} />
          <div style={{ marginTop: 16 }}>
            <div style={{ fontSize: 12, fontWeight: 700, marginBottom: 8 }}>Submission Verdict Breakdown</div>
            <SubmissionBreakdownBar items={data?.submission_breakdown || []} />
          </div>
        </SectionCard>
      </div>

      {/* Topic-wise Performance */}
      <SectionCard
        title={
          <span style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <TrendingUp size={16} /> Topic-Wise Performance
          </span>
        }
      >
        {(data?.strengths?.length > 0 || data?.weaknesses?.length > 0) && (
          <div style={{ display: "flex", gap: 16, flexWrap: "wrap", marginBottom: 14, fontSize: 13 }}>
            {data.strengths?.length > 0 && (
              <div>
                <strong style={{ color: "#059669" }}>Strengths:</strong> {data.strengths.join(", ")}
              </div>
            )}
            {data.weaknesses?.length > 0 && (
              <div>
                <strong style={{ color: "#dc2626" }}>Needs Practice:</strong> {data.weaknesses.join(", ")}
              </div>
            )}
          </div>
        )}
        {!data || data.topic_performance.length === 0 ? (
          <EmptyState>{loading ? "Loading topic performance…" : "No topic submissions in the selected date range."}</EmptyState>
        ) : (
          <div className="table-container">
            <table className="clan-table">
              <thead>
                <tr>
                  <th>Topic</th>
                  <th>Attempted</th>
                  <th>Solved</th>
                  <th>Submissions</th>
                  <th>Accuracy</th>
                  <th>Avg Score</th>
                </tr>
              </thead>
              <tbody>
                {data.topic_performance.map((t) => (
                  <tr key={t.topic}>
                    <td style={{ fontWeight: 600 }}>{t.topic}</td>
                    <td>{t.problems_attempted}</td>
                    <td>{t.problems_solved}</td>
                    <td>{t.submissions}</td>
                    <td>
                      <span style={{ fontWeight: 700, color: t.accuracy >= 70 ? "#059669" : t.accuracy < 50 ? "#dc2626" : "#d97706" }}>
                        {t.accuracy}%
                      </span>
                    </td>
                    <td>{t.avg_score}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </SectionCard>

      {/* Deadline Penalties & Adjustments */}
      <SectionCard
        title={
          <span style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <Clock size={16} /> Deadline Penalties &amp; Marks Adjustments ({data?.penalties?.length || 0})
          </span>
        }
      >
        {!data || data.penalties.length === 0 ? (
          <EmptyState>No deadline penalties recorded.</EmptyState>
        ) : (
          <div className="table-container">
            <table className="clan-table">
              <thead>
                <tr>
                  <th>Activity</th>
                  <th>Status</th>
                  <th>Original</th>
                  <th>Penalty</th>
                  <th>Final</th>
                  <th>XP Adj.</th>
                  <th>State</th>
                  {isTeacherView && <th>Action</th>}
                </tr>
              </thead>
              <tbody>
                {data.penalties.map((p) => (
                  <tr key={p.id}>
                    <td>
                      <div style={{ fontWeight: 600 }}>{p.activity_title}</div>
                      <div style={{ fontSize: 11, color: "var(--text-muted)" }}>
                        {p.activity_type.replace("_", " ")} · Due {p.deadline ? formatDate(p.deadline) : "—"}
                      </div>
                    </td>
                    <td>
                      <span className={`badge ${p.status === "missed" ? "badge-hard" : "badge-medium"}`}>
                        {p.status === "missed" ? "Missed" : `Late (${p.periods_late}p)`}
                      </span>
                    </td>
                    <td>{p.original_marks ?? "—"}</td>
                    <td style={{ color: p.excused ? "var(--text-muted)" : "#dc2626", fontWeight: 600 }}>
                      {p.excused ? "0 (Excused)" : `-${p.penalty_marks} (${p.penalty_percent}%)`}
                    </td>
                    <td style={{ fontWeight: 700 }}>{p.final_marks ?? "—"}</td>
                    <td style={{ color: p.xp_deduction > 0 ? "#dc2626" : "var(--text-muted)" }}>
                      {p.xp_deduction > 0 ? `-${p.xp_deduction} XP` : "0 XP"}
                    </td>
                    <td>
                      {p.excused ? (
                        <span className="badge badge-easy" title={p.excuse_reason || ""}>
                          <ShieldCheck size={11} /> Excused
                        </span>
                      ) : (
                        <span className="badge badge-hard">Applied</span>
                      )}
                    </td>
                    {isTeacherView && (
                      <td>
                        <button
                          className="btn btn-outline btn-sm"
                          disabled={busyPenaltyId === p.id}
                          onClick={() => handleExcuseToggle(p)}
                        >
                          {p.excused ? "Restore" : "Excuse"}
                        </button>
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </SectionCard>

      {/* Recent Code Submissions */}
      {isTeacherView && data?.recent_submissions?.length > 0 && (
        <SectionCard title="Recent Code Submissions">
          <div className="table-container">
            <table className="clan-table">
              <thead>
                <tr>
                  <th>Problem</th>
                  <th>Type</th>
                  <th>Language</th>
                  <th>Status</th>
                  <th>Score</th>
                  <th>Submitted</th>
                </tr>
              </thead>
              <tbody>
                {data.recent_submissions.map((sub) => (
                  <tr key={sub.id}>
                    <td style={{ fontWeight: 600 }}>{sub.problem_title}</td>
                    <td style={{ textTransform: "capitalize" }}>{sub.submission_type.replace("_", " ")}</td>
                    <td style={{ textTransform: "capitalize" }}>{sub.language}</td>
                    <td><StatusBadge status={sub.status} /></td>
                    <td>{sub.score}</td>
                    <td style={{ fontSize: 12, color: "var(--text-muted)" }}>{formatDate(sub.submitted_at, true)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </SectionCard>
      )}

      {showExport && stu && (
        <ExportReportsModal
          students={[stu]}
          courseId={courseId}
          courseName={data?.course?.name || ""}
          defaultStudentId={stu.id}
          defaultScope="student"
          onClose={() => setShowExport(false)}
        />
      )}
    </div>
  );
}
