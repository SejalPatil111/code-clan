import { useCallback, useEffect, useMemo, useState } from "react";
import {
  RefreshCw,
  UserPlus,
  KeyRound,
  Copy,
  Check,
  X,
  ShieldCheck,
  ArrowUpCircle,
  ArrowDownCircle,
  UserX,
  UserCheck,
  Mail,
  Trash2,
  BarChart3,
  AlertTriangle,
} from "lucide-react";
import {
  adminEnrollStudent,
  changeUserRole,
  createUser,
  deactivateUser,
  fetchAdminUsers,
  fetchCourses,
  fetchManagedUsers,
  fetchStudentDeletionPreview,
  issueUserResetCode,
  permanentlyDeleteStudent,
  reactivateUser,
  reissueUserInvite,
} from "../api";
import StudentAnalytics from "./StudentAnalytics";
import {
  ConfirmationModal,
  EmptyState,
  ErrorState,
  FilterDropdown,
  LoadingSpinner,
  PageHeader,
  Pagination,
  SearchBar,
  SectionCard,
  SuccessNotification,
} from "./ui";
import { formatDate } from "./format";
import "./dashboard.css";

const STATUS_META = {
  active: { label: "Active", cls: "badge badge-easy" },
  deactivated: { label: "Deactivated", cls: "badge badge-hard" },
  invited: { label: "Invited", cls: "badge badge-medium" },
  invite_expired: { label: "Invite expired", cls: "badge badge-hard" },
  not_invited: { label: "No invite", cls: "badge badge-hard" },
};

const ROLE_LABEL = { student: "Student", teacher: "Teacher", admin: "Admin" };

/**
 * Users & Invites / Admin User Management:
 * - Admins: full user management (view all users, search name/email/role, filter role/status,
 *   promote student -> teacher, demote teacher -> student, deactivate & reactivate accounts,
 *   provision accounts & issue invites/reset codes).
 * - Teachers: manage students (invite students & issue student password-reset codes).
 */
