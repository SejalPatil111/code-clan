import { useCallback, useEffect, useMemo, useState } from "react";
import { Search, RefreshCw, Zap, BarChart3, Download, Edit3, Save, X, Users, ChevronLeft, ChevronRight } from "lucide-react";
import { bulkUpdateRollNumbers, fetchCourses, fetchStudentRoster, updateStudentRollNumber } from "../api";
import ExportReportsModal from "./ExportReportsModal";
import StudentAnalytics from "./StudentAnalytics";
import { EmptyState } from "./ui";
import { formatDate } from "./format";
import "./dashboard.css";

function rollSortVal(rn) {
  if (!rn) return [2, 0, ""];
  const s = String(rn).trim();
  if (/^\d+$/.test(s)) return [0, parseInt(s, 10), s];
  return [1, 0, s.toLowerCase()];
}

function compareRoll(a, b) {
  const ka = rollSortVal(a.roll_number);
  const kb = rollSortVal(b.roll_number);
  if (ka[0] !== kb[0]) return ka[0] - kb[0];
  if (ka[1] !== kb[1]) return ka[1] - kb[1];
  if (ka[2] !== kb[2]) return ka[2].localeCompare(kb[2]);
  return (a.name || "").localeCompare(b.name || "");
}

const SORTS = {
  roll_number: { label: "Roll Number", fn: compareRoll },
  xp: { label: "XP", fn: (a, b) => b.xp - a.xp },
  submissions: { label: "Submissions", fn: (a, b) => b.total_submissions - a.total_submissions },
  name: { label: "Name", fn: (a, b) => a.name.localeCompare(b.name) },
  inactive: {
    label: "Least active",
    fn: (a, b) => new Date(a.last_active || 0) - new Date(b.last_active || 0),
  },
};

const PAGE_SIZE = 25;

