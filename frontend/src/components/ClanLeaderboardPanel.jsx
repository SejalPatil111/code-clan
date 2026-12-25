import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  Award,
  Calendar,
  Clock,
  Crown,
  History,
  Minus,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Trophy,
  Users,
  Zap,
} from "lucide-react";
import {
  fetchClanLeaderboard,
  fetchLeaderboardClans,
  runSeasonTransitions,
} from "../api";
import {
  EmptyState,
  ErrorState,
  LoadingSpinner,
  PageHeader,
  SectionCard,
  StatCard,
  SuccessNotification,
} from "./ui";
import "./dashboard.css";

function formatCountdown(totalSeconds) {
  const sec = Math.max(0, Math.floor(totalSeconds || 0));
  const days = Math.floor(sec / 86400);
  const hours = Math.floor((sec % 86400) / 3600);
  const mins = Math.floor((sec % 3600) / 60);
  if (days > 0) return `${days}d ${hours}h ${mins}m`;
  if (hours > 0) return `${hours}h ${mins}m`;
  return `${mins}m`;
}

function RankDeltaBadge({ delta }) {
  if (delta === null || delta === undefined) {
    return <span style={{ fontSize: 11, color: "var(--text-light)" }}>New</span>;
  }
  if (delta > 0) {
    return (
      <span style={{ display: "inline-flex", alignItems: "center", gap: 2, fontSize: 11.5, fontWeight: 700, color: "#15803d" }}>
        <ArrowUp size={12} /> +{delta}
      </span>
    );
  }
  if (delta < 0) {
    return (
      <span style={{ display: "inline-flex", alignItems: "center", gap: 2, fontSize: 11.5, fontWeight: 700, color: "#b91c1c" }}>
        <ArrowDown size={12} /> {delta}
      </span>
    );
  }
  return (
    <span style={{ display: "inline-flex", alignItems: "center", gap: 2, fontSize: 11.5, color: "var(--text-muted)" }}>
      <Minus size={11} /> 0
    </span>
  );
}

/**
 * Clan-Specific 15-Day Seasonal Leaderboard + Previous Seasons + Lifetime XP Rankings.
 */