export default function UserManagement({ currentUser }) {
  const isAdmin = currentUser.role === "admin";
  const [users, setUsers] = useState([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);

  const [query, setQuery] = useState("");
  const [roleFilter, setRoleFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [onlyUnassignedRoll, setOnlyUnassignedRoll] = useState(false);

  const [courses, setCourses] = useState([]);
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState({ name: "", email: "", role: "student", course_id: "", roll_number: "" });
  const [isCreating, setIsCreating] = useState(false);

  const [enrollTarget, setEnrollTarget] = useState(null);
  const [enrollCourseId, setEnrollCourseId] = useState("");
  const [enrollRollNumber, setEnrollRollNumber] = useState("");
  const [enrolling, setEnrolling] = useState(false);

  const [issued, setIssued] = useState(null); // { kind, email, role, code, expiresAt, emailSent, emailStatus, emailMessage }
  const [copied, setCopied] = useState(false);
  const [busyId, setBusyId] = useState(null);
  const [viewHistoryStudentId, setViewHistoryStudentId] = useState(null);
  const [confirmAction, setConfirmAction] = useState(null); // { title, description, variant, confirmLabel, onConfirm }
  const [page, setPage] = useState(1);
  const PAGE_SIZE = 25;

  // Admin permanent student deletion modal state
  const [deleteTarget, setDeleteTarget] = useState(null);
  const [deletePreview, setDeletePreview] = useState(null);
  const [deleteLoadingPreview, setDeleteLoadingPreview] = useState(false);
  const [deleteConfirmEmail, setDeleteConfirmEmail] = useState("");
  const [deletingStudent, setDeletingStudent] = useState(false);

  useEffect(() => {
    fetchCourses({ status: "active" })
      .then((rows) => setCourses(rows || []))
      .catch(() => {});
  }, []);

  const fetchData = useCallback(async () => {
    try {
      if (isAdmin) {
        const [adminRes, mgmtRows] = await Promise.all([
          fetchAdminUsers({ role: roleFilter, limit: 200 }),
          fetchManagedUsers({ role: roleFilter }),
        ]);
        const mgmtById = new Map(mgmtRows.map((m) => [m.id, m]));
        const merged = (adminRes.items || []).map((u) => {
          const m = mgmtById.get(u.id);
          return {
            ...u,
            status: u.account_status,
            invite_expires_at: m?.invite_expires_at || null,
            reset_pending: Boolean(m?.reset_pending),
          };
        });
        setUsers(merged);
      } else {
        const rows = await fetchManagedUsers({ role: roleFilter, status: statusFilter });
        setUsers(rows.map((r) => ({ ...r, is_active: true })));
      }
      setError(null);
    } catch (err) {
      setError(err.message);
    } finally {
      setIsLoading(false);
    }
  }, [isAdmin, roleFilter, statusFilter]);

  useEffect(() => {
    let active = true;
    Promise.resolve().then(() => {
      if (active) fetchData();
    });
    return () => {
      active = false;
    };
  }, [fetchData]);

  const load = useCallback(() => {
    setIsLoading(true);
    return fetchData();
  }, [fetchData]);

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    return users.filter((u) => {
      if (statusFilter && u.status !== statusFilter) return false;
      if (onlyUnassignedRoll && (u.role !== "student" || u.roll_number)) return false;
      if (!q) return true;
      return (
        u.name.toLowerCase().includes(q) ||
        u.email.toLowerCase().includes(q) ||
        u.role.toLowerCase().includes(q) ||
        (u.roll_number && u.roll_number.toLowerCase().includes(q)) ||
        (u.course_name && u.course_name.toLowerCase().includes(q))
      );
    });
  }, [users, query, statusFilter, onlyUnassignedRoll]);

  const counts = useMemo(() => {
    const c = { active: 0, deactivated: 0, invited: 0, invite_expired: 0, not_invited: 0 };
    users.forEach((u) => {
      c[u.status] = (c[u.status] || 0) + 1;
    });
    return c;
  }, [users]);

  const showCode = (kind, res) => {
    setIssued({
      kind,
      email: res.email,
      role: res.role,
      code: res.invite_code,
      expiresAt: res.invite_expires_at,
      emailSent: Boolean(res.email_sent),
      emailStatus: res.email_status || "not_configured",
      emailMessage: res.email_message || "",
    });
    setCopied(false);
  };

  const handleCreate = async (e) => {
    e.preventDefault();
    setError(null);
    setNotice(null);
    if (form.role === "student" && form.course_id && !form.roll_number.trim()) {
      setError("Official roll number is required when enrolling a student into an academic class.");
      return;
    }
    setIsCreating(true);
    try {
      const res = await createUser({
        name: form.name.trim(),
        email: form.email.trim(),
        role: form.role,
        course_id: form.role === "student" && form.course_id ? Number(form.course_id) : null,
        roll_number: form.role === "student" && form.roll_number.trim() ? form.roll_number.trim() : null,
      });
      showCode("invite", res);
      setForm({ name: "", email: "", role: "student", course_id: "", roll_number: "" });
      setShowForm(false);
      load();
    } catch (err) {
      setError(err.message);
    } finally {
      setIsCreating(false);
    }
  };

  const openEnrollModal = (u) => {
    const defCid = u.course_id || courses[0]?.id || "";
    setEnrollTarget(u);
    setEnrollCourseId(defCid ? String(defCid) : "");
    setEnrollRollNumber(u.roll_number || "");
    setError(null);
    setNotice(null);
  };

  const handleAdminEnrollSubmit = async (e) => {
    e.preventDefault();
    if (!enrollTarget || !enrollCourseId || !enrollRollNumber.trim()) {
      setError("Please select a class/course and enter a valid official roll number.");
      return;
    }
    setEnrolling(true);
    setError(null);
    try {
      const updated = await adminEnrollStudent(enrollTarget.id, {
        course_id: Number(enrollCourseId),
        roll_number: enrollRollNumber.trim(),
      });
      setNotice(`Assigned Roll No. ${updated.roll_number} (${updated.course_name}) to ${updated.name}.`);
      setEnrollTarget(null);
      load();
    } catch (err) {
      setError(err.message);
    } finally {
      setEnrolling(false);
    }
  };

  const runAction = async (user, kind) => {
    setError(null);
    setNotice(null);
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

  const handleRoleChange = (user, newRole) => {
    const verb = newRole === "teacher" ? "Promote" : "Demote";
    setConfirmAction({
      title: `${verb} User Role`,
      description: `${verb} ${user.name} (${user.email}) to ${ROLE_LABEL[newRole]}? Their existing sessions will be signed out.`,
      variant: "warning",
      confirmLabel: `${verb} to ${ROLE_LABEL[newRole]}`,
      onConfirm: async () => {
        setError(null);
        setNotice(null);
        setBusyId(user.id);
        try {
          await changeUserRole(user.id, newRole);
          setNotice(`${user.name} is now a ${ROLE_LABEL[newRole]}.`);
          setConfirmAction(null);
          load();
        } catch (err) {
          setError(err.message);
          setConfirmAction(null);
        } finally {
          setBusyId(null);
        }
      },
    });
  };

  const handleToggleActive = (user) => {
    const deactivating = user.is_active !== false;
    setConfirmAction({
      title: deactivating ? "Deactivate User Account" : "Reactivate User Account",
      description: deactivating
        ? `Deactivate ${user.name} (${user.email})? They will be logged out immediately and unable to log in, while all academic records remain preserved.`
        : `Reactivate ${user.name} (${user.email}) so they can log in again?`,
      variant: deactivating ? "danger" : "primary",
      confirmLabel: deactivating ? "Deactivate Account" : "Reactivate Account",
      onConfirm: async () => {
        setError(null);
        setNotice(null);
        setBusyId(user.id);
        try {
          if (deactivating) {
            await deactivateUser(user.id);
            setNotice(`${user.name} has been deactivated.`);
          } else {
            await reactivateUser(user.id);
            setNotice(`${user.name} has been reactivated.`);
          }
          setConfirmAction(null);
          load();
        } catch (err) {
          setError(err.message);
          setConfirmAction(null);
        } finally {
          setBusyId(null);
        }
      },
    });
  };

  const openDeleteModal = async (u) => {
    setDeleteTarget(u);
    setDeletePreview(null);
    setDeleteConfirmEmail("");
    setDeleteLoadingPreview(true);
    setError(null);
    try {
      const preview = await fetchStudentDeletionPreview(u.id);
      setDeletePreview(preview);
    } catch (err) {
      setError(err.message);
      setDeleteTarget(null);
    } finally {
      setDeleteLoadingPreview(false);
    }
  };

  const handleConfirmPermanentDelete = async (e) => {
    e.preventDefault();
    if (!deleteTarget) return;
    setDeletingStudent(true);
    setError(null);
    setNotice(null);
    try {
      const res = await permanentlyDeleteStudent(deleteTarget.id, deleteConfirmEmail.trim());
      setNotice(`Permanently deleted student ${res.deleted_student?.name || deleteTarget.name} and associated records.`);
      setDeleteTarget(null);
      setDeletePreview(null);
      load();
    } catch (err) {
      setError(err.message);
    } finally {
      setDeletingStudent(false);
    }
  };

  const copyCode = () => {
    if (!issued?.code) return;
    navigator.clipboard?.writeText(issued.code).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    });
  };

  if (viewHistoryStudentId) {
    return (
      <StudentAnalytics
        studentId={viewHistoryStudentId}
        isTeacherView={true}
        onClose={() => setViewHistoryStudentId(null)}
      />
    );
  }

  const totalPages = Math.max(1, Math.ceil(visible.length / PAGE_SIZE));
  const currentPage = Math.min(page, totalPages);
  const pagedVisible = visible.slice((currentPage - 1) * PAGE_SIZE, currentPage * PAGE_SIZE);

  return (
    <div className="dash">
      <PageHeader
        title={`${isAdmin ? "Admin User Management" : "Users & Invites"} (${users.length})`}
        description={`${
          isAdmin
            ? "Manage all registered users, promote/demote roles, deactivate or reactivate accounts, and send invitations."
            : "Invite students and issue password-reset codes. Teacher accounts are managed by an admin."
        }${counts.deactivated > 0 ? ` ${counts.deactivated} deactivated.` : ""}${
          counts.invited + counts.invite_expired + counts.not_invited > 0
            ? ` ${counts.invited} invited, ${counts.invite_expired} expired, ${counts.not_invited} without invite.`
            : ""
        }`}
        icon={ShieldCheck}
        actions={
          <>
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
              <RefreshCw size={14} className={isLoading ? "spin-icon" : ""} /> Refresh
            </button>
          </>
        }
      />

      <div className="filter-bar">
        <SearchBar
          value={query}
          onChange={(v) => {
            setQuery(v);
            setPage(1);
          }}
          placeholder="Search name, email, roll no. or role"
          ariaLabel="Search users"
          width={250}
        />
        {isAdmin && (
          <FilterDropdown
            value={roleFilter}
            onChange={(v) => {
              setRoleFilter(v);
              setPage(1);
            }}
            placeholder="All roles"
            options={[
              { value: "student", label: "Students" },
              { value: "teacher", label: "Teachers" },
              { value: "admin", label: "Admins" },
            ]}
          />
        )}
        <FilterDropdown
          value={statusFilter}
          onChange={(v) => {
            setStatusFilter(v);
            setPage(1);
          }}
          placeholder="All statuses"
          options={[
            { value: "active", label: "Active" },
            ...(isAdmin ? [{ value: "deactivated", label: "Deactivated" }] : []),
            { value: "invited", label: "Invited" },
            { value: "invite_expired", label: "Invite expired" },
            { value: "not_invited", label: "No invite" },
          ]}
        />
        {isAdmin && (
          <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12.5, cursor: "pointer" }}>
            <input
              type="checkbox"
              checked={onlyUnassignedRoll}
              onChange={(e) => {
                setOnlyUnassignedRoll(e.target.checked);
                setPage(1);
              }}
            />
            Unassigned Roll No. Only
          </label>
        )}
      </div>

      <SuccessNotification message={notice} onDismiss={() => setNotice(null)} />
      <ErrorState message={error} onDismiss={() => setError(null)} />

      <SectionCard>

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
          <div style={{ fontWeight: 600, fontSize: 14, marginBottom: 4 }}>Create account &amp; send invitation</div>
          <p style={{ fontSize: 12, color: "var(--text-muted)", marginBottom: 12 }}>
            If SMTP email delivery is configured on the backend, the invitation will be emailed automatically. The
            one-time code is also displayed below as a fallback.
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
          {form.role === "student" && courses.length > 0 && (
            <div style={{ display: "grid", gridTemplateColumns: "2fr 1fr", gap: 10, marginTop: 10 }}>
              <div>
                <label className="form-label" style={{ fontSize: 12 }}>
                  Assign Course / Class &amp; Division (Optional during invite, required if assigning roll no.)
                </label>
                <select
                  className="form-select"
                  value={form.course_id}
                  onChange={(e) => setForm({ ...form, course_id: e.target.value })}
                >
                  <option value="">— Enroll into class later —</option>
                  {courses.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name} ({c.academic_year} · Div {c.division || "All"})
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="form-label" style={{ fontSize: 12 }}>
                  Official Roll Number {form.course_id ? "*" : ""}
                </label>
                <input
                  className="form-input"
                  placeholder="e.g. 1 or CS-01"
                  required={Boolean(form.course_id)}
                  disabled={!form.course_id}
                  value={form.roll_number}
                  onChange={(e) => setForm({ ...form, roll_number: e.target.value })}
                />
              </div>
            </div>
          )}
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
              <div style={{ fontWeight: 700, fontSize: 14, display: "flex", alignItems: "center", gap: 8 }}>
                <span>
                  {issued.kind === "invite" ? "One-time invitation code" : "One-time password-reset code"} ({ROLE_LABEL[issued.role] || issued.role})
                </span>
                <span
                  className={issued.emailSent ? "badge badge-easy" : "badge badge-medium"}
                  style={{ display: "inline-flex", alignItems: "center", gap: 4 }}
                >
                  <Mail size={11} />
                  {issued.emailSent
                    ? "Email sent"
                    : issued.emailStatus === "failed"
                    ? "Email failed (manual fallback)"
                    : "SMTP not configured (manual fallback)"}
                </span>
              </div>
              <div style={{ fontSize: 13, marginTop: 2 }}>
                For <strong>{issued.email}</strong> — shown once only.
                {issued.expiresAt ? ` Expires ${formatDate(issued.expiresAt, true)}.` : ""}
              </div>
              {issued.emailMessage && (
                <div style={{ fontSize: 12, marginTop: 4, color: "#166534" }}>{issued.emailMessage}</div>
              )}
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

      {isLoading && visible.length === 0 ? (
        <LoadingSpinner label="Loading users…" />
      ) : visible.length === 0 ? (
        <EmptyState
          icon={ShieldCheck}
          title="No matching users"
          description="No users match the current search or filter criteria."
        />
      ) : (
        <>
          <div className="table-container">
            <table className="clan-table">
              <thead>
                <tr>
                  <th>User</th>
                  <th>Role</th>
                  {isAdmin && <th>Roll No. / Class</th>}
                  <th>Status</th>
                  {isAdmin && <th>Submissions</th>}
                  <th>Created</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {pagedVisible.map((u) => {
                const meta = STATUS_META[u.status] || STATUS_META.not_invited;
                const isSelf = u.id === currentUser.id;
                const isDeactivated = u.is_active === false || u.status === "deactivated";
                const activated = u.status === "active";
                return (
                  <tr key={u.id} style={{ opacity: isDeactivated ? 0.72 : 1 }}>
                    <td>
                      <div style={{ fontWeight: 600 }}>
                        {u.name} {isSelf && <span style={{ fontSize: 11, color: "var(--text-muted)" }}>(You)</span>}
                      </div>
                      <div style={{ fontSize: 12, color: "var(--text-muted)" }}>{u.email}</div>
                    </td>
                    <td>
                      <span style={{ display: "inline-flex", alignItems: "center", gap: 4, fontSize: 13 }}>
                        {u.role === "admin" && <ShieldCheck size={13} />} {ROLE_LABEL[u.role] || u.role}
                      </span>
                    </td>
                    {isAdmin && (
                      <td style={{ fontSize: 12.5 }}>
                        {u.role === "student" ? (
                          <div>
                            <span
                              className={`badge ${u.roll_number ? "badge-easy" : "badge-medium"}`}
                              style={{ fontFamily: "monospace" }}
                            >
                              {u.roll_number || "Unassigned"}
                            </span>
                            {u.course_name && (
                              <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 2 }}>
                                {u.course_name}{u.academic_year ? ` · ${u.academic_year}` : ""}{u.division ? ` · Div ${u.division}` : ""}
                              </div>
                            )}
                          </div>
                        ) : (
                          "—"
                        )}
                      </td>
                    )}
                    <td>
                      <span className={meta.cls}>{meta.label}</span>
                      {u.reset_pending && !isDeactivated && (
                        <span className="badge badge-medium" style={{ marginLeft: 6 }}>Reset pending</span>
                      )}
                    </td>
                    {isAdmin && <td style={{ fontSize: 13 }}>{u.submission_count ?? 0}</td>}
                    <td style={{ fontSize: 12 }}>{u.created_at ? formatDate(u.created_at) : "—"}</td>
                    <td>
                      <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                        {!isDeactivated && (
                          activated ? (
                            <button
                              type="button"
                              className="btn btn-outline btn-sm"
                              onClick={() => runAction(u, "reset")}
                              disabled={busyId === u.id}
                              title="Send / generate a one-time password-reset code"
                            >
                              <KeyRound size={13} /> Reset
                            </button>
                          ) : (
                            <button
                              type="button"
                              className="btn btn-outline btn-sm"
                              onClick={() => runAction(u, "invite")}
                              disabled={busyId === u.id}
                              title="Send / generate a new invitation code"
                            >
                              <UserPlus size={13} /> Invite
                            </button>
                          )
                        )}

                        {u.role === "student" && (
                          <button
                            type="button"
                            className="btn btn-outline btn-sm"
                            onClick={() => setViewHistoryStudentId(u.id)}
                            title="View student academic history & performance"
                          >
                            <BarChart3 size={13} /> History
                          </button>
                        )}

                        {isAdmin && u.role === "student" && !isDeactivated && (
                          <button
                            type="button"
                            className="btn btn-outline btn-sm"
                            onClick={() => openEnrollModal(u)}
                            disabled={busyId === u.id}
                            title="Enroll in class and assign/edit official roll number"
                          >
                            {u.roll_number ? "Edit Roll No." : "Assign Roll No."}
                          </button>
                        )}

                        {isAdmin && !isSelf && u.role === "student" && !isDeactivated && (
                          <button
                            type="button"
                            className="btn btn-outline btn-sm"
                            onClick={() => handleRoleChange(u, "teacher")}
                            disabled={busyId === u.id}
                            title="Promote student to teacher"
                          >
                            <ArrowUpCircle size={13} /> Promote
                          </button>
                        )}

                        {isAdmin && !isSelf && u.role === "teacher" && !isDeactivated && (
                          <button
                            type="button"
                            className="btn btn-outline btn-sm"
                            onClick={() => handleRoleChange(u, "student")}
                            disabled={busyId === u.id}
                            title="Demote teacher to student"
                          >
                            <ArrowDownCircle size={13} /> Demote
                          </button>
                        )}

                        {isAdmin && !isSelf && (
                          <button
                            type="button"
                            className="btn btn-outline btn-sm"
                            style={{ color: isDeactivated ? "#15803d" : "#b91c1c" }}
                            onClick={() => handleToggleActive(u)}
                            disabled={busyId === u.id}
                            title={isDeactivated ? "Reactivate account" : "Deactivate account"}
                          >
                            {isDeactivated ? <UserCheck size={13} /> : <UserX size={13} />}
                            {isDeactivated ? " Reactivate" : " Deactivate"}
                          </button>
                        )}

                        {isAdmin && !isSelf && u.role === "student" && (
                          <button
                            type="button"
                            className="btn btn-outline btn-sm"
                            style={{ color: "#991b1b", borderColor: "#fca5a5" }}
                            onClick={() => openDeleteModal(u)}
                            disabled={busyId === u.id}
                            title="Permanently delete student account and associated records"
                          >
                            <Trash2 size={13} /> Delete
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <Pagination
          page={currentPage}
          totalPages={totalPages}
          totalItems={visible.length}
          pageSize={PAGE_SIZE}
          onPageChange={setPage}
        />
        </>
      )}
      </SectionCard>

      {confirmAction && (
        <ConfirmationModal
          title={confirmAction.title}
          description={confirmAction.description}
          variant={confirmAction.variant}
          confirmLabel={confirmAction.confirmLabel}
          loading={Boolean(busyId)}
          onConfirm={confirmAction.onConfirm}
          onCancel={() => setConfirmAction(null)}
        />
      )}

      {/* Admin Roll Number & Class Enrollment Modal */}
      {enrollTarget && (
        <div className="modal-backdrop" onClick={() => setEnrollTarget(null)}>
          <div className="modal-card" style={{ maxWidth: 460, width: "95%" }} onClick={(e) => e.stopPropagation()}>
            <div className="section-head" style={{ marginBottom: 12 }}>
              <h3 style={{ margin: 0, fontSize: 17 }}>Assign Class &amp; Official Roll Number</h3>
              <button type="button" className="btn btn-outline btn-sm" onClick={() => setEnrollTarget(null)}>
                <X size={14} />
              </button>
            </div>
            <p style={{ fontSize: 12.5, color: "var(--text-muted)", marginBottom: 12 }}>
              Student: <strong>{enrollTarget.name}</strong> ({enrollTarget.email}) · ID: STU-{String(enrollTarget.id).padStart(4, "0")}
            </p>
            <form onSubmit={handleAdminEnrollSubmit} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              <div>
                <label className="form-label">Course / Class / Academic Year / Division *</label>
                <select
                  className="form-select"
                  required
                  value={enrollCourseId}
                  onChange={(e) => setEnrollCourseId(e.target.value)}
                >
                  <option value="">— Select Class / Course —</option>
                  {courses.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name} ({c.academic_year} · Div {c.division || "All"})
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="form-label">Official Roll Number *</label>
                <input
                  className="form-input"
                  required
                  placeholder="e.g. 1 or CS-01"
                  value={enrollRollNumber}
                  onChange={(e) => setEnrollRollNumber(e.target.value)}
                />
              </div>
              <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
                <button type="button" className="btn btn-outline" onClick={() => setEnrollTarget(null)}>
                  Cancel
                </button>
                <button type="submit" className="btn btn-primary" disabled={enrolling}>
                  {enrolling ? "Saving…" : "Save Roll Number"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Admin Permanent Student Deletion Confirmation Modal */}
      {deleteTarget && (
        <div className="modal-backdrop" onClick={() => !deletingStudent && setDeleteTarget(null)}>
          <div className="modal-card" style={{ maxWidth: 500, width: "95%" }} onClick={(e) => e.stopPropagation()}>
            <div className="section-head" style={{ marginBottom: 12 }}>
              <h3 style={{ margin: 0, fontSize: 17, color: "#991b1b", display: "flex", alignItems: "center", gap: 8 }}>
                <AlertTriangle size={18} /> Permanently Delete Student Account
              </h3>
              <button
                type="button"
                className="btn btn-outline btn-sm"
                onClick={() => setDeleteTarget(null)}
                disabled={deletingStudent}
              >
                <X size={14} />
              </button>
            </div>
            <p style={{ fontSize: 13, marginBottom: 10 }}>
              You are about to <strong>permanently delete</strong> <strong>{deleteTarget.name}</strong> ({deleteTarget.email}).
              This operation is <strong>irreversible</strong> and removes the student&apos;s submissions, practicals, test records, and course memberships.
              Shared problems and other students remain unaffected.
            </p>
            {deleteLoadingPreview ? (
              <div style={{ fontSize: 12.5, color: "var(--text-muted)", marginBottom: 12 }}>
                Inspecting dependent academic records…
              </div>
            ) : deletePreview ? (
              <div
                style={{
                  padding: 10,
                  borderRadius: 8,
                  background: "#fef2f2",
                  border: "1px solid #fecaca",
                  fontSize: 12.5,
                  marginBottom: 12,
                }}
              >
                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6 }}>
                  <div>Submissions: <strong>{deletePreview.dependent_counts?.submissions ?? 0}</strong></div>
                  <div>Practicals: <strong>{deletePreview.dependent_counts?.academic_practical_students ?? 0}</strong></div>
                  <div>Assignments: <strong>{deletePreview.dependent_counts?.assignment_students ?? 0}</strong></div>
                  <div>Coding Tests: <strong>{deletePreview.dependent_counts?.coding_test_students ?? 0}</strong></div>
                  <div>Course Memberships: <strong>{deletePreview.dependent_counts?.course_memberships ?? 0}</strong></div>
                  <div>Est. Reclaimable: <strong>{deletePreview.estimated_reclaimable_mb ?? 0} MB</strong></div>
                </div>
              </div>
            ) : null}
            <form onSubmit={handleConfirmPermanentDelete} style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <div>
                <label className="form-label" style={{ fontSize: 12.5 }}>
                  Type <code>{deleteTarget.email}</code> to confirm permanent deletion:
                </label>
                <input
                  className="form-input"
                  required
                  placeholder={deleteTarget.email}
                  value={deleteConfirmEmail}
                  onChange={(e) => setDeleteConfirmEmail(e.target.value)}
                />
              </div>
              <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
                <button
                  type="button"
                  className="btn btn-outline"
                  onClick={() => setDeleteTarget(null)}
                  disabled={deletingStudent}
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="btn btn-primary"
                  style={{ background: "#b91c1c", borderColor: "#b91c1c" }}
                  disabled={
                    deletingStudent ||
                    deleteLoadingPreview ||
                    deleteConfirmEmail.trim().toLowerCase() !== String(deleteTarget.email || "").toLowerCase()
                  }
                >
                  <Trash2 size={14} /> {deletingStudent ? "Deleting…" : "Permanently Delete"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