export default function StudentRoster() {
  const [students, setStudents] = useState([]);
  const [courses, setCourses] = useState([]);
  const [courseFilter, setCourseFilter] = useState("");
  const [yearFilter, setYearFilter] = useState("");
  const [divisionFilter, setDivisionFilter] = useState("");
  const [rollFilter, setRollFilter] = useState("");
  const [query, setQuery] = useState("");
  const [sortKey, setSortKey] = useState("roll_number");
  const [page, setPage] = useState(1);

  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [isLoading, setIsLoading] = useState(true);
  const [selectedStudentId, setSelectedStudentId] = useState(null);
  const [showExport, setShowExport] = useState(false);

  // Individual roll edit state
  const [editingRollFor, setEditingRollFor] = useState(null);
  const [editCourseId, setEditCourseId] = useState("");
  const [editRollVal, setEditRollVal] = useState("");
  const [savingRoll, setSavingRoll] = useState(false);

  // Bulk roll assignment modal state
  const [showBulkModal, setShowBulkModal] = useState(false);
  const [bulkCourseId, setBulkCourseId] = useState("");
  const [bulkDrafts, setBulkDrafts] = useState({});
  const [bulkSaving, setBulkSaving] = useState(false);
  const [bulkErrors, setBulkErrors] = useState([]);

  useEffect(() => {
    fetchCourses({ status: "active" })
      .then((rows) => setCourses(rows || []))
      .catch(() => {});
  }, []);

  const fetchData = useCallback(
    () =>
      fetchStudentRoster({ courseId: courseFilter })
        .then((data) => {
          setStudents(data || []);
          setError(null);
        })
        .catch((err) => setError(err.message))
        .finally(() => setIsLoading(false)),
    [courseFilter]
  );

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  const load = () => {
    setIsLoading(true);
    fetchData();
  };

  const uniqueYears = useMemo(
    () => [...new Set(students.map((s) => s.academic_year).filter((v) => v && v !== "N/A"))].sort(),
    [students]
  );
  const uniqueDivisions = useMemo(
    () => [...new Set(students.map((s) => s.division).filter((v) => v && v !== "N/A"))].sort(),
    [students]
  );

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    const rf = rollFilter.trim().toLowerCase();
    return students
      .filter((s) => {
        if (yearFilter && (s.academic_year || "") !== yearFilter) return false;
        if (divisionFilter && (s.division || "") !== divisionFilter) return false;
        if (rf && !(s.roll_number || "").toLowerCase().includes(rf)) return false;
        if (!q) return true;
        const stuCode = `stu-${String(s.user_id).padStart(4, "0")}`;
        return (
          s.name.toLowerCase().includes(q) ||
          s.email.toLowerCase().includes(q) ||
          (s.roll_number && s.roll_number.toLowerCase().includes(q)) ||
          String(s.user_id) === q ||
          stuCode.includes(q)
        );
      })
      .sort(SORTS[sortKey].fn);
  }, [students, query, rollFilter, yearFilter, divisionFilter, sortKey]);

  const totalPages = Math.max(1, Math.ceil(visible.length / PAGE_SIZE));
  const currentPage = Math.min(page, totalPages);
  const pagedStudents = visible.slice((currentPage - 1) * PAGE_SIZE, currentPage * PAGE_SIZE);

  const openInlineEdit = (stu) => {
    const targetCid = courseFilter || stu.course_id || (stu.enrollments?.[0]?.course_id ?? "");
    const matchingEnrollment = (stu.enrollments || []).find((e) => String(e.course_id) === String(targetCid));
    setEditingRollFor(stu.user_id);
    setEditCourseId(targetCid ? String(targetCid) : "");
    setEditRollVal(matchingEnrollment?.roll_number || stu.roll_number || "");
    setError(null);
    setNotice(null);
  };

  const handleSaveRoll = async (stu) => {
    if (!editCourseId) {
      setError("Enroll this student in a class/course before assigning a batch roll number.");
      return;
    }
    setSavingRoll(true);
    setError(null);
    try {
      const res = await updateStudentRollNumber(editCourseId, stu.user_id, editRollVal.trim());
      setNotice(`Updated roll number for ${stu.name} to ${res.roll_number || "Unassigned"}.`);
      setEditingRollFor(null);
      await fetchData();
    } catch (err) {
      setError(err.message);
    } finally {
      setSavingRoll(false);
    }
  };

  const populateBulkDrafts = useCallback(
    (cid) => {
      const list = students.filter((s) =>
        (s.enrollments || []).some((e) => String(e.course_id) === String(cid))
      );
      const init = {};
      for (const s of list) {
        const enr = (s.enrollments || []).find((e) => String(e.course_id) === String(cid));
        init[s.user_id] = enr?.roll_number || "";
      }
      setBulkDrafts(init);
    },
    [students]
  );

  const openBulkModal = () => {
    const defaultCid = courseFilter || (courses.find((c) => !c.is_legacy)?.id ?? courses[0]?.id ?? "");
    const cidStr = defaultCid ? String(defaultCid) : "";
    setBulkCourseId(cidStr);
    if (cidStr) populateBulkDrafts(cidStr);
    setBulkErrors([]);
    setShowBulkModal(true);
  };

  const bulkCourseStudents = useMemo(() => {
    if (!bulkCourseId) return [];
    return students.filter((s) =>
      (s.enrollments || []).some((e) => String(e.course_id) === String(bulkCourseId))
    );
  }, [students, bulkCourseId]);

  const handleSaveBulkRolls = async () => {
    if (!bulkCourseId) return;
    const entries = bulkCourseStudents.map((s) => ({
      student_id: s.user_id,
      roll_number: (bulkDrafts[s.user_id] || "").trim() || null,
    }));
    setBulkSaving(true);
    setBulkErrors([]);
    setError(null);
    try {
      const res = await bulkUpdateRollNumbers(bulkCourseId, entries);
      if (res.errors && res.errors.length > 0) {
        setBulkErrors(res.errors);
      }
      setNotice(`Bulk roll number update complete: ${res.updated_count} updated, ${res.error_count} error(s).`);
      await fetchData();
      if (!res.errors || res.errors.length === 0) {
        setShowBulkModal(false);
      }
    } catch (err) {
      setError(err.message);
    } finally {
      setBulkSaving(false);
    }
  };

  if (selectedStudentId) {
    return (
      <StudentAnalytics
        studentId={selectedStudentId}
        courseId={courseFilter || null}
        isTeacherView={true}
        onClose={() => setSelectedStudentId(null)}
      />
    );
  }

  const inactiveCount = students.filter((s) => !s.last_active).length;

  return (
    <div className="card">
      <div className="section-head" style={{ flexWrap: "wrap", gap: 10 }}>
        <div>
          <h3 style={{ fontSize: 18 }}>Manage Students &amp; Roll Numbers ({visible.length})</h3>
          <p style={{ color: "var(--text-muted)", fontSize: 13 }}>
            Manage official batch-specific roll numbers, filter by class/division/year, and inspect individual academic profiles.
            {inactiveCount > 0 && ` ${inactiveCount} student${inactiveCount > 1 ? "s have" : " has"} not submitted yet.`}
          </p>
        </div>
        <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
          {courses.length > 0 && (
            <button className="btn btn-outline" onClick={openBulkModal}>
              <Users size={14} /> Bulk Assign Roll Nos.
            </button>
          )}
          <button className="btn btn-outline" onClick={load} disabled={isLoading}>
            <RefreshCw size={14} /> Refresh
          </button>
          <button className="btn btn-primary" onClick={() => setShowExport(true)}>
            <Download size={14} /> Export Reports
          </button>
        </div>
      </div>

      {/* Filters Row */}
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))", gap: 8, marginBottom: 14 }}>
        <div style={{ position: "relative" }}>
          <Search size={14} style={{ position: "absolute", left: 10, top: 11, color: "var(--text-muted)" }} />
          <input
            className="form-input"
            style={{ paddingLeft: 30 }}
            placeholder="Name, email, ID, roll no."
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>
        <input
          className="form-input"
          placeholder="Filter by Roll No."
          value={rollFilter}
          onChange={(e) => setRollFilter(e.target.value)}
        />
        <select className="form-select" value={courseFilter} onChange={(e) => setCourseFilter(e.target.value)}>
          <option value="">All Classes / Courses</option>
          {courses.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </select>
        <select className="form-select" value={yearFilter} onChange={(e) => setYearFilter(e.target.value)}>
          <option value="">All Academic Years</option>
          {uniqueYears.map((y) => (
            <option key={y} value={y}>{y}</option>
          ))}
        </select>
        <select className="form-select" value={divisionFilter} onChange={(e) => setDivisionFilter(e.target.value)}>
          <option value="">All Divisions</option>
          {uniqueDivisions.map((d) => (
            <option key={d} value={d}>Div {d}</option>
          ))}
        </select>
        <select className="form-select" value={sortKey} onChange={(e) => setSortKey(e.target.value)}>
          {Object.entries(SORTS).map(([key, s]) => (
            <option key={key} value={key}>Sort: {s.label}</option>
          ))}
        </select>
      </div>

      {error && <div className="auth-error">{error}</div>}
      {notice && (
        <div style={{ padding: "8px 12px", borderRadius: 8, background: "#ecfdf5", color: "#065f46", fontSize: 13, marginBottom: 12 }}>
          {notice}
        </div>
      )}

      {pagedStudents.length === 0 ? (
        <EmptyState>{isLoading ? "Loading students…" : "No students match your filters."}</EmptyState>
      ) : (
        <>
          <div className="table-container">
            <table className="clan-table">
              <thead>
                <tr>
                  <th>Roll No.</th>
                  <th>Student Name</th>
                  <th>Email</th>
                  <th>Course / Class</th>
                  <th>Academic Year</th>
                  <th>Division</th>
                  <th>Total XP</th>
                  <th>Account Status</th>
                  <th>Last Active</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {pagedStudents.map((s) => {
                  const isEditing = editingRollFor === s.user_id;
                  return (
                    <tr key={s.user_id}>
                      <td style={{ minWidth: 120 }}>
                        {isEditing ? (
                          <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                            {(s.enrollments || []).length > 1 && !courseFilter && (
                              <select
                                className="form-select"
                                style={{ fontSize: 11, padding: "2px 6px" }}
                                value={editCourseId}
                                onChange={(e) => {
                                  setEditCourseId(e.target.value);
                                  const enr = (s.enrollments || []).find((x) => String(x.course_id) === e.target.value);
                                  setEditRollVal(enr?.roll_number || "");
                                }}
                              >
                                {(s.enrollments || []).map((enr) => (
                                  <option key={enr.course_id} value={enr.course_id}>
                                    {enr.course_name}
                                  </option>
                                ))}
                              </select>
                            )}
                            <div style={{ display: "flex", gap: 4, alignItems: "center" }}>
                              <input
                                className="form-input"
                                style={{ width: 72, padding: "3px 6px", fontSize: 12, fontFamily: "monospace" }}
                                placeholder="Roll #"
                                value={editRollVal}
                                onChange={(e) => setEditRollVal(e.target.value)}
                              />
                              <button
                                className="btn btn-primary btn-sm"
                                style={{ padding: "3px 6px" }}
                                onClick={() => handleSaveRoll(s)}
                                disabled={savingRoll}
                                title="Save Roll Number"
                              >
                                <Save size={12} />
                              </button>
                              <button
                                className="btn btn-outline btn-sm"
                                style={{ padding: "3px 6px" }}
                                onClick={() => setEditingRollFor(null)}
                                title="Cancel"
                              >
                                <X size={12} />
                              </button>
                            </div>
                          </div>
                        ) : (
                          <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                            <button
                              type="button"
                              onClick={() => setSelectedStudentId(s.user_id)}
                              style={{
                                background: "none",
                                border: "none",
                                padding: 0,
                                cursor: "pointer",
                                fontFamily: "monospace",
                                fontWeight: 700,
                                color: s.roll_number ? "var(--primary)" : "var(--text-muted)",
                              }}
                              title="Open student academic profile"
                            >
                              {s.roll_number || "Unassigned"}
                            </button>
                            <button
                              type="button"
                              className="btn btn-outline btn-sm"
                              style={{ padding: "2px 5px" }}
                              onClick={() => openInlineEdit(s)}
                              title="Assign / Edit Roll Number"
                            >
                              <Edit3 size={11} />
                            </button>
                          </div>
                        )}
                      </td>
                      <td>
                        <button
                          type="button"
                          onClick={() => setSelectedStudentId(s.user_id)}
                          style={{
                            background: "none",
                            border: "none",
                            padding: 0,
                            cursor: "pointer",
                            textAlign: "left",
                            fontWeight: 600,
                            color: "var(--primary)",
                          }}
                        >
                          {s.name}
                        </button>
                        <div style={{ fontSize: 11, color: "var(--text-muted)" }}>ID: STU-{String(s.user_id).padStart(4, "0")}</div>
                      </td>
                      <td style={{ fontSize: 12.5 }}>{s.email}</td>
                      <td style={{ fontSize: 12.5 }}>{s.course_name || "Unenrolled"}</td>
                      <td style={{ fontSize: 12.5 }}>{s.academic_year || "N/A"}</td>
                      <td style={{ fontSize: 12.5 }}>{s.division || "N/A"}</td>
                      <td>
                        <span style={{ fontWeight: 800, color: "var(--primary)", display: "inline-flex", gap: 4, alignItems: "center" }}>
                          <Zap size={13} /> {s.xp}
                        </span>
                      </td>
                      <td>
                        <span className={`badge ${s.account_status === "active" ? "badge-easy" : s.account_status === "deactivated" ? "badge-hard" : "badge-medium"}`}>
                          {s.account_status}
                        </span>
                      </td>
                      <td>
                        {s.last_active ? (
                          <span style={{ fontSize: 12 }}>{formatDate(s.last_active, true)}</span>
                        ) : (
                          <span className="badge badge-hard">No activity</span>
                        )}
                      </td>
                      <td>
                        <button
                          className="btn btn-outline btn-sm"
                          onClick={() => setSelectedStudentId(s.user_id)}
                        >
                          <BarChart3 size={13} /> Profile
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          {totalPages > 1 && (
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: 12, fontSize: 12.5 }}>
              <span style={{ color: "var(--text-muted)" }}>
                Showing {(currentPage - 1) * PAGE_SIZE + 1}–{Math.min(currentPage * PAGE_SIZE, visible.length)} of {visible.length} students
              </span>
              <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
                <button className="btn btn-outline btn-sm" disabled={currentPage <= 1} onClick={() => setPage((p) => p - 1)}>
                  <ChevronLeft size={14} /> Prev
                </button>
                <span>Page {currentPage} / {totalPages}</span>
                <button className="btn btn-outline btn-sm" disabled={currentPage >= totalPages} onClick={() => setPage((p) => p + 1)}>
                  Next <ChevronRight size={14} />
                </button>
              </div>
            </div>
          )}
        </>
      )}

      {/* Bulk Roll Number Assignment Modal */}
      {showBulkModal && (
        <div className="modal-backdrop" onClick={() => setShowBulkModal(false)}>
          <div className="modal-card" style={{ maxWidth: 680, width: "95%" }} onClick={(e) => e.stopPropagation()}>
            <div className="section-head">
              <div>
                <h3 style={{ margin: 0 }}>Bulk Roll Number Assignment</h3>
                <p style={{ margin: "4px 0 0", fontSize: 12.5, color: "var(--text-muted)" }}>
                  Assign or update roll numbers for students enrolled in a specific class/division. Uniqueness is enforced per class.
                </p>
              </div>
              <button className="btn btn-outline btn-sm" onClick={() => setShowBulkModal(false)}>
                <X size={14} />
              </button>
            </div>

            <div className="form-group" style={{ marginTop: 12 }}>
              <label className="form-label">Select Class / Course *</label>
              <select
                className="form-select"
                value={bulkCourseId}
                onChange={(e) => {
                  setBulkCourseId(e.target.value);
                  populateBulkDrafts(e.target.value);
                }}
              >
                {courses.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name} ({c.academic_year} · Div {c.division || "All"})
                  </option>
                ))}
              </select>
            </div>

            {bulkErrors.length > 0 && (
              <div className="auth-error" style={{ maxHeight: 110, overflowY: "auto" }}>
                {bulkErrors.map((be, i) => (
                  <div key={i}>{be.error}</div>
                ))}
              </div>
            )}

            <div style={{ maxHeight: 320, overflowY: "auto", border: "1px solid var(--border-light)", borderRadius: 8, marginTop: 10 }}>
              {bulkCourseStudents.length === 0 ? (
                <div style={{ padding: 16, fontSize: 13, color: "var(--text-muted)" }}>
                  No students enrolled in this class yet.
                </div>
              ) : (
                <table className="clan-table">
                  <thead>
                    <tr>
                      <th>Student Name</th>
                      <th>Email</th>
                      <th style={{ width: 140 }}>Roll Number</th>
                    </tr>
                  </thead>
                  <tbody>
                    {bulkCourseStudents.map((s) => (
                      <tr key={s.user_id}>
                        <td style={{ fontWeight: 600 }}>{s.name}</td>
                        <td style={{ fontSize: 12 }}>{s.email}</td>
                        <td>
                          <input
                            className="form-input"
                            style={{ padding: "4px 8px", fontFamily: "monospace" }}
                            placeholder="e.g. 1"
                            value={bulkDrafts[s.user_id] ?? ""}
                            onChange={(e) =>
                              setBulkDrafts((prev) => ({ ...prev, [s.user_id]: e.target.value }))
                            }
                          />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>

            <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 14 }}>
              <button className="btn btn-outline" onClick={() => setShowBulkModal(false)}>
                Cancel
              </button>
              <button
                className="btn btn-primary"
                onClick={handleSaveBulkRolls}
                disabled={bulkSaving || bulkCourseStudents.length === 0}
              >
                <Save size={14} /> {bulkSaving ? "Saving…" : "Save All Roll Numbers"}
              </button>
            </div>
          </div>
        </div>
      )}

      {showExport && (
        <ExportReportsModal
          students={students}
          courseId={courseFilter || null}
          defaultScope="class"
          onClose={() => setShowExport(false)}
        />
      )}
    </div>
  );
}
