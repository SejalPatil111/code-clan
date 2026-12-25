import { useCallback, useEffect, useState } from "react";
import {
  Zap,
  Award,
  Clock,
  Target,
  CheckCircle2,
  BookOpen,
  FileCode2,
  Sparkles,
  History,
  Play,
  Calendar,
  RefreshCw,
  BarChart3,
  AlertTriangle,
  GraduationCap,
} from "lucide-react";
import { fetchStudentOverview, fetchStudentPenalties } from "../api";
import { StatCard, ToolCard, SectionCard, StatusBadge, AssignmentStatusBadge, EmptyState, ErrorState } from "./ui";
import { formatDate, getWelcomeDisplayName } from "./format";
import "./dashboard.css";

export default function StudentDashboard({ currentUser, onNavigate }) {
  const [overview, setOverview] = useState(null);
  const [penaltiesData, setPenaltiesData] = useState(null);
  const [error, setError] = useState(null);
  const [isLoading, setIsLoading] = useState(true);

  // Async fetch: state updates happen in promise callbacks (effect-safe).
  const fetchData = useCallback(
    () =>
      Promise.all([
        fetchStudentOverview(),
        fetchStudentPenalties().catch(() => null),
      ])
        .then(([data, pen]) => {
          setOverview(data);
          setPenaltiesData(pen);
          setError(null);
        })
        .catch((err) => setError(err.message))
        .finally(() => setIsLoading(false)),
    []
  );

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  const load = () => {
    setIsLoading(true);
    fetchData();
  };

  const o = overview;
  const displayName = getWelcomeDisplayName(currentUser, "Student");
  const acceptance = o && o.total_submissions ? Math.round((o.accepted_submissions / o.total_submissions) * 100) : 0;
  const testProgress = o && o.tests_available ? (o.tests_completed / o.tests_available) * 100 : 0;

  return (
    <div className="dash">
      {/* HERO */}
      <div className="dash-hero student">
        <div>
          <h2>Welcome back, {displayName}!</h2>
          {o && (o.roll_number || o.course_name) && (
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 6 }}>
              {o.roll_number && (
                <span className="badge" style={{ background: "rgba(255,255,255,0.22)", color: "#fff", fontWeight: 700 }}>
                  Roll No: {o.roll_number}
                </span>
              )}
              {o.course_name && (
                <span className="badge" style={{ background: "rgba(255,255,255,0.16)", color: "#fff" }}>
                  {o.course_name}{o.academic_year ? ` · ${o.academic_year}` : ""}{o.division ? ` · Div ${o.division}` : ""}
                </span>
              )}
            </div>
          )}
          <p>
            {o && o.pending_tests.length > 0
              ? `You have ${o.pending_tests.length} coding test${o.pending_tests.length > 1 ? "s" : ""} waiting. Each one is worth +10 XP.`
              : "Keep your streak going: solve a practice problem or check your assignments."}
          </p>
          <div className="hero-actions" style={{ marginTop: 16 }}>
            <button className="btn btn-hero" onClick={() => onNavigate("practice")}>
              <FileCode2 size={16} /> Practice Now
            </button>
            <button className="btn btn-hero" onClick={() => onNavigate("coding_tests")}>
              <Clock size={16} /> Take a Test
            </button>
            <button className="btn btn-hero" onClick={() => onNavigate("courses")}>
              <GraduationCap size={16} /> My Courses
            </button>
            <button className="btn btn-hero" onClick={() => onNavigate("analytics")}>
              <BarChart3 size={16} /> My Performance Analytics
            </button>
          </div>
        </div>
        <div className="hero-metric">
          <div className="big">{o ? `${o.xp} XP` : "—"}</div>
          <div className="small">{o && o.rank ? `Rank #${o.rank} of ${o.total_ranked}` : "Unranked"}</div>
        </div>
      </div>

      <ErrorState message={error} onRetry={load} />

      {/* KPI CARDS */}
      <div className="stat-grid">
        <StatCard
          icon={Zap}
          label="Total XP"
          value={o ? o.xp : "…"}
          hint="+10 XP per completed test"
          color="#8b5cf6"
        />
        <StatCard
          icon={Award}
          label="Leaderboard Rank"
          value={o && o.rank ? `#${o.rank}` : "—"}
          hint={o ? `out of ${o.total_ranked} students` : ""}
          color="#2563eb"
          onClick={() => onNavigate("leaderboard")}
        />
        <StatCard
          icon={Clock}
          label="Tests Completed"
          value={o ? `${o.tests_completed}/${o.tests_available}` : "…"}
          hint="Official timed tests"
          color="#f59e0b"
          onClick={() => onNavigate("coding_tests")}
        />
        <StatCard
          icon={Target}
          label="Problems Attempted"
          value={o ? `${o.problems_attempted}/${o.total_problems}` : "…"}
          hint="Unique problems you've submitted"
          color="#0ea5e9"
          onClick={() => onNavigate("practice")}
        />
        <StatCard
          icon={CheckCircle2}
          label="Submissions"
          value={o ? o.total_submissions : "…"}
          hint={o ? `${acceptance}% accepted` : ""}
          color="#10b981"
          onClick={() => onNavigate("submissions")}
        />
      </div>

      <div className="dash-grid-2">
        <div style={{ display: "flex", flexDirection: "column", gap: 20 }}>
          {/* PENDING TESTS */}
          <SectionCard
            title="Coding Tests Waiting for You"
            action={
              <button className="btn btn-outline btn-sm" onClick={load} disabled={isLoading}>
                <RefreshCw size={13} /> Refresh
              </button>
            }
          >
            <div style={{ marginBottom: 12 }}>
              <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12, marginBottom: 4 }}>
                <span style={{ color: "var(--text-muted)" }}>Overall test progress</span>
                <span style={{ fontWeight: 700 }}>{Math.round(testProgress)}%</span>
              </div>
              <div className="progress-track">
                <div className="progress-fill" style={{ width: `${testProgress}%`, backgroundColor: "#f59e0b" }} />
              </div>
            </div>
            {!o || o.pending_tests.length === 0 ? (
              <EmptyState>{isLoading ? "Loading…" : "🎉 You're all caught up! No pending tests."}</EmptyState>
            ) : (
              o.pending_tests.map((t) => (
                <div className="list-row" key={t.id}>
                  <div>
                    <div className="title">{t.title}</div>
                    <div className="meta">
                      {t.duration} mins · {t.problems.length} questions · by {t.creator_name}
                    </div>
                  </div>
                  <button className="btn btn-primary btn-sm" onClick={() => onNavigate("coding_tests")}>
                    <Play size={13} /> Start
                  </button>
                </div>
              ))
            )}
          </SectionCard>

          {/* RECENT SUBMISSIONS */}
          <SectionCard
            title="My Recent Submissions"
            action={
              <button className="btn btn-outline btn-sm" onClick={() => onNavigate("submissions")}>
                View all
              </button>
            }
          >
            {!o || o.recent_submissions.length === 0 ? (
              <EmptyState>
                {isLoading ? "Loading…" : "No submissions yet. Head to Practice to write your first solution!"}
              </EmptyState>
            ) : (
              <div className="table-container">
                <table className="clan-table">
                  <thead>
                    <tr>
                      <th>Problem</th>
                      <th>Language</th>
                      <th>Status</th>
                      <th>When</th>
                    </tr>
                  </thead>
                  <tbody>
                    {o.recent_submissions.map((s) => (
                      <tr key={s.id}>
                        <td style={{ fontWeight: 600 }}>{s.problem_title}</td>
                        <td style={{ textTransform: "capitalize" }}>{s.language}</td>
                        <td>
                          <StatusBadge status={s.status} />
                        </td>
                        <td style={{ fontSize: 12, color: "var(--text-muted)" }}>{formatDate(s.submitted_at, true)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </SectionCard>
        </div>

        {/* ASSIGNMENTS & DEADLINES */}
        <SectionCard
          title={
            <span style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <Calendar size={16} /> My Assignments ({o ? o.assignments_assigned : 0})
            </span>
          }
          action={
            <button className="btn btn-outline btn-sm" onClick={() => onNavigate("assignments")}>
              Open
            </button>
          }
        >
          {!o || o.upcoming_deadlines.length === 0 ? (
            <EmptyState>{isLoading ? "Loading…" : "No assignments assigned by your teachers yet."}</EmptyState>
          ) : (
            <div className="table-container">
              <table className="clan-table">
                <thead>
                  <tr>
                    <th>Assignment</th>
                    <th>Deadline</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {o.upcoming_deadlines.map((a) => (
                    <tr key={a.id} style={{ cursor: "pointer" }} onClick={() => onNavigate("assignments")}>
                      <td>
                        <div style={{ fontWeight: 600, color: "var(--text-main)" }}>{a.title}</div>
                        <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 2 }}>
                          {a.progress_text || `${a.submitted_problems_count || 0} of ${a.problems?.length || 0} problems submitted`} · {a.creator_name}
                        </div>
                      </td>
                      <td style={{ whiteSpace: "nowrap", fontSize: 12, color: "var(--text-muted)" }}>
                        {a.deadline ? formatDate(a.deadline) : "No deadline"}
                      </td>
                      <td>
                        <AssignmentStatusBadge status={a.my_status || "Pending"} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </SectionCard>
      </div>

      {/* DEADLINE PENALTIES & ADJUSTMENTS */}
      {penaltiesData && penaltiesData.items && penaltiesData.items.length > 0 && (
        <SectionCard
          title={
            <span style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <AlertTriangle size={16} color="#dc2626" /> Deadline Penalties &amp; Marks Adjustments ({penaltiesData.summary?.total_penalties || 0} active)
            </span>
          }
          action={
            <button className="btn btn-outline btn-sm" onClick={() => onNavigate("analytics")}>
              View Analytics
            </button>
          }
        >
          {penaltiesData.summary?.total_xp_deducted > 0 && (
            <div style={{ marginBottom: 10, fontSize: 13, color: "#b91c1c", fontWeight: 600 }}>
              Total XP deducted from late/missed deadlines: -{penaltiesData.summary.total_xp_deducted} XP
            </div>
          )}
          <div className="table-container">
            <table className="clan-table">
              <thead>
                <tr>
                  <th>Activity</th>
                  <th>Status</th>
                  <th>Original</th>
                  <th>Penalty</th>
                  <th>Final Marks</th>
                  <th>XP Adjustment</th>
                </tr>
              </thead>
              <tbody>
                {penaltiesData.items.slice(0, 6).map((p) => (
                  <tr key={p.id}>
                    <td>
                      <div style={{ fontWeight: 600 }}>{p.activity_title}</div>
                      <div style={{ fontSize: 11, color: "var(--text-muted)" }}>
                        Due {p.deadline ? formatDate(p.deadline) : "—"}
                      </div>
                    </td>
                    <td>
                      <span className={`badge ${p.excused ? "badge-easy" : p.status === "missed" ? "badge-hard" : "badge-medium"}`}>
                        {p.excused ? "Excused" : p.status === "missed" ? "Missed" : "Late"}
                      </span>
                    </td>
                    <td>{p.original_marks ?? "—"}</td>
                    <td style={{ color: p.excused ? "var(--text-muted)" : "#dc2626" }}>
                      {p.excused ? "0" : `-${p.penalty_marks} (${p.penalty_percent}%)`}
                    </td>
                    <td style={{ fontWeight: 700 }}>{p.final_marks ?? "—"}</td>
                    <td style={{ color: p.xp_deduction > 0 ? "#dc2626" : "var(--text-muted)" }}>
                      {p.xp_deduction > 0 ? `-${p.xp_deduction} XP` : "0 XP"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </SectionCard>
      )}

      {/* LEARNING TOOLS */}
      <SectionCard title="Learning Tools">
        <div className="tool-grid">
          <ToolCard
            icon={FileCode2}
            title="Practice Workspace"
            description="Browse problems by difficulty and code in the editor"
            color="#2563eb"
            onClick={() => onNavigate("practice")}
          />
          <ToolCard
            icon={BookOpen}
            title="My Assignments"
            description="Coursework your teachers assigned to you"
            color="#0ea5e9"
            onClick={() => onNavigate("assignments")}
          />
          <ToolCard
            icon={Clock}
            title="Coding Tests"
            description="Timed, proctored exams that award XP"
            color="#f59e0b"
            onClick={() => onNavigate("coding_tests")}
          />
          <ToolCard
            icon={Award}
            title="Leaderboard"
            description="See where you rank in the department"
            color="#d97706"
            onClick={() => onNavigate("leaderboard")}
          />
          <ToolCard
            icon={History}
            title="My Submissions"
            description="Your complete submission history"
            color="#10b981"
            onClick={() => onNavigate("submissions")}
          />
          <ToolCard
            icon={GraduationCap}
            title="My Courses / My Clans"
            description="View enrolled classes, course leaderboards, and course-specific analytics"
            color="#4f46e5"
            onClick={() => onNavigate("courses")}
          />
          <ToolCard
            icon={BarChart3}
            title="My Performance Analytics"
            description="Weekly & monthly graphs, XP growth, heatmap, and topic accuracy"
            color="#4f46e5"
            onClick={() => onNavigate("analytics")}
          />
          <ToolCard
              icon={Sparkles}
              title="AI Mentor"
              description="Hints & error explanations"
              color="#8b5cf6"
                            onClick={() => onNavigate("ai_mentor")}
          />
        </div>
      </SectionCard>
    </div>
  );
}
