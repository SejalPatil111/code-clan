import { useCallback, useEffect, useState } from "react";
import {
  ArrowLeft,
  ArrowRightLeft,
  Award,
  BarChart3,
  BookOpen,
  Clock,
  Copy,
  Download,
  FileCode2,
  FileSpreadsheet,
  KeyRound,
  LayoutDashboard,
  Pencil,
  PlusCircle,
  RefreshCw,
  Save,
  Settings,
  Trash2,
  Upload,
  UserPlus,
  Users,
  X,
  Zap,
} from "lucide-react";
import {
  addCourseTeacher,
  archiveCourse,
  attachCourseActivity,
  detachCourseActivity,
  enrollCourseStudents,
  fetchAssignments,
  fetchAvailableCourseStudents,
  fetchCodingTests,
  fetchCourseActivities,
  fetchCourseAnalytics,
  fetchCourseDetail,
  fetchCourseLeaderboard,
  fetchCourseStudents,
  fetchCourseTeachers,
  fetchPracticals,
  importCourseStudentsFile,
  regenerateCourseJoinCode,
  removeCourseStudent,
  removeCourseTeacher,
  transferCourseOwnership,
  transferCourseStudent,
  updateCourse,
  updateCourseTeacherRole,
  updateStudentRollNumber,
} from "../api";
import { BarChart } from "./AnalyticsCharts";
import ExportReportsModal from "./ExportReportsModal";
import StudentAnalytics from "./StudentAnalytics";
import { AssignmentStatusBadge, EmptyState, SectionCard, StatCard } from "./ui";
import { formatDate } from "./format";
import "./dashboard.css";

const TEACHER_TABS = [
  { id: "overview", label: "Overview", icon: LayoutDashboard },
  { id: "students", label: "Students", icon: Users },
  { id: "assignments", label: "Assignments", icon: BookOpen },
  { id: "practicals", label: "Practicals", icon: FileCode2 },
  { id: "coding_tests", label: "Coding Tests", icon: Clock },
  { id: "analytics", label: "Analytics", icon: BarChart3 },
  { id: "leaderboard", label: "Leaderboard", icon: Award },
  { id: "reports", label: "Reports", icon: FileSpreadsheet },
  { id: "settings", label: "Settings", icon: Settings },
];

const STUDENT_TABS = [
  { id: "overview", label: "Overview", icon: LayoutDashboard },
  { id: "assignments", label: "Assignments", icon: BookOpen },
  { id: "practicals", label: "Practicals", icon: FileCode2 },
  { id: "coding_tests", label: "Coding Tests", icon: Clock },
  { id: "analytics", label: "My Course Analytics", icon: BarChart3 },
  { id: "leaderboard", label: "Leaderboard", icon: Award },
];