export default function ClanLeaderboardPanel({ currentUser }) {
  const isAdmin = currentUser?.role === "admin";
  const isStaff = isAdmin || currentUser?.role === "teacher";

  const [clans, setClans] = useState([]);
  const [selectedClanId, setSelectedClanId] = useState("");
  const [clansLoading, setClansLoading] = useState(true);

  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [runningTransition, setRunningTransition] = useState(false);

  // Active sub-view: "current" | "previous" | "lifetime"
  const [viewTab, setViewTab] = useState("current");
  const [selectedPrevSeasonId, setSelectedPrevSeasonId] = useState("");

  // Live countdown tick (updates every 60s)
  const [elapsedSinceFetch, setElapsedSinceFetch] = useState(0);

  const loadClans = useCallback(() => {
    setClansLoading(true);
    fetchLeaderboardClans()
      .then((rows) => {
        const list = rows || [];
        setClans(list);
        setSelectedClanId((prev) => {
          if (prev && list.some((c) => String(c.id) === String(prev))) return prev;
          return list.length > 0 ? String(list[0].id) : "";
        });
        setError(null);
      })
      .catch((err) => setError(err.message || "Failed to load clans."))
      .finally(() => setClansLoading(false));
  }, []);

  const loadClanBoard = useCallback((cid) => {
    if (!cid) {
      setData(null);
      return;
    }
    setLoading(true);
    setError(null);
    fetchClanLeaderboard(Number(cid))
      .then((res) => {
        setData(res);
        setElapsedSinceFetch(0);
        const prevs = res?.previous_seasons || [];
        setSelectedPrevSeasonId(prevs.length > 0 ? String(prevs[0].id) : "");
      })
      .catch((err) => {
        setError(err.message || "Failed to load clan leaderboard.");
        setData(null);
      })
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    let active = true;
    Promise.resolve().then(() => {
      if (active) loadClans();
    });
    return () => {
      active = false;
    };
  }, [loadClans]);

  useEffect(() => {
    if (!selectedClanId) return;
    let active = true;
    Promise.resolve().then(() => {
      if (active) loadClanBoard(selectedClanId);
    });
    return () => {
      active = false;
    };
  }, [selectedClanId, loadClanBoard]);

  useEffect(() => {
    const id = setInterval(() => setElapsedSinceFetch((s) => s + 60), 60000);
    return () => clearInterval(id);
  }, []);

  const handleManualTransitionCheck = async () => {
    setRunningTransition(true);
    setError(null);
    setNotice(null);
    try {
      const res = await runSeasonTransitions();
      setNotice(
        `Checked ${res.clans_checked} clan(s): ${res.transitions_performed} season transition(s) performed (${res.checked_at_ist}).`
      );
      if (selectedClanId) loadClanBoard(selectedClanId);
    } catch (err) {
      setError(err.message);
    } finally {
      setRunningTransition(false);
    }
  };

  const season = data?.current_season;
  const remainingSec = Math.max(0, (season?.remaining_seconds || 0) - elapsedSinceFetch);
  const currentRankings = data?.current_season_rankings || [];
  const lifetimeRankings = data?.lifetime_rankings || [];
  const previousSeasons = useMemo(() => data?.previous_seasons || [], [data]);
  const activePrevSeason = useMemo(
    () => previousSeasons.find((s) => String(s.id) === String(selectedPrevSeasonId)) || previousSeasons[0] || null,
    [previousSeasons, selectedPrevSeasonId]
  );

  return (
    <div className="dash">
      <PageHeader
        title={data?.clan ? `${data.clan.name} — Leaderboard` : "Clan Leaderboards"}
        description="Compete strictly within your clan in 15-day XP seasons. Lifetime XP and achievements are permanently preserved."
        icon={Trophy}
        actions={
          <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
            {clans.length > 0 && (
              <select
                className="form-select"
                aria-label="Select Clan"
                value={selectedClanId}
                onChange={(e) => setSelectedClanId(e.target.value)}
              >
                {clans.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name} ({c.academic_year}{c.division ? ` · Div ${c.division}` : ""}) [{c.student_count} students]
                  </option>
                ))}
              </select>
            )}
            <button
              type="button"
              className="btn btn-outline btn-sm"
              onClick={() => selectedClanId && loadClanBoard(selectedClanId)}
              disabled={loading || !selectedClanId}
            >
              <RefreshCw size={13} className={loading ? "spin-icon" : ""} /> Refresh
            </button>
            {isAdmin && (
              <button
                type="button"
                className="btn btn-outline btn-sm"
                onClick={handleManualTransitionCheck}
                disabled={runningTransition}
              >
                <Clock size={13} /> {runningTransition ? "Checking…" : "Check Season Rollover"}
              </button>
            )}
          </div>
        }
      />

      {/* Permanent Fairness Banner */}
      <div className="alert-banner info">
        <div className="alert-banner-content">
          <Sparkles size={18} style={{ flexShrink: 0, marginTop: 1 }} />
          <span>
            <strong>New competition starts every 15 days.</strong> Your lifetime XP and achievements remain safe.
            {data?.tie_breaking_rule ? ` Tie-breaking: ${data.tie_breaking_rule}` : ""}
          </span>
        </div>
      </div>

      <SuccessNotification message={notice} onDismiss={() => setNotice(null)} />
      <ErrorState message={error} onRetry={() => (selectedClanId ? loadClanBoard(selectedClanId) : loadClans())} />

      {clansLoading ? (
        <SectionCard>
          <LoadingSpinner label="Loading your clan leaderboards…" />
        </SectionCard>
      ) : clans.length === 0 ? (
        <SectionCard>
          <EmptyState
            icon={Users}
            title="No clan enrollment found"
            description={
              isStaff
                ? "Create or join a course/clan in My Courses to view its independent 15-day leaderboard."
                : "You are not enrolled in any active clan yet. Join your class in My Courses to compete on your clan leaderboard."
            }
          />
        </SectionCard>
      ) : loading && !data ? (
        <SectionCard>
          <LoadingSpinner label="Calculating clan seasonal rankings…" />
        </SectionCard>
      ) : data ? (
        <>
          {/* Season KPI Summary */}
          <div className="stat-grid">
            <StatCard
              icon={Crown}
              label="Current Season"
              value={season ? season.name : "Season 1"}
              hint={data.clan ? `${data.clan.academic_year}${data.clan.division ? ` · Div ${data.clan.division}` : ""}` : ""}
              color="#7c3aed"
            />
            <StatCard
              icon={Clock}
              label="Time Remaining"
              value={formatCountdown(remainingSec)}
              hint={season ? `Ends ${season.end_at_ist}` : ""}
              color="#2563eb"
            />
            <StatCard
              icon={Calendar}
              label="Season Window (IST)"
              value={`${season?.duration_days || 15} Days`}
              hint={season ? `Started ${season.start_at_ist}` : ""}
              color="#0ea5e9"
            />
            <StatCard
              icon={Users}
              label="Clan Competitors"
              value={data.total_students}
              hint="Strictly members of this clan"
              color="#10b981"
            />
            {data.current_user_position && (
              <StatCard
                icon={Zap}
                label="Your Clan Position"
                value={`#${data.current_user_position.rank}`}
                hint={`Season: ${data.current_user_position.seasonal_xp} XP · Lifetime: ${data.current_user_position.lifetime_xp} XP`}
                color="#d97706"
              />
            )}
          </div>

          {/* 3 Clearly Separated Sections */}
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <button
              type="button"
              className={`btn btn-sm ${viewTab === "current" ? "btn-primary" : "btn-outline"}`}
              onClick={() => setViewTab("current")}
            >
              <Trophy size={14} /> Current Season Leaderboard
            </button>
            <button
              type="button"
              className={`btn btn-sm ${viewTab === "previous" ? "btn-primary" : "btn-outline"}`}
              onClick={() => setViewTab("previous")}
            >
              <History size={14} /> Previous Season Results ({previousSeasons.length})
            </button>
            <button
              type="button"
              className={`btn btn-sm ${viewTab === "lifetime" ? "btn-primary" : "btn-outline"}`}
              onClick={() => setViewTab("lifetime")}
            >
              <Award size={14} /> Lifetime XP Rankings
            </button>
          </div>

          {/* TAB 1: CURRENT SEASON LEADERBOARD */}
          {viewTab === "current" && (
            <SectionCard
              title={`Current Season Leaderboard — ${season?.name || "Season 1"} (${data.clan.name})`}
              subtitle={season ? `${season.start_at_ist} → ${season.end_at_ist}` : ""}
            >
              {currentRankings.length === 0 ? (
                <EmptyState
                  icon={Trophy}
                  title="No eligible students in this clan yet"
                  description="Enroll students into this clan to start competing in the current 15-day season."
                />
              ) : (
                <>
                  {/* Top 3 Podium */}
                  {currentRankings.length >= 3 && (
                    <div
                      style={{
                        display: "grid",
                        gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))",
                        gap: 14,
                        marginBottom: 20,
                      }}
                    >
                      {[currentRankings[1], currentRankings[0], currentRankings[2]].map((p, idx) => {
                        const isGold = p.rank === 1;
                        return (
                          <div
                            key={p.user_id}
                            style={{
                              backgroundColor: isGold ? "#fefce8" : "#f8fafc",
                              border: isGold ? "2px solid #facc15" : "1px solid var(--border-light)",
                              borderRadius: 12,
                              padding: 16,
                              textAlign: "center",
                            }}
                          >
                            <div style={{ fontSize: isGold ? 26 : 20, marginBottom: 4 }}>
                              {idx === 1 ? "🥇" : idx === 0 ? "🥈" : "🥉"}
                            </div>
                            <div style={{ fontSize: 11.5, fontWeight: 800, color: isGold ? "#a16207" : "var(--text-muted)" }}>
                              RANK #{p.rank}
                            </div>
                            <div style={{ fontSize: 15.5, fontWeight: 700, marginTop: 4 }}>{p.name}</div>
                            {p.roll_number && (
                              <div style={{ fontSize: 11.5, color: "var(--text-muted)" }}>Roll No: {p.roll_number}</div>
                            )}
                            <div style={{ fontSize: 20, fontWeight: 900, color: isGold ? "#d97706" : "#2563eb", marginTop: 6 }}>
                              {p.seasonal_xp} XP
                            </div>
                            <div style={{ fontSize: 11, color: "var(--text-muted)" }}>
                              Lifetime: {p.lifetime_xp} XP · {p.problems_solved} solved
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  )}

                  <div className="table-container">
                    <table className="clan-table">
                      <thead>
                        <tr>
                          <th style={{ width: 70 }}>Rank</th>
                          <th style={{ width: 70 }}>Trend</th>
                          <th>Roll No.</th>
                          <th>Student</th>
                          {isStaff && <th>Email</th>}
                          <th>Problems Solved</th>
                          <th>Tests Completed</th>
                          <th>Seasonal XP</th>
                        </tr>
                      </thead>
                      <tbody>
                        {currentRankings.map((r) => {
                          const isMe = r.user_id === currentUser?.id;
                          return (
                            <tr key={r.user_id} style={{ background: isMe ? "#eff6ff" : undefined, fontWeight: isMe ? 600 : 400 }}>
                              <td><strong>#{r.rank}</strong></td>
                              <td><RankDeltaBadge delta={r.rank_delta} /></td>
                              <td><code>{r.roll_number || "—"}</code></td>
                              <td>
                                {r.name} {isMe && <span className="badge badge-easy" style={{ marginLeft: 6 }}>You</span>}
                              </td>
                              {isStaff && <td style={{ fontSize: 12.5, color: "var(--text-muted)" }}>{r.email || "—"}</td>}
                              <td>{r.problems_solved}</td>
                              <td>{r.tests_completed}</td>
                              <td>
                                <span style={{ fontWeight: 800, color: "#2563eb" }}>{r.seasonal_xp} XP</span>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </>
              )}
            </SectionCard>
          )}

          {/* TAB 2: PREVIOUS SEASON RESULTS */}
          {viewTab === "previous" && (
            <SectionCard
              title="Previous Season Results"
              subtitle="Preserved historical standings from completed 15-day clan seasons"
              action={
                previousSeasons.length > 0 && (
                  <select
                    className="form-select"
                    aria-label="Select completed season"
                    value={activePrevSeason?.id || ""}
                    onChange={(e) => setSelectedPrevSeasonId(e.target.value)}
                  >
                    {previousSeasons.map((ps) => (
                      <option key={ps.id} value={ps.id}>
                        {ps.name} ({ps.start_at_ist} → {ps.end_at_ist})
                      </option>
                    ))}
                  </select>
                )
              }
            >
              {!activePrevSeason ? (
                <EmptyState
                  icon={History}
                  title="No completed seasons yet"
                  description="When the current 15-day season finishes, its final clan rankings will be permanently archived here."
                />
              ) : (
                <>
                  <div style={{ fontSize: 13, color: "var(--text-muted)", marginBottom: 12 }}>
                    <strong>{activePrevSeason.name}</strong> · {activePrevSeason.start_at_ist} → {activePrevSeason.end_at_ist} ·{" "}
                    {activePrevSeason.participants_count} participant(s)
                  </div>
                  {(activePrevSeason.rankings || []).length === 0 ? (
                    <EmptyState>No participants were recorded in {activePrevSeason.name}.</EmptyState>
                  ) : (
                    <div className="table-container">
                      <table className="clan-table">
                        <thead>
                          <tr>
                            <th style={{ width: 70 }}>Final Rank</th>
                            <th>Roll No.</th>
                            <th>Student</th>
                            <th>Problems Solved</th>
                            <th>Tests Completed</th>
                            <th>Season XP</th>
                            <th>Lifetime XP (at close)</th>
                          </tr>
                        </thead>
                        <tbody>
                          {activePrevSeason.rankings.map((rr) => (
                            <tr key={rr.user_id}>
                              <td><strong>#{rr.rank}</strong></td>
                              <td><code>{rr.roll_number || "—"}</code></td>
                              <td style={{ fontWeight: 600 }}>{rr.name}</td>
                              <td>{rr.problems_solved}</td>
                              <td>{rr.tests_completed}</td>
                              <td><strong style={{ color: "#2563eb" }}>{rr.seasonal_xp} XP</strong></td>
                              <td style={{ color: "var(--text-muted)" }}>{rr.lifetime_xp} XP</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </>
              )}
            </SectionCard>
          )}

          {/* TAB 3: LIFETIME XP RANKINGS (SEPARATE FROM SEASONAL) */}
          {viewTab === "lifetime" && (
            <SectionCard
              title={`Lifetime XP Rankings — ${data.clan.name}`}
              subtitle="Cumulative clan XP across all seasons — never reset by the 15-day leaderboard cycle"
            >
              {lifetimeRankings.length === 0 ? (
                <EmptyState icon={ShieldCheck} title="No students in this clan yet" />
              ) : (
                <div className="table-container">
                  <table className="clan-table">
                    <thead>
                      <tr>
                        <th style={{ width: 70 }}>Rank</th>
                        <th>Roll No.</th>
                        <th>Student</th>
                        {isStaff && <th>Email</th>}
                        <th>All-Time Problems Solved</th>
                        <th>All-Time Tests Completed</th>
                        <th>Lifetime XP</th>
                      </tr>
                    </thead>
                    <tbody>
                      {lifetimeRankings.map((r) => {
                        const isMe = r.user_id === currentUser?.id;
                        return (
                          <tr key={r.user_id} style={{ background: isMe ? "#eff6ff" : undefined, fontWeight: isMe ? 600 : 400 }}>
                            <td><strong>#{r.rank}</strong></td>
                            <td><code>{r.roll_number || "—"}</code></td>
                            <td>
                              {r.name} {isMe && <span className="badge badge-easy" style={{ marginLeft: 6 }}>You</span>}
                            </td>
                            {isStaff && <td style={{ fontSize: 12.5, color: "var(--text-muted)" }}>{r.email || "—"}</td>}
                            <td>{r.problems_solved}</td>
                            <td>{r.tests_completed}</td>
                            <td>
                              <span style={{ fontWeight: 800, color: "#7c3aed" }}>{r.lifetime_xp} XP</span>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </SectionCard>
          )}
        </>
      ) : null}
    </div>
  );
}
