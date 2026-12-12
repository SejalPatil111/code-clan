import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  Award,
  BarChart3,
  BookOpen,
  CheckCircle2,
  Clock,
  Download,
  Flame,
  RefreshCw,
  ShieldCheck,
  Target,
  TrendingUp,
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
 * Reusable Performance Analytics dashboard:
 * - Student mode (`isTeacherView = false`): loads `/student/analytics/summary`
 * - Teacher drill-down mode (`isTeacherView = true`, `studentId` set): loads `/teacher/analytics/student/{id}`,
 *   enables Excuse/Unexcuse penalty controls and one-click Individual Report Export.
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
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [showExport, setShowExport] = useState(false);
  const [busyPenaltyId, setBusyPenaltyId] = useState(null);

  const fetchData = useCallback(() => {
    const params = { period, startDate, endDate };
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
  }, [isTeacherView, studentId, courseId, period, startDate, endDate]);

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

  const s = data?.summary;
  const imp = s?.improvement;

  return (
    <div className="dash">
      {/* Header & Filters */}
      <div className="card" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 12 }}>
        <div>
          <h2 style={{ fontSize: 20, display: "flex", alignItems: "center", gap: 8, margin: 0 }}>
            <BarChart3 size={20} color="#4f46e5" />
            {isTeacherView && data?.student ? `Student Performance: ${data.student.name}` : "My Performance Analytics"}
          </h2>
          <p style={{ color: "var(--text-muted)", fontSize: 13, margin: "4px 0 0" }}>
            {data ? `Analyzing ${data.start_date} to ${data.end_date}` : "Weekly and monthly progress, coding accuracy, and deadline impact"}
            {isTeacherView && data?.student?.email ? ` · ${data.student.email}` : ""}
          </p>
        </div>

        <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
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

          {isTeacherView && data?.student && (
            <button className="btn btn-primary btn-sm" onClick={() => setShowExport(true)}>
              <Download size={13} /> Export Report
            </button>
          )}

          {onClose && (
            <button className="btn btn-outline btn-sm" onClick={onClose}>
              Close
            </button>
          )}
        </div>
      </div>

      {error && <div className="auth-error">{error}</div>}

      {/* Summary KPIs */}
      <div className="stat-grid">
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
          icon={Award}
          label="Average Marks"
          value={s ? `${s.average_marks}%` : "…"}
          hint="After deadline adjustments"
          color="#0ea5e9"
        />
        <StatCard
          icon={Zap}
          label="Net XP"
          value={s ? `${s.total_xp} XP` : "…"}
          hint={s && s.xp_deducted > 0 ? `-${s.xp_deducted} XP penalty deducted` : "No XP deductions"}
          color="#8b5cf6"
        />
        <StatCard
          icon={Flame}
          label="Coding Streak"
          value={s ? `${s.current_streak}d` : "…"}
          hint={s ? `Longest: ${s.longest_streak}d` : ""}
          color="#f97316"
        />
        <StatCard
          icon={BookOpen}
          label="Assignments / Practicals"
          value={s ? `${s.completed_assignments}/${s.total_assignments} · ${s.completed_practicals}/${s.total_practicals}` : "…"}
          hint={s ? `Tests: ${s.completed_coding_tests}/${s.total_coding_tests}` : ""}
          color="#6366f1"
        />
        <StatCard
          icon={AlertTriangle}
          label="Late / Missed"
          value={s ? `${s.late_submissions} / ${s.missed_deadlines}` : "…"}
          hint={s && s.total_penalty_marks > 0 ? `-${s.total_penalty_marks} marks deducted` : "On track"}
          color="#ef4444"
        />
      </div>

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

      {/* Topic-wise Performance & Strengths/Weaknesses */}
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

      {/* Recent Submissions (especially helpful in Teacher Student Drilldown) */}
      {isTeacherView && data?.recent_submissions?.length > 0 && (
        <SectionCard title="Recent Submissions">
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

      {showExport && data?.student && (
        <ExportReportsModal
          students={[data.student]}
          courseId={courseId}
          courseName={data?.course?.name || ""}
          defaultStudentId={data.student.id}
          defaultScope="student"
          onClose={() => setShowExport(false)}
        />
      )}
    </div>
  );
}
