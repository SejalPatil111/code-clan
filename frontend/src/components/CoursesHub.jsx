import { useCallback, useEffect, useState } from "react";
import {
  Archive,
  BookOpen,
  Building2,
  GraduationCap,
  KeyRound,
  PlusCircle,
  RefreshCw,
  Search,
  Users,
  X,
} from "lucide-react";
import { createCourse, fetchCourses, joinCourseByCode } from "../api";
import CourseDetail from "./CourseDetail";
import { EmptyState } from "./ui";
import "./dashboard.css";

const ACADEMIC_YEARS = ["First Year", "Second Year", "Third Year", "Fourth Year", "Custom"];
const DEPARTMENTS = [
  "Artificial Intelligence & Data Science",
  "Computer Engineering",
  "Information Technology",
  "Electronics & Telecommunication",
  "Mechanical Engineering",
  "Civil Engineering",
  "General",
];

const EMPTY_FORM = {
  name: "",
  academic_year: "Third Year",
  department: "Artificial Intelligence & Data Science",
  division: "A",
  semester: "5",
  batch: "",
  academic_session: "2026-2027",
  description: "",
  status: "active",
};

/**
 * My Courses / My Clans landing hub for both Teachers/Admins and Students.
 */
export default function CoursesHub({ currentUser, onNavigate }) {
  const isTeacher = currentUser.role === "teacher" || currentUser.role === "admin";
  const [courses, setCourses] = useState([]);
  const [statusFilter, setStatusFilter] = useState("active");
  const [search, setSearch] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const [selectedCourseId, setSelectedCourseId] = useState(null);
  const [showCreate, setShowCreate] = useState(false);
  const [form, setForm] = useState(EMPTY_FORM);
  const [saving, setSaving] = useState(false);

  const [joinCode, setJoinCode] = useState("");
  const [joinMsg, setJoinMsg] = useState(null);
  const [joining, setJoining] = useState(false);

  const fetchData = useCallback(
    () =>
      fetchCourses({ status: isTeacher ? statusFilter : "active", search })
        .then((rows) => {
          setCourses(rows || []);
          setError(null);
        })
        .catch((err) => setError(err.message))
        .finally(() => setLoading(false)),
    [isTeacher, statusFilter, search]
  );

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  const reload = () => {
    setLoading(true);
    fetchData();
  };

  const handleCreate = async (e) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const created = await createCourse(form);
      setShowCreate(false);
      setForm(EMPTY_FORM);
      setSelectedCourseId(created.id);
      fetchData();
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  };

  const handleJoin = async (e) => {
    e.preventDefault();
    if (!joinCode.trim()) return;
    setJoining(true);
    setJoinMsg(null);
    try {
      const res = await joinCourseByCode(joinCode.trim());
      setJoinCode("");
      setJoinMsg({ type: "success", text: `Enrolled in "${res.course.name}"!` });
      fetchData();
    } catch (err) {
      setJoinMsg({ type: "error", text: err.message });
    } finally {
      setJoining(false);
    }
  };

  if (selectedCourseId) {
    return (
      <CourseDetail
        courseId={selectedCourseId}
        currentUser={currentUser}
        allCourses={courses}
        onBack={() => {
          setSelectedCourseId(null);
          reload();
        }}
        onNavigate={onNavigate}
      />
    );
  }

  return (
    <div className="dash">
      {/* Header Bar */}
      <div className="card">
        <div className="section-head" style={{ flexWrap: "wrap", gap: 12 }}>
          <div>
            <h2 style={{ fontSize: 20, margin: 0, display: "flex", alignItems: "center", gap: 8 }}>
              <GraduationCap size={22} color="#4f46e5" />
              {isTeacher ? "My Courses / My Clans" : "My Enrolled Courses"}
            </h2>
            <p style={{ color: "var(--text-muted)", fontSize: 13, margin: "4px 0 0" }}>
              {isTeacher
                ? "Create and manage department classes, student enrollments, course activities, leaderboards, analytics, and reports."
                : "Access your enrolled classes, course-specific assignments, tests, analytics, and leaderboards."}
            </p>
          </div>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
            <div style={{ position: "relative" }}>
              <Search size={14} style={{ position: "absolute", left: 10, top: 11, color: "var(--text-muted)" }} />
              <input
                className="form-input"
                style={{ paddingLeft: 30, width: 200 }}
                placeholder="Search courses…"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
            </div>
            {isTeacher && (
              <select className="form-select" value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
                <option value="active">Active</option>
                <option value="archived">Archived</option>
                <option value="all">All</option>
              </select>
            )}
            <button className="btn btn-outline btn-sm" onClick={reload} disabled={loading}>
              <RefreshCw size={13} /> Refresh
            </button>
            {isTeacher && (
              <button className="btn btn-primary btn-sm" onClick={() => setShowCreate(true)}>
                <PlusCircle size={14} /> Create Course
              </button>
            )}
          </div>
        </div>

        {/* Student Join by Code */}
        {!isTeacher && (
          <form
            onSubmit={handleJoin}
            style={{
              display: "flex",
              gap: 8,
              alignItems: "center",
              flexWrap: "wrap",
              marginTop: 14,
              paddingTop: 12,
              borderTop: "1px solid var(--border)",
            }}
          >
            <KeyRound size={15} color="#4f46e5" />
            <span style={{ fontSize: 13, fontWeight: 600 }}>Have a course enrollment code?</span>
            <input
              className="form-input"
              style={{ width: 180, textTransform: "uppercase" }}
              placeholder="e.g. ABCD-1234"
              value={joinCode}
              onChange={(e) => setJoinCode(e.target.value)}
            />
            <button type="submit" className="btn btn-primary btn-sm" disabled={joining}>
              {joining ? "Joining…" : "Join Course"}
            </button>
            {joinMsg && (
              <span
                style={{
                  fontSize: 12,
                  fontWeight: 600,
                  color: joinMsg.type === "error" ? "#dc2626" : "#059669",
                }}
              >
                {joinMsg.text}
              </span>
            )}
          </form>
        )}
      </div>

      {error && <div className="auth-error">{error}</div>}

      {/* Course Cards Grid */}
      {courses.length === 0 ? (
        <div className="card">
          <EmptyState>
            {loading
              ? "Loading courses…"
              : isTeacher
              ? "No courses yet. Click 'Create Course' to set up your first class (e.g. Third Year AI & DS)."
              : "You are not enrolled in any active courses yet. Enter an enrollment code above or ask your teacher."}
          </EmptyState>
        </div>
      ) : (
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fill, minmax(300px, 1fr))",
            gap: 16,
          }}
        >
          {courses.map((c) => {
            const totalActs =
              (c.activity_counts?.assignment || 0) +
              (c.activity_counts?.practical || 0) +
              (c.activity_counts?.coding_test || 0);
            return (
              <div
                key={c.id}
                className="card"
                style={{
                  cursor: "pointer",
                  display: "flex",
                  flexDirection: "column",
                  justifyContent: "space-between",
                  gap: 12,
                  borderTop: c.status === "archived" ? "3px solid #94a3b8" : "3px solid #4f46e5",
                }}
                onClick={() => setSelectedCourseId(c.id)}
              >
                <div>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 8 }}>
                    <h3 style={{ margin: 0, fontSize: 16, color: "var(--text-main)" }}>{c.name}</h3>
                    <span className={`badge ${c.status === "archived" ? "badge-hard" : "badge-easy"}`}>
                      {c.status === "archived" ? "Archived" : c.my_role}
                    </span>
                  </div>
                  <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 6, display: "flex", flexDirection: "column", gap: 3 }}>
                    <span style={{ display: "inline-flex", alignItems: "center", gap: 5 }}>
                      <Building2 size={12} /> {c.department}
                    </span>
                    <span>
                      {c.academic_year}
                      {c.division ? ` · Div ${c.division}` : ""}
                      {c.semester ? ` · Sem ${c.semester}` : ""}
                      {c.academic_session ? ` · ${c.academic_session}` : ""}
                    </span>
                  </div>
                  {c.description && (
                    <p style={{ fontSize: 12.5, color: "var(--text-muted)", marginTop: 8, marginBottom: 0 }}>
                      {c.description.slice(0, 110)}{c.description.length > 110 ? "…" : ""}
                    </p>
                  )}
                </div>

                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    paddingTop: 10,
                    borderTop: "1px solid var(--border)",
                    fontSize: 12,
                  }}
                >
                  <span style={{ display: "inline-flex", alignItems: "center", gap: 5, fontWeight: 600 }}>
                    <Users size={13} color="#2563eb" /> {c.student_count} Student{c.student_count !== 1 ? "s" : ""}
                  </span>
                  <span style={{ display: "inline-flex", alignItems: "center", gap: 5, color: "var(--text-muted)" }}>
                    <BookOpen size={13} /> {totalActs} Activit{totalActs !== 1 ? "ies" : "y"}
                  </span>
                  {c.is_legacy && (
                    <span className="badge badge-medium" title="Auto-migrated legacy department pool">
                      <Archive size={10} /> Legacy
                    </span>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Create Course Modal */}
      {showCreate && (
        <div
          style={{
            position: "fixed",
            inset: 0,
            background: "rgba(15,23,42,0.55)",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            zIndex: 1100,
            padding: 16,
          }}
          onClick={() => setShowCreate(false)}
        >
          <div
            className="card"
            style={{ width: "100%", maxWidth: 560, maxHeight: "90vh", overflowY: "auto" }}
            onClick={(e) => e.stopPropagation()}
          >
            <div className="section-head" style={{ marginBottom: 12 }}>
              <h3 style={{ margin: 0, fontSize: 18 }}>Create New Course / Class</h3>
              <button className="btn btn-outline btn-sm" onClick={() => setShowCreate(false)}>
                <X size={14} /> Close
              </button>
            </div>
            <form onSubmit={handleCreate} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              <div className="form-group" style={{ marginBottom: 0 }}>
                <label className="form-label">Course / Class Name *</label>
                <input
                  className="form-input"
                  required
                  placeholder="e.g. Third Year AI & DS - Div A"
                  value={form.name}
                  onChange={(e) => setForm({ ...form, name: e.target.value })}
                />
              </div>

              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
                <div className="form-group" style={{ marginBottom: 0 }}>
                  <label className="form-label">Academic Year</label>
                  <select
                    className="form-select"
                    value={form.academic_year}
                    onChange={(e) => setForm({ ...form, academic_year: e.target.value })}
                  >
                    {ACADEMIC_YEARS.map((y) => (
                      <option key={y} value={y}>{y}</option>
                    ))}
                  </select>
                </div>
                <div className="form-group" style={{ marginBottom: 0 }}>
                  <label className="form-label">Department</label>
                  <input
                    list="cc-dept-list"
                    className="form-input"
                    required
                    value={form.department}
                    onChange={(e) => setForm({ ...form, department: e.target.value })}
                  />
                  <datalist id="cc-dept-list">
                    {DEPARTMENTS.map((d) => (
                      <option key={d} value={d} />
                    ))}
                  </datalist>
                </div>
              </div>

              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr 1fr", gap: 8 }}>
                <div className="form-group" style={{ marginBottom: 0 }}>
                  <label className="form-label">Division</label>
                  <input className="form-input" placeholder="A" value={form.division} onChange={(e) => setForm({ ...form, division: e.target.value })} />
                </div>
                <div className="form-group" style={{ marginBottom: 0 }}>
                  <label className="form-label">Semester</label>
                  <input className="form-input" placeholder="5" value={form.semester} onChange={(e) => setForm({ ...form, semester: e.target.value })} />
                </div>
                <div className="form-group" style={{ marginBottom: 0 }}>
                  <label className="form-label">Batch</label>
                  <input className="form-input" placeholder="B1" value={form.batch} onChange={(e) => setForm({ ...form, batch: e.target.value })} />
                </div>
                <div className="form-group" style={{ marginBottom: 0 }}>
                  <label className="form-label">Session</label>
                  <input className="form-input" placeholder="2026-2027" value={form.academic_session} onChange={(e) => setForm({ ...form, academic_session: e.target.value })} />
                </div>
              </div>

              <div className="form-group" style={{ marginBottom: 0 }}>
                <label className="form-label">Description</label>
                <textarea
                  className="form-input"
                  rows={3}
                  placeholder="Course objectives, syllabus notes, or announcements…"
                  value={form.description}
                  onChange={(e) => setForm({ ...form, description: e.target.value })}
                />
              </div>

              <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 4 }}>
                <button type="button" className="btn btn-outline" onClick={() => setShowCreate(false)}>
                  Cancel
                </button>
                <button type="submit" className="btn btn-primary" disabled={saving}>
                  <PlusCircle size={14} /> {saving ? "Creating…" : "Create Course"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
