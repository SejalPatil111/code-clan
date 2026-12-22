import { useCallback, useEffect, useMemo, useState } from "react";
import { AlertCircle, CheckCircle2, Eye, Layers, ListChecks, Search, UserCheck, Users } from "lucide-react";
import { fetchCourseStudents, previewRollNumberSelection } from "../api";
import "./dashboard.css";

const MODES = [
  { id: "individual", label: "Individual", icon: UserCheck, desc: "Select by name or roll no." },
  { id: "range", label: "Roll No. Range", icon: Layers, desc: "e.g. 1 to 59" },
  { id: "multiple", label: "Multiple Roll Nos.", icon: ListChecks, desc: "e.g. 1, 5, 8, 12" },
  { id: "entire_class", label: "Entire Class", icon: Users, desc: "All active students" },
];

/**
 * Reusable Roll-Number-Based Task Assignment Selector with live Assignment Preview.
 * Emits normalized `roll_number_selection` object (or `null` if disabled/no course selected)
 * via `onChange(selection, preview)`.
 */
export default function RollNumberAssignmentSelector({
  courses = [],
  activityType = "assignment",
  activityId = null,
  value = null,
  onChange,
  label = "Roll-Number-Based Assignment (Class / Division)",
}) {
  const [courseId, setCourseId] = useState(value?.course_id ? String(value.course_id) : "");
  const [mode, setMode] = useState(value?.mode || "entire_class");
  const [rangeStart, setRangeStart] = useState(value?.range_start ?? "");
  const [rangeEnd, setRangeEnd] = useState(value?.range_end ?? "");
  const [rollText, setRollText] = useState(value?.roll_numbers_text || "");
  const [selectedIds, setSelectedIds] = useState(value?.student_ids || []);

  const [classStudents, setClassStudents] = useState([]);
  const [stuSearch, setStuSearch] = useState("");
  const [loadingCourseId, setLoadingCourseId] = useState("");

  const [preview, setPreview] = useState(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState(null);

  const buildSelection = useCallback(
    (cid, m, rs, re, rt, sids) => {
      if (!cid) return null;
      const base = {
        course_id: Number(cid),
        mode: m,
      };
      if (m === "individual") {
        return { ...base, student_ids: sids };
      }
      if (m === "range") {
        return {
          ...base,
          range_start: rs !== "" ? Number(rs) : null,
          range_end: re !== "" ? Number(re) : null,
        };
      }
      if (m === "multiple") {
        return { ...base, roll_numbers_text: rt };
      }
      return base;
    },
    []
  );

  // Load enrolled students when class changes (used in Individual picker & count hint)
  useEffect(() => {
    if (!courseId) return;
    let cancelled = false;
    fetchCourseStudents(courseId, { sortBy: "roll_number" })
      .then((rows) => {
        if (!cancelled) {
          setClassStudents(rows || []);
          setLoadingCourseId("");
        }
      })
      .catch(() => {
        if (!cancelled) {
          setClassStudents([]);
          setLoadingCourseId("");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [courseId]);

  const loadingStudents = Boolean(courseId && loadingCourseId === courseId);

  const emitChange = (nextCid, nextMode, nextRs, nextRe, nextRt, nextSids, nextPreview = null) => {
    const sel = buildSelection(nextCid, nextMode, nextRs, nextRe, nextRt, nextSids);
    if (onChange) onChange(sel, nextPreview);
  };

  const handleCourseChange = (newCid) => {
    setCourseId(newCid);
    setLoadingCourseId(newCid);
    if (!newCid) {
      setClassStudents([]);
      setMode("entire_class");
      setRangeStart("");
      setRangeEnd("");
      setRollText("");
    }
    setSelectedIds([]);
    setPreview(null);
    setPreviewError(null);
    emitChange(newCid, mode, rangeStart, rangeEnd, rollText, []);
  };

  const handleModeChange = (newMode) => {
    setMode(newMode);
    setPreview(null);
    setPreviewError(null);
    emitChange(courseId, newMode, rangeStart, rangeEnd, rollText, selectedIds);
  };

  const toggleStudent = (sid) => {
    const next = selectedIds.includes(sid)
      ? selectedIds.filter((id) => id !== sid)
      : [...selectedIds, sid];
    setSelectedIds(next);
    setPreview(null);
    emitChange(courseId, mode, rangeStart, rangeEnd, rollText, next);
  };

  const handlePreview = async () => {
    if (!courseId) {
      setPreviewError("Select a class / course first.");
      return;
    }
    const sel = buildSelection(courseId, mode, rangeStart, rangeEnd, rollText, selectedIds);
    setPreviewLoading(true);
    setPreviewError(null);
    try {
      const res = await previewRollNumberSelection(courseId, {
        ...sel,
        activity_type: activityType,
        activity_id: activityId || undefined,
      });
      setPreview(res);
      if (onChange) onChange(sel, res);
    } catch (err) {
      setPreview(null);
      setPreviewError(err.message);
    } finally {
      setPreviewLoading(false);
    }
  };

  const filteredClassStudents = useMemo(() => {
    const q = stuSearch.trim().toLowerCase();
    if (!q) return classStudents;
    return classStudents.filter(
      (s) =>
        (s.name || "").toLowerCase().includes(q) ||
        (s.email || "").toLowerCase().includes(q) ||
        (s.roll_number || "").toLowerCase().includes(q)
    );
  }, [classStudents, stuSearch]);

  const selectedCourse = courses.find((c) => String(c.id) === String(courseId));

  return (
    <div
      style={{
        border: "1px solid var(--border-color, #e2e8f0)",
        borderRadius: 12,
        padding: 14,
        background: "#f8fafc",
        marginTop: 8,
      }}
    >
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap", marginBottom: 10 }}>
        <label className="form-label" style={{ margin: 0, fontWeight: 700, display: "flex", alignItems: "center", gap: 6 }}>
          <Users size={15} color="#4f46e5" /> {label}
        </label>
        {selectedCourse && (
          <span className="badge badge-easy" style={{ fontSize: 11 }}>
            {selectedCourse.academic_year} · Div {selectedCourse.division || "All"} ({classStudents.length} students)
          </span>
        )}
      </div>

      {/* Step 1: Select Class / Course */}
      <div className="form-group" style={{ marginBottom: 10 }}>
        <select
          className="form-select"
          value={courseId}
          onChange={(e) => handleCourseChange(e.target.value)}
        >
          <option value="">— Optional: Choose Class / Division for roll-number assignment —</option>
          {courses.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name} ({c.academic_year} · Div {c.division || "All"} · {c.student_count || 0} students)
            </option>
          ))}
        </select>
      </div>

      {courseId && (
        <>
          {/* Step 2: Assignment Mode */}
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(135px, 1fr))", gap: 8, marginBottom: 12 }}>
            {MODES.map((m) => {
              const Icon = m.icon;
              const active = mode === m.id;
              return (
                <button
                  key={m.id}
                  type="button"
                  onClick={() => handleModeChange(m.id)}
                  style={{
                    textAlign: "left",
                    padding: "8px 10px",
                    borderRadius: 10,
                    border: active ? "2px solid #4f46e5" : "1px solid #cbd5e1",
                    background: active ? "#eef2ff" : "#fff",
                    cursor: "pointer",
                  }}
                >
                  <div style={{ display: "flex", alignItems: "center", gap: 6, fontWeight: 700, fontSize: 12.5, color: active ? "#3730a3" : "#1e293b" }}>
                    <Icon size={14} /> {m.label}
                  </div>
                  <div style={{ fontSize: 11, color: "#64748b", marginTop: 2 }}>{m.desc}</div>
                </button>
              );
            })}
          </div>

          {/* Step 3: Mode-specific controls */}
          {mode === "range" && (
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10, marginBottom: 10 }}>
              <div>
                <label className="form-label" style={{ fontSize: 12 }}>Starting Roll Number</label>
                <input
                  type="number"
                  min={1}
                  className="form-input"
                  placeholder="e.g. 1"
                  value={rangeStart}
                  onChange={(e) => {
                    setRangeStart(e.target.value);
                    setPreview(null);
                    emitChange(courseId, mode, e.target.value, rangeEnd, rollText, selectedIds);
                  }}
                />
              </div>
              <div>
                <label className="form-label" style={{ fontSize: 12 }}>Ending Roll Number</label>
                <input
                  type="number"
                  min={1}
                  className="form-input"
                  placeholder="e.g. 59"
                  value={rangeEnd}
                  onChange={(e) => {
                    setRangeEnd(e.target.value);
                    setPreview(null);
                    emitChange(courseId, mode, rangeStart, e.target.value, rollText, selectedIds);
                  }}
                />
              </div>
            </div>
          )}

          {mode === "multiple" && (
            <div style={{ marginBottom: 10 }}>
              <label className="form-label" style={{ fontSize: 12 }}>
                Enter Roll Numbers (comma or space separated)
              </label>
              <input
                type="text"
                className="form-input"
                placeholder="e.g. 1, 5, 8, 12, 19, 25"
                value={rollText}
                onChange={(e) => {
                  setRollText(e.target.value);
                  setPreview(null);
                  emitChange(courseId, mode, rangeStart, rangeEnd, e.target.value, selectedIds);
                }}
              />
            </div>
          )}

          {mode === "individual" && (
            <div style={{ marginBottom: 10 }}>
              <div style={{ position: "relative", marginBottom: 8 }}>
                <Search size={13} style={{ position: "absolute", left: 10, top: 10, color: "#64748b" }} />
                <input
                  type="text"
                  className="form-input"
                  style={{ paddingLeft: 28, fontSize: 12.5 }}
                  placeholder="Search class students by name, email, or roll number…"
                  value={stuSearch}
                  onChange={(e) => setStuSearch(e.target.value)}
                />
              </div>
              <div
                style={{
                  maxHeight: 190,
                  overflowY: "auto",
                  border: "1px solid #e2e8f0",
                  borderRadius: 8,
                  background: "#fff",
                  padding: 6,
                }}
              >
                {loadingStudents ? (
                  <div style={{ fontSize: 12, color: "#64748b", padding: 8 }}>Loading class students…</div>
                ) : filteredClassStudents.length === 0 ? (
                  <div style={{ fontSize: 12, color: "#64748b", padding: 8 }}>No students found in this class.</div>
                ) : (
                  filteredClassStudents.map((s) => {
                    const checked = selectedIds.includes(s.user_id);
                    return (
                      <label
                        key={s.user_id}
                        style={{
                          display: "flex",
                          alignItems: "center",
                          gap: 8,
                          padding: "5px 8px",
                          borderRadius: 6,
                          cursor: "pointer",
                          fontSize: 12.5,
                          background: checked ? "#eef2ff" : "transparent",
                        }}
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => toggleStudent(s.user_id)}
                        />
                        <span
                          style={{
                            fontWeight: 700,
                            minWidth: 44,
                            color: s.roll_number ? "#3730a3" : "#94a3b8",
                            fontFamily: "monospace",
                          }}
                        >
                          {s.roll_number || "—"}
                        </span>
                        <span style={{ fontWeight: 600, flex: 1 }}>{s.name}</span>
                        <span style={{ fontSize: 11, color: "#64748b" }}>{s.email}</span>
                      </label>
                    );
                  })
                )}
              </div>
              <div style={{ fontSize: 11.5, color: "#64748b", marginTop: 4 }}>
                {selectedIds.length} student(s) checked in {selectedCourse?.name || "class"}
              </div>
            </div>
          )}

          {mode === "entire_class" && (
            <div style={{ fontSize: 12.5, color: "#334155", background: "#fff", border: "1px solid #e2e8f0", borderRadius: 8, padding: "8px 10px", marginBottom: 10 }}>
              Assigns to <strong>all {classStudents.length} active student(s)</strong> enrolled in{" "}
              <strong>{selectedCourse?.name}</strong> ({selectedCourse?.academic_year}, Div {selectedCourse?.division || "All"}).
            </div>
          )}

          {/* Step 4: Preview Button & Results */}
          <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
            <button
              type="button"
              className="btn btn-outline btn-sm"
              onClick={handlePreview}
              disabled={previewLoading}
            >
              <Eye size={14} /> {previewLoading ? "Checking…" : "Preview Selected Students"}
            </button>
            <button
              type="button"
              className="btn btn-outline btn-sm"
              onClick={() => handleCourseChange("")}
              style={{ color: "#64748b" }}
            >
              Clear Class Filter
            </button>
          </div>

          {previewError && (
            <div style={{ marginTop: 8, padding: "8px 10px", borderRadius: 8, background: "#fef2f2", color: "#b91c1c", fontSize: 12, display: "flex", alignItems: "center", gap: 6 }}>
              <AlertCircle size={14} /> {previewError}
            </div>
          )}

          {preview && (
            <div style={{ marginTop: 10, padding: 10, borderRadius: 10, background: "#fff", border: "1px solid #c7d2fe" }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 6, marginBottom: 8 }}>
                <div style={{ fontWeight: 700, fontSize: 13, color: "#1e293b", display: "flex", alignItems: "center", gap: 6 }}>
                  <CheckCircle2 size={15} color="#10b981" /> Assignment Preview: {preview.course.name}
                </div>
                <span style={{ fontSize: 11.5, color: "#475569" }}>
                  {preview.course.academic_year} · Div {preview.course.division} · {preview.selection_summary}
                </span>
              </div>

              <div style={{ display: "flex", gap: 10, flexWrap: "wrap", fontSize: 12, marginBottom: 8 }}>
                <span className="badge badge-easy">Selected: {preview.total_selected}</span>
                <span className="badge badge-medium">Will Receive: {preview.total_eligible}</span>
                {preview.duplicate_count > 0 && (
                  <span className="badge" style={{ background: "#f1f5f9", color: "#475569" }}>
                    Already Assigned (skipped): {preview.duplicate_count}
                  </span>
                )}
                {preview.unassigned_roll_count_in_class > 0 && (
                  <span className="badge badge-medium">
                    Unassigned rolls in class: {preview.unassigned_roll_count_in_class}
                  </span>
                )}
              </div>

              {preview.invalid_or_unassigned?.length > 0 && (
                <div style={{ fontSize: 11.5, color: "#b45309", background: "#fffbeb", padding: "6px 8px", borderRadius: 6, marginBottom: 8 }}>
                  Roll number(s) not found or unassigned in this class:{" "}
                  <strong>{preview.invalid_or_unassigned.slice(0, 30).join(", ")}</strong>
                  {preview.invalid_or_unassigned.length > 30 ? "…" : ""}
                </div>
              )}

              {preview.selected_students.length > 0 ? (
                <div style={{ maxHeight: 150, overflowY: "auto", border: "1px solid #f1f5f9", borderRadius: 6 }}>
                  <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 12 }}>
                    <thead>
                      <tr style={{ background: "#f8fafc", textAlign: "left" }}>
                        <th style={{ padding: "4px 8px" }}>Roll No.</th>
                        <th style={{ padding: "4px 8px" }}>Student Name</th>
                        <th style={{ padding: "4px 8px" }}>Status</th>
                      </tr>
                    </thead>
                    <tbody>
                      {preview.selected_students.map((st) => (
                        <tr key={st.student_id} style={{ borderTop: "1px solid #f1f5f9" }}>
                          <td style={{ padding: "4px 8px", fontFamily: "monospace", fontWeight: 700 }}>
                            {st.roll_number || "Unassigned"}
                          </td>
                          <td style={{ padding: "4px 8px" }}>{st.name}</td>
                          <td style={{ padding: "4px 8px" }}>
                            {st.already_assigned ? (
                              <span style={{ color: "#64748b" }}>Already assigned (skipped)</span>
                            ) : (
                              <span style={{ color: "#059669", fontWeight: 600 }}>Will receive</span>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <div style={{ fontSize: 12, color: "#b91c1c" }}>
                  No matching students found in {preview.course.name} for this selection.
                </div>
              )}
            </div>
          )}
        </>
      )}
    </div>
  );
}