export default function CourseDetail({ courseId, currentUser, allCourses = [], onBack, onNavigate }) {
  const isStaff = currentUser.role === "teacher" || currentUser.role === "admin";
  const tabs = isStaff ? TEACHER_TABS : STUDENT_TABS;

  const [tab, setTab] = useState("overview");
  const [course, setCourse] = useState(null);
  const [activities, setActivities] = useState(null);
  const [students, setStudents] = useState([]);
  const [teachers, setTeachers] = useState([]);
  const [leaderboard, setLeaderboard] = useState([]);
  const [lbPeriod, setLbPeriod] = useState("overall");
  const [analytics, setAnalytics] = useState(null);
  const [analyticsPeriod, setAnalyticsPeriod] = useState("monthly");
  const [drillStudentId, setDrillStudentId] = useState(null);
  const [showExportModal, setShowExportModal] = useState(false);

  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [loading, setLoading] = useState(true);

  // Enrollment controls
  const [availSearch, setAvailSearch] = useState("");
  const [availStudents, setAvailStudents] = useState([]);
  const [selectedToEnroll, setSelectedToEnroll] = useState([]);
  const [transferTarget, setTransferTarget] = useState("");
  const [editingRollUserId, setEditingRollUserId] = useState(null);
  const [editingRollValue, setEditingRollValue] = useState("");
  const [savingRoll, setSavingRoll] = useState(false);

  // Attach activity controls
  const [allAssignments, setAllAssignments] = useState([]);
  const [allPracticals, setAllPracticals] = useState([]);
  const [allTests, setAllTests] = useState([]);
  const [attachId, setAttachId] = useState("");

  // Settings / Co-teachers controls
  const [editForm, setEditForm] = useState(null);
  const [newTeacherEmail, setNewTeacherEmail] = useState("");
  const [newTeacherRole, setNewTeacherRole] = useState("editor");

  const loadCore = useCallback(() => {
    const reqs = [
      fetchCourseDetail(courseId),
      fetchCourseActivities(courseId),
      fetchCourseLeaderboard(courseId, lbPeriod),
    ];
    if (isStaff) {
      reqs.push(fetchCourseStudents(courseId));
      reqs.push(fetchCourseTeachers(courseId));
      reqs.push(fetchCourseAnalytics(courseId, { period: analyticsPeriod }));
    }
    return Promise.all(reqs)
      .then((res) => {
        const c = res[0];
        setCourse(c);
        setEditForm({
          name: c.name || "",
          academic_year: c.academic_year || "",
          department: c.department || "",
          division: c.division || "",
          semester: c.semester || "",
          batch: c.batch || "",
          academic_session: c.academic_session || "",
          description: c.description || "",
          status: c.status || "active",
        });
        setActivities(res[1]);
        setLeaderboard(res[2]?.entries || []);
        if (isStaff) {
          setStudents(res[3] || []);
          setTeachers(res[4] || []);
          setAnalytics(res[5] || null);
        }
        setError(null);
      })
      .catch((err) => setError(err.message))
      .finally(() => setLoading(false));
  }, [courseId, isStaff, lbPeriod, analyticsPeriod]);

  useEffect(() => {
    loadCore();
  }, [loadCore]);

  useEffect(() => {
    if (!isStaff || tab !== "students") return;
    fetchAvailableCourseStudents(courseId, availSearch)
      .then((rows) => setAvailStudents(rows || []))
      .catch(() => {});
  }, [isStaff, tab, courseId, availSearch, students.length]);

  useEffect(() => {
    if (!isStaff) return;
    if (tab === "assignments" && allAssignments.length === 0) {
      fetchAssignments().then((r) => setAllAssignments(r || [])).catch(() => {});
    } else if (tab === "practicals" && allPracticals.length === 0) {
      fetchPracticals().then((r) => setAllPracticals(r || [])).catch(() => {});
    } else if (tab === "coding_tests" && allTests.length === 0) {
      fetchCodingTests().then((r) => setAllTests(r || [])).catch(() => {});
    }
  }, [isStaff, tab, allAssignments.length, allPracticals.length, allTests.length]);

  const reload = () => {
    setLoading(true);
    loadCore();
  };

  const handleBulkEnroll = async () => {
    if (selectedToEnroll.length === 0) return;
    setNotice(null);
    setError(null);
    try {
      const res = await enrollCourseStudents(courseId, selectedToEnroll);
      setSelectedToEnroll([]);
      setNotice(`Enrolled ${res.enrolled} student(s) (${res.reactivated} reactivated, ${res.already_enrolled} already enrolled).`);
      reload();
    } catch (err) {
      setError(err.message);
    }
  };

  const handleFileImport = async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setNotice(null);
    setError(null);
    try {
      const b64 = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result || "").split(",")[1] || "");
        reader.onerror = reject;
        reader.readAsDataURL(file);
      });
      const res = await importCourseStudentsFile(courseId, file.name, b64);
      setNotice(
        `Import complete: ${res.enrolled} enrolled, ${res.already_enrolled} already in course, ${res.not_found_count} email(s) not registered.`
      );
      reload();
    } catch (err) {
      setError(err.message);
    } finally {
      e.target.value = "";
    }
  };

  const handleRemoveStudent = async (stu) => {
    if (!window.confirm(`Remove ${stu.name} from this course? Their historical submissions will be preserved.`)) return;
    try {
      await removeCourseStudent(courseId, stu.user_id);
      setNotice(`Removed ${stu.name} from course.`);
      reload();
    } catch (err) {
      setError(err.message);
    }
  };

  const handleSaveRollNumber = async (stu) => {
    const trimmed = editingRollValue.trim();
    if (!trimmed) {
      setError("Roll number cannot be empty.");
      return;
    }
    setSavingRoll(true);
    setError(null);
    setNotice(null);
    try {
      await updateStudentRollNumber(courseId, stu.user_id, trimmed);
      setEditingRollUserId(null);
      setEditingRollValue("");
      setNotice(`Updated roll number for ${stu.name} to ${trimmed}.`);
      reload();
    } catch (err) {
      setError(err.message);
    } finally {
      setSavingRoll(false);
    }
  };

  const handleTransferStudent = async (stu) => {
    const targetId = Number(transferTarget);
    if (!targetId) {
      setError("Select a target course from the transfer dropdown first.");
      return;
    }
    try {
      await transferCourseStudent(courseId, stu.user_id, targetId);
      setNotice(`Transferred ${stu.name} to target course.`);
      reload();
    } catch (err) {
      setError(err.message);
    }
  };

  const handleAttachActivity = async (activityType) => {
    if (!attachId) return;
    try {
      const res = await attachCourseActivity(courseId, activityType, Number(attachId));
      setAttachId("");
      setNotice(`Assigned ${activityType.replace("_", " ")} to course (${res.assigned_students_count} students synced).`);
      reload();
    } catch (err) {
      setError(err.message);
    }
  };

  const handleDetachActivity = async (activityType, activityId) => {
    try {
      await detachCourseActivity(courseId, activityType, activityId);
      setNotice("Activity detached from course.");
      reload();
    } catch (err) {
      setError(err.message);
    }
  };

  const handleSaveSettings = async (e) => {
    e.preventDefault();
    try {
      await updateCourse(courseId, editForm);
      setNotice("Course details updated.");
      reload();
    } catch (err) {
      setError(err.message);
    }
  };

  const handleAddTeacher = async (e) => {
    e.preventDefault();
    if (!newTeacherEmail.trim()) return;
    try {
      await addCourseTeacher(courseId, { email: newTeacherEmail.trim(), teacher_role: newTeacherRole });
      setNewTeacherEmail("");
      setNotice("Teacher added to course.");
      reload();
    } catch (err) {
      setError(err.message);
    }
  };

  if (drillStudentId) {
    return (
      <StudentAnalytics
        studentId={drillStudentId}
        courseId={courseId}
        isTeacherView={true}
        onClose={() => setDrillStudentId(null)}
      />
    );
  }

  const otherCourses = allCourses.filter((c) => c.id !== courseId && c.status === "active");
  const canEdit = Boolean(course?.can_edit);
  const canManageTeachers = Boolean(course?.can_manage_teachers);

  return (
    <div className="dash">
      {/* Top Course Banner */}
      <div className="card">
        <div className="section-head" style={{ flexWrap: "wrap", gap: 10 }}>
          <div>
            <button className="btn btn-outline btn-sm" onClick={onBack} style={{ marginBottom: 8 }}>
              <ArrowLeft size={13} /> All Courses
            </button>
            <h2 style={{ margin: 0, fontSize: 22 }}>{course ? course.name : "Loading course…"}</h2>
            {course && (
              <p style={{ margin: "4px 0 0", fontSize: 13, color: "var(--text-muted)" }}>
                {course.department} · {course.academic_year}
                {course.division ? ` · Div ${course.division}` : ""}
                {course.semester ? ` · Sem ${course.semester}` : ""}
                {course.batch ? ` · Batch ${course.batch}` : ""}
                {course.academic_session ? ` · ${course.academic_session}` : ""}
                {" · Owner: "}{course.owner_name}
              </p>
            )}
          </div>
          <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
            {isStaff && course?.join_code && (
              <div
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 6,
                  padding: "6px 10px",
                  borderRadius: 8,
                  border: "1px dashed var(--border)",
                  fontSize: 12,
                  fontWeight: 700,
                }}
              >
                <KeyRound size={13} color="#4f46e5" />
                Join Code: <code>{course.join_code}</code>
                <button
                  className="btn btn-outline btn-sm"
                  style={{ padding: "2px 6px" }}
                  onClick={() => {
                    navigator.clipboard?.writeText(course.join_code);
                    setNotice("Join code copied!");
                  }}
                >
                  <Copy size={11} />
                </button>
              </div>
            )}
            <button className="btn btn-outline btn-sm" onClick={reload} disabled={loading}>
              <RefreshCw size={13} /> Refresh
            </button>
            {isStaff && (
              <button className="btn btn-primary btn-sm" onClick={() => setShowExportModal(true)}>
                <Download size={13} /> Export Reports
              </button>
            )}
          </div>
        </div>

        {/* Navigation Tabs */}
        <div
          style={{
            display: "flex",
            gap: 6,
            flexWrap: "wrap",
            marginTop: 14,
            paddingTop: 12,
            borderTop: "1px solid var(--border)",
          }}
        >
          {tabs.map((t) => {
            const Icon = t.icon;
            const active = tab === t.id;
            return (
              <button
                key={t.id}
                className={`btn btn-sm ${active ? "btn-primary" : "btn-outline"}`}
                onClick={() => {
                  setTab(t.id);
                  setAttachId("");
                  setNotice(null);
                }}
              >
                <Icon size={13} /> {t.label}
              </button>
            );
          })}
        </div>
      </div>

      {error && <div className="auth-error">{error}</div>}
      {notice && (
        <div style={{ padding: "10px 14px", borderRadius: 8, background: "#ecfdf5", color: "#065f46", fontSize: 13, fontWeight: 600 }}>
          {notice}
        </div>
      )}

      {/* TAB 1: OVERVIEW */}
      {tab === "overview" && course && (
        <>
          <div className="stat-grid">
            <StatCard icon={Users} label="Enrolled Students" value={course.student_count} color="#2563eb" />
            <StatCard icon={BookOpen} label="Assignments" value={course.activity_counts?.assignment || 0} color="#0ea5e9" />
            <StatCard icon={FileCode2} label="Practicals" value={course.activity_counts?.practical || 0} color="#10b981" />
            <StatCard icon={Clock} label="Coding Tests" value={course.activity_counts?.coding_test || 0} color="#f59e0b" />
            {isStaff && analytics?.summary && (
              <StatCard icon={Award} label="Average Marks" value={`${analytics.summary.average_class_marks}%`} hint={`Course XP: ${analytics.summary.total_course_xp}`} color="#8b5cf6" />
            )}
          </div>
          {course.description && (
            <SectionCard title="Course Description & Notes">
              <p style={{ margin: 0, fontSize: 14, whiteSpace: "pre-wrap" }}>{course.description}</p>
            </SectionCard>
          )}
          <SectionCard title="Top Students in This Course" action={<button className="btn btn-outline btn-sm" onClick={() => setTab("leaderboard")}>Full Leaderboard</button>}>
            {leaderboard.length === 0 ? (
              <EmptyState>No ranked students in this course yet.</EmptyState>
            ) : (
              <div className="table-container">
                <table className="clan-table">
                  <thead>
                    <tr><th>Rank</th><th>Student</th><th>Course XP</th><th>Problems Solved</th><th>Tests</th></tr>
                  </thead>
                  <tbody>
                    {leaderboard.slice(0, 5).map((r) => (
                      <tr key={r.user_id}>
                        <td style={{ fontWeight: 700 }}>#{r.rank}</td>
                        <td style={{ fontWeight: 600 }}>{r.name}</td>
                        <td><span style={{ color: "var(--primary)", fontWeight: 700 }}><Zap size={12} /> {r.xp} XP</span></td>
                        <td>{r.problems_solved}</td>
                        <td>{r.tests_completed}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </SectionCard>
        </>
      )}

      {/* TAB 2: STUDENTS (Teacher/Admin) */}
      {isStaff && tab === "students" && (
        <>
          {canEdit && (
            <SectionCard title="Enroll Students (Search, Bulk Select, or CSV/Excel Import)">
              <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center", marginBottom: 10 }}>
                <input
                  className="form-input"
                  style={{ width: 240 }}
                  placeholder="Search registered students…"
                  value={availSearch}
                  onChange={(e) => setAvailSearch(e.target.value)}
                />
                <button className="btn btn-primary btn-sm" disabled={selectedToEnroll.length === 0} onClick={handleBulkEnroll}>
                  <UserPlus size={13} /> Enroll Selected ({selectedToEnroll.length})
                </button>
                <label className="btn btn-outline btn-sm" style={{ cursor: "pointer" }}>
                  <Upload size={13} /> Import CSV / Excel
                  <input type="file" accept=".csv,.xlsx" style={{ display: "none" }} onChange={handleFileImport} />
                </label>
              </div>
              {availStudents.length > 0 && (
                <div style={{ maxHeight: 160, overflowY: "auto", border: "1px solid var(--border)", borderRadius: 8, padding: 8, display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(220px, 1fr))", gap: 6 }}>
                  {availStudents.map((u) => (
                    <label key={u.id} style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 12.5 }}>
                      <input
                        type="checkbox"
                        checked={selectedToEnroll.includes(u.id)}
                        onChange={() =>
                          setSelectedToEnroll((prev) =>
                            prev.includes(u.id) ? prev.filter((x) => x !== u.id) : [...prev, u.id]
                          )
                        }
                      />
                      <span><strong>{u.name}</strong> ({u.email})</span>
                    </label>
                  ))}
                </div>
              )}
            </SectionCard>
          )}

          <SectionCard
            title={`Enrolled Students (${students.length})`}
            action={
              canEdit && otherCourses.length > 0 && (
                <select className="form-select" value={transferTarget} onChange={(e) => setTransferTarget(e.target.value)}>
                  <option value="">Transfer target course…</option>
                  {otherCourses.map((oc) => (
                    <option key={oc.id} value={oc.id}>{oc.name}</option>
                  ))}
                </select>
              )
            }
          >
            {students.length === 0 ? (
              <EmptyState>No students enrolled in this course yet.</EmptyState>
            ) : (
              <div className="table-container">
                <table className="clan-table">
                  <thead>
                    <tr>
                      <th>Roll No.</th>
                      <th>Student</th>
                      <th>Course XP</th>
                      <th>Rank</th>
                      <th>Joined</th>
                      <th>Status</th>
                      <th>Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {students.map((s) => (
                      <tr key={s.user_id}>
                        <td style={{ fontFamily: "monospace", fontWeight: 700, color: s.roll_number ? "var(--primary)" : "var(--text-muted)" }}>
                          {editingRollUserId === s.user_id ? (
                            <div style={{ display: "flex", alignItems: "center", gap: 4 }}>
                              <input
                                className="form-input"
                                style={{ width: 90, padding: "4px 6px", fontSize: 12, fontFamily: "monospace" }}
                                value={editingRollValue}
                                onChange={(e) => setEditingRollValue(e.target.value)}
                                onKeyDown={(e) => {
                                  if (e.key === "Enter") handleSaveRollNumber(s);
                                  if (e.key === "Escape") setEditingRollUserId(null);
                                }}
                                autoFocus
                              />
                              <button
                                type="button"
                                className="btn btn-primary btn-sm"
                                style={{ padding: "3px 6px" }}
                                disabled={savingRoll}
                                onClick={() => handleSaveRollNumber(s)}
                                title="Save roll number"
                              >
                                <Save size={11} />
                              </button>
                              <button
                                type="button"
                                className="btn btn-outline btn-sm"
                                style={{ padding: "3px 6px" }}
                                onClick={() => setEditingRollUserId(null)}
                                title="Cancel"
                              >
                                <X size={11} />
                              </button>
                            </div>
                          ) : (
                            <div style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                              <span>{s.roll_number || "—"}</span>
                              {canEdit && (
                                <button
                                  type="button"
                                  className="btn btn-outline btn-sm"
                                  style={{ padding: "2px 5px" }}
                                  onClick={() => {
                                    setEditingRollUserId(s.user_id);
                                    setEditingRollValue(s.roll_number || "");
                                  }}
                                  title="Edit roll number"
                                >
                                  <Pencil size={11} />
                                </button>
                              )}
                            </div>
                          )}
                        </td>
                        <td>
                          <div style={{ fontWeight: 600 }}>{s.name}</div>
                          <div style={{ fontSize: 11, color: "var(--text-muted)" }}>{s.email}</div>
                        </td>
                        <td style={{ fontWeight: 700, color: "var(--primary)" }}>{s.course_xp} XP</td>
                        <td>{s.course_rank ? `#${s.course_rank}` : "—"}</td>
                        <td style={{ fontSize: 12 }}>{formatDate(s.joined_at)}</td>
                        <td><span className="badge badge-easy">{s.enrollment_status}</span></td>
                        <td style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                          <button className="btn btn-outline btn-sm" onClick={() => setDrillStudentId(s.user_id)}>
                            <BarChart3 size={12} /> Analytics
                          </button>
                          {canEdit && otherCourses.length > 0 && (
                            <button className="btn btn-outline btn-sm" onClick={() => handleTransferStudent(s)} title="Transfer to selected target course">
                              <ArrowRightLeft size={12} /> Transfer
                            </button>
                          )}
                          {canEdit && (
                            <button className="btn btn-outline btn-sm" onClick={() => handleRemoveStudent(s)} title="Remove from course">
                              <Trash2 size={12} />
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </SectionCard>
        </>
      )}

      {/* TAB 3: ASSIGNMENTS */}
      {tab === "assignments" && (
        <SectionCard
          title={`Course Assignments (${activities?.assignments?.length || 0})`}
          action={
            isStaff && canEdit && (
              <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
                <select className="form-select" value={attachId} onChange={(e) => setAttachId(e.target.value)}>
                  <option value="">Attach existing assignment…</option>
                  {allAssignments.map((a) => (
                    <option key={a.id} value={a.id}>#{a.id} {a.title}</option>
                  ))}
                </select>
                <button className="btn btn-primary btn-sm" disabled={!attachId} onClick={() => handleAttachActivity("assignment")}>
                  <PlusCircle size={13} /> Attach
                </button>
              </div>
            )
          }
        >
          {!activities || activities.assignments.length === 0 ? (
            <EmptyState>No assignments mapped to this course yet.</EmptyState>
          ) : (
            <div className="table-container">
              <table className="clan-table">
                <thead>
                  <tr><th>Title</th><th>Deadline</th><th>Problems</th>{!isStaff && <th>My Status</th>}<th>Action</th></tr>
                </thead>
                <tbody>
                  {activities.assignments.map((a) => (
                    <tr key={a.id}>
                      <td style={{ fontWeight: 600 }}>{a.title}</td>
                      <td style={{ fontSize: 12 }}>{a.deadline ? formatDate(a.deadline) : "No deadline"}</td>
                      <td>{a.problems?.length || 0}</td>
                      {!isStaff && <td><AssignmentStatusBadge status={a.my_status || "Pending"} /></td>}
                      <td style={{ display: "flex", gap: 6 }}>
                        {!isStaff && onNavigate && (
                          <button className="btn btn-primary btn-sm" onClick={() => onNavigate("assignments")}>Open</button>
                        )}
                        {isStaff && canEdit && (
                          <button className="btn btn-outline btn-sm" onClick={() => handleDetachActivity("assignment", a.id)}>Detach</button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </SectionCard>
      )}

      {/* TAB 4: PRACTICALS */}
      {tab === "practicals" && (
        <SectionCard
          title={`Course Academic Practicals (${activities?.practicals?.length || 0})`}
          action={
            isStaff && canEdit && (
              <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
                <select className="form-select" value={attachId} onChange={(e) => setAttachId(e.target.value)}>
                  <option value="">Attach existing practical…</option>
                  {allPracticals.map((p) => (
                    <option key={p.id} value={p.id}>#{p.practical_number}: {p.title}</option>
                  ))}
                </select>
                <button className="btn btn-primary btn-sm" disabled={!attachId} onClick={() => handleAttachActivity("practical")}>
                  <PlusCircle size={13} /> Attach
                </button>
              </div>
            )
          }
        >
          {!activities || activities.practicals.length === 0 ? (
            <EmptyState>No practicals mapped to this course yet.</EmptyState>
          ) : (
            <div className="table-container">
              <table className="clan-table">
                <thead>
                  <tr><th>Practical</th><th>Subject</th><th>Deadline</th>{!isStaff && <th>My Status</th>}<th>Action</th></tr>
                </thead>
                <tbody>
                  {activities.practicals.map((p) => (
                    <tr key={p.id}>
                      <td style={{ fontWeight: 600 }}>#{p.practical_number}: {p.title}</td>
                      <td>{p.subject_name}</td>
                      <td style={{ fontSize: 12 }}>{p.deadline ? formatDate(p.deadline) : "No deadline"}</td>
                      {!isStaff && <td><span className="badge badge-medium">{p.my_status || "Not Started"}</span></td>}
                      <td>
                        {!isStaff && onNavigate && (
                          <button className="btn btn-primary btn-sm" onClick={() => onNavigate("assignments")}>Open</button>
                        )}
                        {isStaff && canEdit && (
                          <button className="btn btn-outline btn-sm" onClick={() => handleDetachActivity("practical", p.id)}>Detach</button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </SectionCard>
      )}

      {/* TAB 5: CODING TESTS */}
      {tab === "coding_tests" && (
        <SectionCard
          title={`Course Coding Tests (${activities?.coding_tests?.length || 0})`}
          action={
            isStaff && canEdit && (
              <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
                <select className="form-select" value={attachId} onChange={(e) => setAttachId(e.target.value)}>
                  <option value="">Attach existing coding test…</option>
                  {allTests.map((t) => (
                    <option key={t.id} value={t.id}>#{t.id} {t.title}</option>
                  ))}
                </select>
                <button className="btn btn-primary btn-sm" disabled={!attachId} onClick={() => handleAttachActivity("coding_test")}>
                  <PlusCircle size={13} /> Attach
                </button>
              </div>
            )
          }
        >
          {!activities || activities.coding_tests.length === 0 ? (
            <EmptyState>No coding tests mapped to this course yet.</EmptyState>
          ) : (
            <div className="table-container">
              <table className="clan-table">
                <thead>
                  <tr><th>Title</th><th>Duration</th><th>End Time</th>{!isStaff && <th>My Status</th>}<th>Action</th></tr>
                </thead>
                <tbody>
                  {activities.coding_tests.map((t) => (
                    <tr key={t.id}>
                      <td style={{ fontWeight: 600 }}>{t.title}</td>
                      <td>{t.duration} mins</td>
                      <td style={{ fontSize: 12 }}>{t.end_time ? formatDate(t.end_time) : "Open"}</td>
                      {!isStaff && <td><span className="badge badge-medium">{t.my_status || "not_started"}</span></td>}
                      <td>
                        {!isStaff && onNavigate && (
                          <button className="btn btn-primary btn-sm" onClick={() => onNavigate("coding_tests")}>Open</button>
                        )}
                        {isStaff && canEdit && (
                          <button className="btn btn-outline btn-sm" onClick={() => handleDetachActivity("coding_test", t.id)}>Detach</button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </SectionCard>
      )}

      {/* TAB 6: ANALYTICS */}
      {tab === "analytics" && !isStaff && (
        <StudentAnalytics courseId={courseId} isTeacherView={false} />
      )}
      {tab === "analytics" && isStaff && analytics && (
        <>
          <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
            <select className="form-select" value={analyticsPeriod} onChange={(e) => setAnalyticsPeriod(e.target.value)}>
              <option value="weekly">Weekly (8 weeks)</option>
              <option value="monthly">Monthly (6 months)</option>
            </select>
          </div>
          <div className="stat-grid">
            <StatCard icon={Users} label="Students (Active)" value={`${analytics.summary.total_students} (${analytics.summary.active_students})`} color="#2563eb" />
            <StatCard icon={Award} label="Average Class Marks" value={`${analytics.summary.average_class_marks}%`} color="#0ea5e9" />
            <StatCard icon={Zap} label="Course XP Total" value={`${analytics.summary.total_course_xp} XP`} color="#8b5cf6" />
            <StatCard icon={BookOpen} label="Assignments / Practicals" value={`${analytics.summary.assignment_completion_rate}% / ${analytics.summary.practical_completion_rate}%`} color="#10b981" />
            <StatCard icon={Clock} label="Coding Tests" value={`${analytics.summary.coding_test_completion_rate}%`} hint={`Avg: ${analytics.summary.coding_test_avg_score}%`} color="#f59e0b" />
          </div>
          <div className="dash-grid-2">
            <SectionCard title="Weekly Course Progress">
              <BarChart chartTitle={`${course?.name || "Course"} Weekly Progress`} data={analytics.weekly_progress || []} labelKey="label" valueKey="submissions" secondaryKey="accepted" color="#4f46e5" secondaryColor="#10b981" />
            </SectionCard>
            <SectionCard title="Course XP Distribution">
              <BarChart chartTitle={`${course?.name || "Course"} XP Distribution`} data={analytics.xp_distribution || []} labelKey="label" valueKey="count" color="#8b5cf6" />
            </SectionCard>
          </div>
          <SectionCard title="Student Performance in This Course">
            <div className="table-container">
              <table className="clan-table">
                <thead>
                  <tr><th>Student</th><th>Course XP</th><th>Avg Marks</th><th>Accuracy</th><th>Assignments</th><th>Practicals</th><th>Late/Missed</th><th>Drilldown</th></tr>
                </thead>
                <tbody>
                  {(analytics.student_comparison || []).map((st) => (
                    <tr key={st.student_id}>
                      <td style={{ fontWeight: 600 }}>{st.name}</td>
                      <td style={{ fontWeight: 700, color: "var(--primary)" }}>{st.xp} XP</td>
                      <td>{st.average_marks}%</td>
                      <td>{st.accuracy}%</td>
                      <td>{st.assignment_completion_pct}%</td>
                      <td>{st.practical_completion_pct}%</td>
                      <td>{st.late_submissions} / {st.missed_deadlines}</td>
                      <td>
                        <button className="btn btn-outline btn-sm" onClick={() => setDrillStudentId(st.student_id)}>Inspect</button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </SectionCard>
        </>
      )}

      {/* TAB 7: COURSE LEADERBOARD */}
      {tab === "leaderboard" && (
        <SectionCard
          title="Course Leaderboard (Course-Scoped XP)"
          action={
            <div style={{ display: "flex", gap: 6 }}>
              {["overall", "weekly", "monthly"].map((p) => (
                <button
                  key={p}
                  className={`btn btn-sm ${lbPeriod === p ? "btn-primary" : "btn-outline"}`}
                  onClick={() => setLbPeriod(p)}
                  style={{ textTransform: "capitalize" }}
                >
                  {p}
                </button>
              ))}
            </div>
          }
        >
          {leaderboard.length === 0 ? (
            <EmptyState>No leaderboard entries for this course yet.</EmptyState>
          ) : (
            <div className="table-container">
              <table className="clan-table">
                <thead>
                  <tr><th>Rank</th><th>Student</th>{isStaff && <th>Email</th>}<th>Course XP</th><th>Solved</th><th>Tests</th></tr>
                </thead>
                <tbody>
                  {leaderboard.map((r) => (
                    <tr key={r.user_id}>
                      <td style={{ fontWeight: 800 }}>#{r.rank}</td>
                      <td style={{ fontWeight: 600 }}>{r.name}</td>
                      {isStaff && <td style={{ fontSize: 12, color: "var(--text-muted)" }}>{r.email}</td>}
                      <td style={{ fontWeight: 700, color: "var(--primary)" }}>{r.xp} XP</td>
                      <td>{r.problems_solved}</td>
                      <td>{r.tests_completed}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </SectionCard>
      )}

      {/* TAB 8: REPORTS (Teacher/Admin) */}
      {isStaff && tab === "reports" && (
        <SectionCard title="Download Course-Specific Reports">
          <p style={{ fontSize: 13.5, color: "var(--text-muted)", marginTop: 0 }}>
            Exports are strictly filtered on the backend to students and activities belonging to <strong>{course?.name}</strong>.
            Choose Excel (.xlsx), CSV (.csv), PDF (.pdf), or Word (.docx) for either the entire course or an individual enrolled student.
          </p>
          <button className="btn btn-primary" onClick={() => setShowExportModal(true)}>
            <Download size={15} /> Open Course Report Exporter
          </button>
        </SectionCard>
      )}

      {/* TAB 9: SETTINGS & CO-TEACHERS (Teacher/Admin) */}
      {isStaff && tab === "settings" && editForm && (
        <div className="dash-grid-2">
          <SectionCard title="Course Details & Status">
            <form onSubmit={handleSaveSettings} style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <input className="form-input" disabled={!canEdit} value={editForm.name} onChange={(e) => setEditForm({ ...editForm, name: e.target.value })} placeholder="Course Name" />
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
                <input className="form-input" disabled={!canEdit} value={editForm.academic_year} onChange={(e) => setEditForm({ ...editForm, academic_year: e.target.value })} placeholder="Academic Year" />
                <input className="form-input" disabled={!canEdit} value={editForm.department} onChange={(e) => setEditForm({ ...editForm, department: e.target.value })} placeholder="Department" />
              </div>
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 8 }}>
                <input className="form-input" disabled={!canEdit} value={editForm.division} onChange={(e) => setEditForm({ ...editForm, division: e.target.value })} placeholder="Division" />
                <input className="form-input" disabled={!canEdit} value={editForm.semester} onChange={(e) => setEditForm({ ...editForm, semester: e.target.value })} placeholder="Semester" />
                <input className="form-input" disabled={!canEdit} value={editForm.academic_session} onChange={(e) => setEditForm({ ...editForm, academic_session: e.target.value })} placeholder="Session" />
              </div>
              <textarea className="form-input" rows={3} disabled={!canEdit} value={editForm.description} onChange={(e) => setEditForm({ ...editForm, description: e.target.value })} placeholder="Description" />
              {canEdit && (
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                  <button type="submit" className="btn btn-primary btn-sm">Save Changes</button>
                  <button
                    type="button"
                    className="btn btn-outline btn-sm"
                    onClick={async () => {
                      await regenerateCourseJoinCode(courseId);
                      setNotice("Join code regenerated.");
                      reload();
                    }}
                  >
                    <KeyRound size={13} /> Regenerate Join Code
                  </button>
                  {canManageTeachers && course.status === "active" && (
                    <button
                      type="button"
                      className="btn btn-outline btn-sm"
                      onClick={async () => {
                        if (!window.confirm("Archive this course?")) return;
                        await archiveCourse(courseId);
                        onBack();
                      }}
                    >
                      Archive Course
                    </button>
                  )}
                  {canManageTeachers && course.status === "archived" && (
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      onClick={async () => {
                        await updateCourse(courseId, { status: "active" });
                        setNotice("Course reactivated.");
                        reload();
                      }}
                    >
                      Reactivate Course
                    </button>
                  )}
                </div>
              )}
            </form>
          </SectionCard>

          <SectionCard title={`Authorized Teachers (${teachers.length})`}>
            {canManageTeachers && (
              <form onSubmit={handleAddTeacher} style={{ display: "flex", gap: 6, marginBottom: 12, flexWrap: "wrap" }}>
                <input
                  className="form-input"
                  style={{ flex: 1, minWidth: 160 }}
                  placeholder="Teacher email…"
                  value={newTeacherEmail}
                  onChange={(e) => setNewTeacherEmail(e.target.value)}
                />
                <select className="form-select" value={newTeacherRole} onChange={(e) => setNewTeacherRole(e.target.value)}>
                  <option value="editor">Editor</option>
                  <option value="viewer">Viewer</option>
                </select>
                <button type="submit" className="btn btn-primary btn-sm">Add</button>
              </form>
            )}
            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              {teachers.map((t) => (
                <div key={t.user_id} className="list-row">
                  <div>
                    <div className="title">{t.name} <span className="badge badge-easy">{t.teacher_role}</span></div>
                    <div className="meta">{t.email}</div>
                  </div>
                  {canManageTeachers && t.teacher_role !== "owner" && (
                    <div style={{ display: "flex", gap: 6 }}>
                      <button
                        className="btn btn-outline btn-sm"
                        onClick={async () => {
                          await updateCourseTeacherRole(courseId, t.user_id, t.teacher_role === "editor" ? "viewer" : "editor");
                          reload();
                        }}
                      >
                        Make {t.teacher_role === "editor" ? "Viewer" : "Editor"}
                      </button>
                      <button
                        className="btn btn-outline btn-sm"
                        onClick={async () => {
                          if (!window.confirm(`Transfer course ownership to ${t.name}?`)) return;
                          await transferCourseOwnership(courseId, t.user_id);
                          reload();
                        }}
                      >
                        Make Owner
                      </button>
                      <button
                        className="btn btn-outline btn-sm"
                        onClick={async () => {
                          await removeCourseTeacher(courseId, t.user_id);
                          reload();
                        }}
                      >
                        <Trash2 size={12} />
                      </button>
                    </div>
                  )}
                </div>
              ))}
            </div>
          </SectionCard>
        </div>
      )}

      {showExportModal && course && (
        <ExportReportsModal
          students={students}
          courseId={course.id}
          courseName={course.name}
          defaultScope="class"
          onClose={() => setShowExportModal(false)}
        />
      )}
    </div>
  );
}
