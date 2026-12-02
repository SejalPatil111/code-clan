import { useCallback, useEffect, useMemo, useState } from "react";
import { Search, RefreshCw, Zap, UserPlus, KeyRound, Copy, Check, X } from "lucide-react";
import {
  createUser,
  fetchStudentRoster,
  issueUserResetCode,
  reissueUserInvite,
} from "../api";
import { EmptyState } from "./ui";
import { formatDate } from "./format";
import "./dashboard.css";

const SORTS = {
  xp: { label: "XP", fn: (a, b) => b.xp - a.xp },
  submissions: { label: "Submissions", fn: (a, b) => b.total_submissions - a.total_submissions },
  name: { label: "Name", fn: (a, b) => a.name.localeCompare(b.name) },
  inactive: {
    label: "Least active",
    fn: (a, b) => new Date(a.last_active || 0) - new Date(b.last_active || 0),
  },
};

export default function StudentRoster({ currentUser, onUserProvisioned }) {
  const [students, setStudents] = useState([]);
  const [query, setQuery] = useState("");
  const [sortKey, setSortKey] = useState("xp");
  const [error, setError] = useState(null);
  const [isLoading, setIsLoading] = useState(true);

  // Provision / Invite form state
  const [showInviteForm, setShowInviteForm] = useState(false);
  const [inviteForm, setInviteForm] = useState({ name: "", email: "", role: "student" });
  const [isProvisioning, setIsProvisioning] = useState(false);

  // One-time code display banner (shown once for invite or password reset)
  const [issuedCode, setIssuedCode] = useState(null); // { kind: 'invite'|'reset', email, role, code, expiresAt }
  const [copiedCode, setCopiedCode] = useState(false);
  const [busyUserId, setBusyUserId] = useState(null);
  const [pendingReinviteUser, setPendingReinviteUser] = useState(null); // { id, email }

  const isAdmin = currentUser?.role === "admin";

  // Async fetch: state updates happen in promise callbacks (effect-safe).
  const fetchData = useCallback(
    () =>
      fetchStudentRoster()
        .then((data) => {
          setStudents(data);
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

  const handleProvision = async (e) => {
    e.preventDefault();
    setError(null);
    setPendingReinviteUser(null);
    setIsProvisioning(true);
    try {
      const res = await createUser({
        name: inviteForm.name.trim(),
        email: inviteForm.email.trim(),
        role: inviteForm.role,
      });
      setIssuedCode({
        kind: "invite",
        email: res.email,
        role: res.role,
        code: res.invite_code,
        expiresAt: res.invite_expires_at,
      });
      setCopiedCode(false);
      setInviteForm({ name: "", email: "", role: "student" });
      setShowInviteForm(false);
      load();
      if (onUserProvisioned) onUserProvisioned();
    } catch (err) {
      setError(err.message);
    } finally {
      setIsProvisioning(false);
    }
  };

  const handleIssueResetCode = async (student) => {
    setError(null);
    setPendingReinviteUser(null);
    setBusyUserId(student.user_id);
    try {
      const res = await issueUserResetCode(student.user_id);
      setIssuedCode({
        kind: "reset",
        email: res.email,
        role: res.role,
        code: res.invite_code,
        expiresAt: res.invite_expires_at,
      });
      setCopiedCode(false);
    } catch (err) {
      if (err.message?.toLowerCase().includes("not activated")) {
        setPendingReinviteUser({ id: student.user_id, email: student.email });
        setError(`${student.email} has not been activated yet. You can re-issue their invitation code instead.`);
      } else {
        setError(err.message);
      }
    } finally {
      setBusyUserId(null);
    }
  };

  const handleReissueInvite = async (userId) => {
    setError(null);
    setBusyUserId(userId);
    try {
      const res = await reissueUserInvite(userId);
      setPendingReinviteUser(null);
      setIssuedCode({
        kind: "invite",
        email: res.email,
        role: res.role,
        code: res.invite_code,
        expiresAt: res.invite_expires_at,
      });
      setCopiedCode(false);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusyUserId(null);
    }
  };

  const handleCopyCode = () => {
    if (!issuedCode?.code) return;
    navigator.clipboard?.writeText(issuedCode.code).then(() => {
      setCopiedCode(true);
      setTimeout(() => setCopiedCode(false), 2000);
    });
  };

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    return students
      .filter((s) => !q || s.name.toLowerCase().includes(q) || s.email.toLowerCase().includes(q))
      .sort(SORTS[sortKey].fn);
  }, [students, query, sortKey]);

  const inactiveCount = students.filter((s) => !s.last_active).length;

  return (
    <div className="card">
      <div className="section-head" style={{ flexWrap: "wrap" }}>
        <div>
          <h3 style={{ fontSize: 18 }}>Student Roster &amp; Progress ({students.length})</h3>
          <p style={{ color: "var(--text-muted)", fontSize: 13 }}>
            Live progress for every enrolled student.
            {inactiveCount > 0 && ` ${inactiveCount} student${inactiveCount > 1 ? "s have" : " has"} not submitted yet.`}
          </p>
        </div>
        <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
          <div style={{ position: "relative" }}>
            <Search size={14} style={{ position: "absolute", left: 10, top: 11, color: "var(--text-muted)" }} />
            <input
              className="form-input"
              style={{ paddingLeft: 30, width: 220 }}
              placeholder="Search name or email"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </div>
          <select className="form-select" value={sortKey} onChange={(e) => setSortKey(e.target.value)}>
            {Object.entries(SORTS).map(([key, s]) => (
              <option key={key} value={key}>
                Sort: {s.label}
              </option>
            ))}
          </select>
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => {
              setShowInviteForm((v) => !v);
              setError(null);
            }}
          >
            <UserPlus size={14} /> {showInviteForm ? "Cancel" : "Invite User"}
          </button>
          <button className="btn btn-outline" onClick={load} disabled={isLoading}>
            <RefreshCw size={14} /> Refresh
          </button>
        </div>
      </div>

      {showInviteForm && (
        <form
          onSubmit={handleProvision}
          style={{
            padding: 16,
            marginBottom: 16,
            borderRadius: 10,
            background: "var(--bg-subtle, #f8fafc)",
            border: "1px solid var(--border)",
          }}
        >
          <div style={{ fontWeight: 600, fontSize: 14, marginBottom: 4 }}>Provision &amp; Invite Account</div>
          <p style={{ fontSize: 12, color: "var(--text-muted)", marginBottom: 12 }}>
            Creates an account without a password and generates a one-time invitation code for the user to activate via Sign Up.
          </p>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 150px auto", gap: 10, alignItems: "end" }}>
            <div>
              <label className="form-label" style={{ fontSize: 12 }}>Full Name</label>
              <input
                className="form-input"
                required
                minLength={2}
                placeholder="e.g. Prof. Meera Rao"
                value={inviteForm.name}
                onChange={(e) => setInviteForm({ ...inviteForm, name: e.target.value })}
              />
            </div>
            <div>
              <label className="form-label" style={{ fontSize: 12 }}>Email</label>
              <input
                type="email"
                className="form-input"
                required
                placeholder="meera@college.edu"
                value={inviteForm.email}
                onChange={(e) => setInviteForm({ ...inviteForm, email: e.target.value })}
              />
            </div>
            <div>
              <label className="form-label" style={{ fontSize: 12 }}>Role</label>
              <select
                className="form-select"
                value={inviteForm.role}
                onChange={(e) => setInviteForm({ ...inviteForm, role: e.target.value })}
              >
                <option value="student">Student</option>
                <option value="teacher">Teacher</option>
                {isAdmin && <option value="admin">Admin</option>}
              </select>
            </div>
            <button type="submit" className="btn btn-primary" disabled={isProvisioning}>
              <UserPlus size={14} /> {isProvisioning ? "Creating..." : "Generate Invite"}
            </button>
          </div>
        </form>
      )}

      {issuedCode && (
        <div
          style={{
            padding: "14px 16px",
            marginBottom: 16,
            borderRadius: 10,
            background: "#f0fdf4",
            border: "1px solid #86efac",
            color: "#14532d",
          }}
        >
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 12 }}>
            <div>
              <div style={{ fontWeight: 700, fontSize: 14 }}>
                {issuedCode.kind === "invite" ? "One-Time Invitation Code" : "One-Time Password Reset Code"} ({issuedCode.role})
              </div>
              <div style={{ fontSize: 13, marginTop: 2 }}>
                For <strong>{issuedCode.email}</strong> — shown once only.
                {issuedCode.expiresAt ? ` Expires ${formatDate(issuedCode.expiresAt, true)}.` : ""}
              </div>
              <div style={{ fontSize: 12, marginTop: 4, color: "#166534" }}>
                {issuedCode.kind === "invite"
                  ? "Share this code privately. The user opens Sign Up, enters their email, a new password, and this code."
                  : "Share this code privately. The user opens Reset Password on the login page, enters their email, this code, and a new password."}
              </div>
            </div>
            <button
              type="button"
              className="btn btn-outline btn-sm"
              onClick={() => setIssuedCode(null)}
              aria-label="Dismiss code"
            >
              <X size={14} />
            </button>
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 8, marginTop: 10 }}>
            <code
              style={{
                flex: 1,
                padding: "8px 12px",
                borderRadius: 6,
                background: "#ffffff",
                border: "1px solid #bbf7d0",
                fontFamily: "monospace",
                fontSize: 13,
                wordBreak: "break-all",
                userSelect: "all",
              }}
            >
              {issuedCode.code}
            </code>
            <button type="button" className="btn btn-primary btn-sm" onClick={handleCopyCode}>
              {copiedCode ? <Check size={14} /> : <Copy size={14} />}
              {copiedCode ? "Copied" : "Copy"}
            </button>
          </div>
        </div>
      )}

      {error && (
        <div className="auth-error" style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10 }}>
          <span>{error}</span>
          {pendingReinviteUser && (
            <button
              type="button"
              className="btn btn-outline btn-sm"
              onClick={() => handleReissueInvite(pendingReinviteUser.id)}
              disabled={busyUserId === pendingReinviteUser.id}
            >
              <KeyRound size={13} /> Re-issue Invite
            </button>
          )}
        </div>
      )}

      {visible.length === 0 ? (
        <EmptyState>{isLoading ? "Loading students…" : "No students match your search."}</EmptyState>
      ) : (
        <div className="table-container">
          <table className="clan-table">
            <thead>
              <tr>
                <th>Student</th>
                <th>XP</th>
                <th>Tests Done</th>
                <th>Submissions</th>
                <th>Acceptance</th>
                <th>Problems Tried</th>
                <th>Assignments</th>
                <th>Last Active</th>
                <th>Account</th>
              </tr>
            </thead>
            <tbody>
              {visible.map((s) => {
                const acceptance = s.total_submissions
                  ? Math.round((s.accepted_submissions / s.total_submissions) * 100)
                  : null;
                return (
                  <tr key={s.user_id}>
                    <td>
                      <div style={{ fontWeight: 600 }}>{s.name}</div>
                      <div style={{ fontSize: 12, color: "var(--text-muted)" }}>{s.email}</div>
                    </td>
                    <td>
                      <span style={{ fontWeight: 800, color: "var(--primary)", display: "inline-flex", gap: 4, alignItems: "center" }}>
                        <Zap size={13} /> {s.xp}
                      </span>
                    </td>
                    <td>{s.tests_completed}</td>
                    <td>{s.total_submissions}</td>
                    <td>{acceptance === null ? "—" : `${acceptance}%`}</td>
                    <td>{s.problems_attempted}</td>
                    <td>{s.assignments_assigned}</td>
                    <td>
                      {s.last_active ? (
                        <span style={{ fontSize: 12 }}>{formatDate(s.last_active, true)}</span>
                      ) : (
                        <span className="badge badge-hard">No activity</span>
                      )}
                    </td>
                    <td>
                      <button
                        type="button"
                        className="btn btn-outline btn-sm"
                        title="Generate one-time password reset code"
                        onClick={() => handleIssueResetCode(s)}
                        disabled={busyUserId === s.user_id}
                      >
                        <KeyRound size={13} /> {busyUserId === s.user_id ? "..." : "Reset Code"}
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
