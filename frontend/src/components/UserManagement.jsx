import { useCallback, useEffect, useMemo, useState } from "react";
import { Search, RefreshCw, UserPlus, KeyRound, Copy, Check, X, ShieldCheck } from "lucide-react";
import { createUser, fetchManagedUsers, issueUserResetCode, reissueUserInvite } from "../api";
import { EmptyState } from "./ui";
import { formatDate } from "./format";
import "./dashboard.css";

const STATUS_META = {
  active: { label: "Active", cls: "badge badge-easy" },
  invited: { label: "Invited", cls: "badge badge-medium" },
  invite_expired: { label: "Invite expired", cls: "badge badge-hard" },
  not_invited: { label: "No invite", cls: "badge badge-hard" },
};

const ROLE_LABEL = { student: "Student", teacher: "Teacher", admin: "Admin" };

/**
 * Users & Invites: account directory with activation status, invitations and password-reset codes.
 * Policy (enforced by the API too): admins manage every role; teachers manage students only.
 */
export default function UserManagement({ currentUser }) {
  const isAdmin = currentUser.role === "admin";
  const [users, setUsers] = useState([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState(null);

  const [query, setQuery] = useState("");
  const [roleFilter, setRoleFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");

  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState({ name: "", email: "", role: "student" });
  const [isCreating, setIsCreating] = useState(false);

  const [issued, setIssued] = useState(null); // { kind, email, role, code, expiresAt }
  const [copied, setCopied] = useState(false);
  const [busyId, setBusyId] = useState(null);

  const fetchData = useCallback(
    () =>
      fetchManagedUsers({ role: roleFilter, status: statusFilter })
        .then((rows) => {
          setUsers(rows);
          setError(null);
        })
        .catch((err) => setError(err.message))
        .finally(() => setIsLoading(false)),
    [roleFilter, statusFilter]
  );

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  const load = useCallback(() => {
    setIsLoading(true);
    return fetchData();
  }, [fetchData]);

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    return users.filter((u) => !q || u.name.toLowerCase().includes(q) || u.email.toLowerCase().includes(q));
  }, [users, query]);

  const counts = useMemo(() => {
    const c = { active: 0, invited: 0, invite_expired: 0, not_invited: 0 };
    users.forEach((u) => {
      c[u.status] = (c[u.status] || 0) + 1;
    });
    return c;
  }, [users]);

  const showCode = (kind, res) => {
    setIssued({ kind, email: res.email, role: res.role, code: res.invite_code, expiresAt: res.invite_expires_at });
    setCopied(false);
  };

  const handleCreate = async (e) => {
    e.preventDefault();
    setError(null);
    setIsCreating(true);
    try {
      const res = await createUser({ name: form.name.trim(), email: form.email.trim(), role: form.role });
      showCode("invite", res);
      setForm({ name: "", email: "", role: "student" });
      setShowForm(false);
      load();
    } catch (err) {
      setError(err.message);
    } finally {
      setIsCreating(false);
    }
  };

  const runAction = async (user, kind) => {
    setError(null);
    setBusyId(user.id);
    try {
      const res = kind === "reset" ? await issueUserResetCode(user.id) : await reissueUserInvite(user.id);
      showCode(kind === "reset" ? "reset" : "invite", res);
      load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusyId(null);
    }
  };

  const copyCode = () => {
    if (!issued?.code) return;
    navigator.clipboard?.writeText(issued.code).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    });
  };

  return (
    <div className="card">
      <div className="section-head" style={{ flexWrap: "wrap" }}>
        <div>
          <h3 style={{ fontSize: 18 }}>Users &amp; Invites ({users.length})</h3>
          <p style={{ color: "var(--text-muted)", fontSize: 13 }}>
            {isAdmin
              ? "Manage students, teachers and admins. Teacher and admin accounts can only be created here by an admin."
              : "Invite students and issue password-reset codes. Teacher accounts are created by an admin."}
            {" "}
            {counts.invited + counts.invite_expired + counts.not_invited > 0 &&
              `${counts.invited} invited, ${counts.invite_expired} expired, ${counts.not_invited} without invite.`}
          </p>
        </div>
        <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
          <div style={{ position: "relative" }}>
            <Search size={14} style={{ position: "absolute", left: 10, top: 11, color: "var(--text-muted)" }} />
            <input
              className="form-input"
              style={{ paddingLeft: 30, width: 200 }}
              placeholder="Search name or email"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </div>
          {isAdmin && (
            <select className="form-select" value={roleFilter} onChange={(e) => setRoleFilter(e.target.value)}>
              <option value="">All roles</option>
              <option value="student">Students</option>
              <option value="teacher">Teachers</option>
              <option value="admin">Admins</option>
            </select>
          )}
          <select className="form-select" value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
            <option value="">All statuses</option>
            <option value="active">Active</option>
            <option value="invited">Invited</option>
            <option value="invite_expired">Invite expired</option>
            <option value="not_invited">No invite</option>
          </select>
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => {
              setShowForm((v) => !v);
              setError(null);
            }}
          >
            <UserPlus size={14} /> {showForm ? "Cancel" : "Invite User"}
          </button>
          <button type="button" className="btn btn-outline" onClick={load} disabled={isLoading}>
            <RefreshCw size={14} /> Refresh
          </button>
        </div>
      </div>

      {showForm && (
        <form
          onSubmit={handleCreate}
          style={{
            padding: 16,
            marginBottom: 16,
            borderRadius: 10,
            background: "var(--bg-subtle, #f8fafc)",
            border: "1px solid var(--border)",
          }}
        >
          <div style={{ fontWeight: 600, fontSize: 14, marginBottom: 4 }}>Create account &amp; generate invitation</div>
          <p style={{ fontSize: 12, color: "var(--text-muted)", marginBottom: 12 }}>
            The account has no password until the person opens <strong>Sign Up</strong> and enters their email, a new
            password and the one-time code.
          </p>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 150px auto", gap: 10, alignItems: "end" }}>
            <div>
              <label className="form-label" style={{ fontSize: 12 }}>Full name</label>
              <input
                className="form-input"
                required
                minLength={2}
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
              />
            </div>
            <div>
              <label className="form-label" style={{ fontSize: 12 }}>Email</label>
              <input
                type="email"
                className="form-input"
                required
                value={form.email}
                onChange={(e) => setForm({ ...form, email: e.target.value })}
              />
            </div>
            <div>
              <label className="form-label" style={{ fontSize: 12 }}>Role</label>
              <select className="form-select" value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })}>
                <option value="student">Student</option>
                {isAdmin && <option value="teacher">Teacher</option>}
                {isAdmin && <option value="admin">Admin</option>}
              </select>
            </div>
            <button type="submit" className="btn btn-primary" disabled={isCreating}>
              <UserPlus size={14} /> {isCreating ? "Creating..." : "Generate invite"}
            </button>
          </div>
        </form>
      )}

      {issued && (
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
                {issued.kind === "invite" ? "One-time invitation code" : "One-time password-reset code"} ({ROLE_LABEL[issued.role] || issued.role})
              </div>
              <div style={{ fontSize: 13, marginTop: 2 }}>
                For <strong>{issued.email}</strong> — shown once only.
                {issued.expiresAt ? ` Expires ${formatDate(issued.expiresAt, true)}.` : ""}
              </div>
              <div style={{ fontSize: 12, marginTop: 4, color: "#166534" }}>
                {issued.kind === "invite"
                  ? "Share privately. They open Sign Up with this email, a new password and this code."
                  : "Share privately. They open the Reset Password tab on the login page with this email, this code and a new password."}
              </div>
            </div>
            <button type="button" className="btn btn-outline btn-sm" onClick={() => setIssued(null)} aria-label="Dismiss">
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
              {issued.code}
            </code>
            <button type="button" className="btn btn-primary btn-sm" onClick={copyCode}>
              {copied ? <Check size={14} /> : <Copy size={14} />} {copied ? "Copied" : "Copy"}
            </button>
          </div>
        </div>
      )}

      {error && <div className="auth-error">{error}</div>}

      {visible.length === 0 ? (
        <EmptyState>{isLoading ? "Loading users…" : "No users match the current filters."}</EmptyState>
      ) : (
        <div className="table-container">
          <table className="clan-table">
            <thead>
              <tr>
                <th>User</th>
                <th>Role</th>
                <th>Status</th>
                <th>Invite expires</th>
                <th>Created</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {visible.map((u) => {
                const meta = STATUS_META[u.status] || STATUS_META.not_invited;
                const activated = u.status === "active";
                return (
                  <tr key={u.id}>
                    <td>
                      <div style={{ fontWeight: 600 }}>{u.name}</div>
                      <div style={{ fontSize: 12, color: "var(--text-muted)" }}>{u.email}</div>
                    </td>
                    <td>
                      <span style={{ display: "inline-flex", alignItems: "center", gap: 4, fontSize: 13 }}>
                        {u.role === "admin" && <ShieldCheck size={13} />} {ROLE_LABEL[u.role] || u.role}
                      </span>
                    </td>
                    <td>
                      <span className={meta.cls}>{meta.label}</span>
                      {u.reset_pending && (
                        <span className="badge badge-medium" style={{ marginLeft: 6 }}>Reset pending</span>
                      )}
                    </td>
                    <td style={{ fontSize: 12 }}>{u.invite_expires_at ? formatDate(u.invite_expires_at, true) : "—"}</td>
                    <td style={{ fontSize: 12 }}>{u.created_at ? formatDate(u.created_at) : "—"}</td>
                    <td>
                      {activated ? (
                        <button
                          type="button"
                          className="btn btn-outline btn-sm"
                          onClick={() => runAction(u, "reset")}
                          disabled={busyId === u.id}
                          title="Generate a one-time password-reset code"
                        >
                          <KeyRound size={13} /> {busyId === u.id ? "..." : "Reset code"}
                        </button>
                      ) : (
                        <button
                          type="button"
                          className="btn btn-outline btn-sm"
                          onClick={() => runAction(u, "invite")}
                          disabled={busyId === u.id}
                          title="Generate a new one-time invitation code"
                        >
                          <UserPlus size={13} /> {busyId === u.id ? "..." : u.status === "invited" ? "New invite" : "Re-issue invite"}
                        </button>
                      )}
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
