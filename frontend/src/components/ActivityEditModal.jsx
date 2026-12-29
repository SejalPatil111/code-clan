import { useEffect, useState } from "react";
import { AlertTriangle, X, Save } from "lucide-react";
import {
  fetchContentImpact,
  fetchProblemTestCases,
  updateAssignment,
  updateCodingTest,
  updatePractical,
  updateProblem,
} from "../api";
import AdditionalTestCasesEditor from "./AdditionalTestCasesEditor";
import { validateOptionalTestCases } from "./testCaseHelpers";
import PenaltySettingsPanel from "./PenaltySettingsPanel";
import { defaultPenaltyForm, normalizePenaltyForApi } from "./penaltyHelpers";

function toLocalDatetimeInput(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const pad = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/**
 * Phase 2: Reusable edit modal for Teacher CRUD (problem | assignment | coding_test | practical).
 */
export default function ActivityEditModal({ kind, item, allProblems = [], allStudents = [], onClose, onSaved }) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  const [impact, setImpact] = useState(null);
  const [loadingTestCases, setLoadingTestCases] = useState(kind === "problem");
  const [testCasesLoaded, setTestCasesLoaded] = useState(false);

  useEffect(() => {
    let active = true;
    fetchContentImpact(kind, item.id)
      .then((res) => {
        if (active) setImpact(res);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [kind, item.id]);
  const [penaltyPolicy, setPenaltyPolicy] = useState(() => {
    if (kind === "problem") return null;
    const base = defaultPenaltyForm(kind);
    const existing = item.penalty_policy;
    if (!existing) return base;
    return {
      ...base,
      ...existing,
      final_deadline: toLocalDatetimeInput(existing.final_deadline),
    };
  });

  const [form, setForm] = useState(() => {
    if (kind === "problem") {
      return {
        title: item.title || "",
        description: item.description || "",
        input_format: item.input_format || "",
        output_format: item.output_format || "",
        difficulty: item.difficulty || "Easy",
        topic: item.topic || "",
        constraints: item.constraints || "",
        examples: item.examples || "",
        max_score: item.max_score ?? 10,
        sample_id: null,
        sample_input: "",
        sample_output: "",
        hidden_id: null,
        hidden_input: "",
        hidden_output: "",
        additional_test_cases: [],
      };
    }
    if (kind === "assignment") {
      return {
        title: item.title || "",
        description: item.description || "",
        start_date: toLocalDatetimeInput(item.start_date),
        deadline: toLocalDatetimeInput(item.deadline),
        allow_copy_paste: item.allow_copy_paste ?? true,
        problem_ids: (item.problems || []).map((p) => p.problem_id),
        student_ids: (item.students || []).map((s) => s.student_id),
      };
    }
    if (kind === "coding_test") {
      return {
        title: item.title || "",
        description: item.description || "",
        duration: item.duration ?? 60,
        start_time: toLocalDatetimeInput(item.start_time),
        end_time: toLocalDatetimeInput(item.end_time),
        allow_copy_paste: item.allow_copy_paste ?? false,
        problem_ids: (item.problems || []).map((p) => p.problem_id),
      };
    }
    return {
      practical_number: item.practical_number ?? 1,
      title: item.title || "",
      subject_name: item.subject_name || "",
      subject_code: item.subject_code || "",
      semester: item.semester || "",
      description: item.description || "",
      objectives: item.objectives || "",
      deadline: toLocalDatetimeInput(item.deadline),
      max_marks: item.max_marks ?? 10,
      problem_id: item.problem_id || "",
    };
  });

  useEffect(() => {
    if (kind !== "problem") return;
    let active = true;
    fetchProblemTestCases(item.id)
      .then((rows) => {
        if (!active) return;
        const list = Array.isArray(rows) ? rows : [];
        let primaryPublic = null;
        let primaryHidden = null;
        const additional = [];

        for (const tc of list) {
          if (!tc.is_hidden && !primaryPublic) {
            primaryPublic = tc;
          } else if (tc.is_hidden && !primaryHidden) {
            primaryHidden = tc;
          } else {
            additional.push({
              id: tc.id,
              input: tc.input ?? "",
              expected_output: tc.expected_output ?? "",
              is_hidden: Boolean(tc.is_hidden),
            });
          }
        }

        setForm((prev) => ({
          ...prev,
          sample_id: primaryPublic?.id ?? null,
          sample_input: primaryPublic?.input ?? "",
          sample_output: primaryPublic?.expected_output ?? "",
          hidden_id: primaryHidden?.id ?? null,
          hidden_input: primaryHidden?.input ?? "",
          hidden_output: primaryHidden?.expected_output ?? "",
          additional_test_cases: additional,
        }));
        setTestCasesLoaded(true);
      })
      .catch(() => {
        if (active) setTestCasesLoaded(false);
      })
      .finally(() => {
        if (active) setLoadingTestCases(false);
      });
    return () => {
      active = false;
    };
  }, [kind, item.id]);

  const toggleId = (field, id) => {
    setForm((prev) => {
      const list = prev[field] || [];
      return {
        ...prev,
        [field]: list.includes(id) ? list.filter((x) => x !== id) : [...list, id],
      };
    });
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      if (kind === "problem") {
        const updatePayload = {
          title: form.title,
          description: form.description,
          input_format: form.input_format || null,
          output_format: form.output_format || null,
          difficulty: form.difficulty,
          topic: form.topic,
          constraints: form.constraints || null,
          examples: form.examples || null,
          max_score: Number(form.max_score) || 10,
        };

        if (testCasesLoaded) {
          const optionalErr = validateOptionalTestCases({
            hiddenInput: form.hidden_input,
            hiddenOutput: form.hidden_output,
            additionalTestCases: form.additional_test_cases,
          });
          if (optionalErr) {
            setError(optionalErr);
            setSaving(false);
            return;
          }

          const tcList = [
            {
              id: form.sample_id ?? undefined,
              input: form.sample_input ?? "",
              expected_output: form.sample_output ?? "",
              is_hidden: false,
            },
          ];
          if (form.hidden_input?.trim() || form.hidden_output?.trim()) {
            tcList.push({
              id: form.hidden_id ?? undefined,
              input: form.hidden_input ?? "",
              expected_output: form.hidden_output ?? "",
              is_hidden: true,
            });
          }
          for (const extra of form.additional_test_cases || []) {
            tcList.push({
              id: extra.id ?? undefined,
              input: extra.input ?? "",
              expected_output: extra.expected_output ?? "",
              is_hidden: Boolean(extra.is_hidden),
            });
          }
          updatePayload.test_cases = tcList;
        }

        await updateProblem(item.id, updatePayload);
      } else if (kind === "assignment") {
        await updateAssignment(item.id, {
          title: form.title,
          description: form.description || null,
          start_date: form.start_date ? new Date(form.start_date).toISOString() : null,
          deadline: form.deadline ? new Date(form.deadline).toISOString() : null,
          allow_copy_paste: Boolean(form.allow_copy_paste),
          problem_ids: form.problem_ids,
          student_ids: form.student_ids,
          penalty_policy: normalizePenaltyForApi(penaltyPolicy),
        });
      } else if (kind === "coding_test") {
        await updateCodingTest(item.id, {
          title: form.title,
          description: form.description || null,
          duration: Number(form.duration) || 60,
          start_time: form.start_time ? new Date(form.start_time).toISOString() : null,
          end_time: form.end_time ? new Date(form.end_time).toISOString() : null,
          allow_copy_paste: Boolean(form.allow_copy_paste),
          problem_ids: form.problem_ids,
          penalty_policy: normalizePenaltyForApi(penaltyPolicy),
        });
      } else if (kind === "practical") {
        await updatePractical(item.id, {
          practical_number: Number(form.practical_number) || 1,
          title: form.title,
          subject_name: form.subject_name,
          subject_code: form.subject_code || null,
          semester: form.semester || null,
          description: form.description || null,
          objectives: form.objectives || null,
          deadline: form.deadline ? new Date(form.deadline).toISOString() : null,
          max_marks: Number(form.max_marks) || 10,
          problem_id: form.problem_id ? Number(form.problem_id) : null,
          penalty_policy: normalizePenaltyForApi(penaltyPolicy),
        });
      }
      onSaved?.();
      onClose();
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  };

  const titleLabel =
    kind === "problem"
      ? `Edit Problem #${item.id}`
      : kind === "assignment"
      ? `Edit Assignment #${item.id}`
      : kind === "coding_test"
      ? `Edit Coding Test #${item.id}`
      : `Edit Practical #${item.practical_number}`;

  return (
    <div
      style={{
        position: "fixed",
        inset: 0,
        background: "rgba(15,23,42,0.55)",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        zIndex: 1000,
        padding: 16,
      }}
      onClick={onClose}
    >
      <div
        className="card"
        style={{ width: "100%", maxWidth: 640, maxHeight: "90vh", overflowY: "auto", padding: 22 }}
        onClick={(e) => e.stopPropagation()}
      >
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 14 }}>
          <h3 style={{ fontSize: 18, fontWeight: 700, margin: 0 }}>{titleLabel}</h3>
          <button type="button" className="btn btn-outline btn-sm" onClick={onClose}>
            <X size={14} />
          </button>
        </div>

        {impact && (impact.submissions_count > 0 || impact.completed_attempts > 0 || impact.in_progress_attempts > 0) && (
          <div
            style={{
              padding: "10px 12px",
              borderRadius: 8,
              background: "#fffbeb",
              border: "1px solid #fde68a",
              color: "#92400e",
              fontSize: 12.5,
              marginBottom: 12,
              display: "flex",
              alignItems: "flex-start",
              gap: 8,
            }}
          >
            <AlertTriangle size={15} style={{ flexShrink: 0, marginTop: 2 }} />
            <span>
              <strong>Active academic records detected:</strong>{" "}
              {impact.submissions_count ? `${impact.submissions_count} student submission(s)` : ""}
              {impact.in_progress_attempts ? ` · ${impact.in_progress_attempts} in-progress test attempt(s)` : ""}
              {impact.completed_attempts ? ` · ${impact.completed_attempts} completed attempt(s)` : ""}.
              Existing submissions, marks, and uploaded files will remain preserved.
            </span>
          </div>
        )}

        {error && <div className="auth-error" style={{ marginBottom: 12 }}>{error}</div>}

        <form onSubmit={handleSubmit} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div>
            <label className="form-label">Title</label>
            <input className="form-input" required minLength={2} value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} />
          </div>

          {kind === "problem" && (
            <>
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 160px), 1fr))", gap: 10 }}>
                <div>
                  <label className="form-label">Difficulty</label>
                  <select className="form-select" value={form.difficulty} onChange={(e) => setForm({ ...form, difficulty: e.target.value })}>
                    <option value="Easy">Easy</option>
                    <option value="Medium">Medium</option>
                    <option value="Hard">Hard</option>
                  </select>
                </div>
                <div>
                  <label className="form-label">Topic</label>
                  <input className="form-input" required value={form.topic} onChange={(e) => setForm({ ...form, topic: e.target.value })} />
                </div>
                <div>
                  <label className="form-label">Max Score</label>
                  <input type="number" step="0.5" min="1" className="form-input" value={form.max_score} onChange={(e) => setForm({ ...form, max_score: e.target.value })} />
                </div>
              </div>
              <div>
                <label className="form-label">Description</label>
                <textarea className="form-input" rows={4} required value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
              </div>
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 220px), 1fr))", gap: 10 }}>
                <div>
                  <label className="form-label">Input Format</label>
                  <textarea className="form-input" rows={2} value={form.input_format} onChange={(e) => setForm({ ...form, input_format: e.target.value })} />
                </div>
                <div>
                  <label className="form-label">Output Format</label>
                  <textarea className="form-input" rows={2} value={form.output_format} onChange={(e) => setForm({ ...form, output_format: e.target.value })} />
                </div>
              </div>
              <div>
                <label className="form-label">Constraints</label>
                <textarea className="form-input" rows={2} value={form.constraints} onChange={(e) => setForm({ ...form, constraints: e.target.value })} />
              </div>
              <div>
                <label className="form-label">Examples</label>
                <textarea className="form-input" rows={2} value={form.examples} onChange={(e) => setForm({ ...form, examples: e.target.value })} />
              </div>

              {loadingTestCases ? (
                <div style={{ fontSize: 12.5, color: "var(--text-muted)", padding: "8px 0" }}>
                  Loading test cases...
                </div>
              ) : testCasesLoaded ? (
                <div style={{ borderTop: "1px solid var(--border-light)", paddingTop: 12, marginTop: 4 }}>
                  <div style={{ fontWeight: 700, fontSize: 13.5, marginBottom: 10 }}>Test Cases</div>
                  <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 220px), 1fr))", gap: 10, marginBottom: 10 }}>
                    <div>
                      <label className="form-label">Public Sample Test Input *</label>
                      <textarea
                        className="form-input"
                        rows={3}
                        style={{ fontFamily: "monospace", resize: "vertical" }}
                        required
                        value={form.sample_input}
                        onChange={(e) => setForm({ ...form, sample_input: e.target.value })}
                      />
                    </div>
                    <div>
                      <label className="form-label">Public Sample Test Expected Output *</label>
                      <textarea
                        className="form-input"
                        rows={3}
                        style={{ fontFamily: "monospace", resize: "vertical" }}
                        required
                        value={form.sample_output}
                        onChange={(e) => setForm({ ...form, sample_output: e.target.value })}
                      />
                    </div>
                  </div>
                  <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 220px), 1fr))", gap: 10, marginBottom: 12 }}>
                    <div>
                      <label className="form-label">Hidden Grading Test Input (Optional)</label>
                      <textarea
                        className="form-input"
                        rows={3}
                        style={{ fontFamily: "monospace", resize: "vertical" }}
                        value={form.hidden_input}
                        onChange={(e) => setForm({ ...form, hidden_input: e.target.value })}
                      />
                    </div>
                    <div>
                      <label className="form-label">Hidden Grading Expected Output (Optional)</label>
                      <textarea
                        className="form-input"
                        rows={3}
                        style={{ fontFamily: "monospace", resize: "vertical" }}
                        value={form.hidden_output}
                        onChange={(e) => setForm({ ...form, hidden_output: e.target.value })}
                      />
                    </div>
                  </div>
                  <AdditionalTestCasesEditor
                    compact
                    additionalTestCases={form.additional_test_cases}
                    onChange={(next) => setForm((prev) => ({ ...prev, additional_test_cases: next }))}
                  />
                </div>
              ) : null}
            </>
          )}

          {kind === "assignment" && (
            <>
              <div>
                <label className="form-label">Description / Instructions</label>
                <textarea className="form-input" rows={3} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
              </div>
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 220px), 1fr))", gap: 10 }}>
                <div>
                  <label className="form-label">Start Date</label>
                  <input type="datetime-local" className="form-input" value={form.start_date} onChange={(e) => setForm({ ...form, start_date: e.target.value })} />
                </div>
                <div>
                  <label className="form-label">Deadline</label>
                  <input type="datetime-local" className="form-input" value={form.deadline} onChange={(e) => setForm({ ...form, deadline: e.target.value })} />
                </div>
              </div>
              <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13 }}>
                <input type="checkbox" checked={form.allow_copy_paste} onChange={(e) => setForm({ ...form, allow_copy_paste: e.target.checked })} />
                Allow copy/paste in coding workspace
              </label>
              <div>
                <label className="form-label">Assigned Problems ({form.problem_ids.length})</label>
                <div style={{ maxHeight: 130, overflowY: "auto", border: "1px solid var(--border)", borderRadius: 8, padding: 8, display: "flex", flexDirection: "column", gap: 4 }}>
                  {allProblems.map((p) => (
                    <label key={p.id} style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13 }}>
                      <input type="checkbox" checked={form.problem_ids.includes(p.id)} onChange={() => toggleId("problem_ids", p.id)} />
                      #{p.id} {p.title} ({p.difficulty})
                    </label>
                  ))}
                </div>
              </div>
              {allStudents.length > 0 && (
                <div>
                  <label className="form-label">Assigned Students ({form.student_ids.length})</label>
                  <div style={{ maxHeight: 120, overflowY: "auto", border: "1px solid var(--border)", borderRadius: 8, padding: 8, display: "flex", flexDirection: "column", gap: 4 }}>
                    {allStudents.map((s) => (
                      <label key={s.id} style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13 }}>
                        <input type="checkbox" checked={form.student_ids.includes(s.id)} onChange={() => toggleId("student_ids", s.id)} />
                        {s.name} ({s.email})
                      </label>
                    ))}
                  </div>
                </div>
              )}
            </>
          )}

          {kind === "coding_test" && (
            <>
              <div>
                <label className="form-label">Description / Instructions</label>
                <textarea className="form-input" rows={3} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
              </div>
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 160px), 1fr))", gap: 10 }}>
                <div>
                  <label className="form-label">Duration (min)</label>
                  <input type="number" min="5" max="360" className="form-input" value={form.duration} onChange={(e) => setForm({ ...form, duration: e.target.value })} />
                </div>
                <div>
                  <label className="form-label">Start Time</label>
                  <input type="datetime-local" className="form-input" value={form.start_time} onChange={(e) => setForm({ ...form, start_time: e.target.value })} />
                </div>
                <div>
                  <label className="form-label">End Time</label>
                  <input type="datetime-local" className="form-input" value={form.end_time} onChange={(e) => setForm({ ...form, end_time: e.target.value })} />
                </div>
              </div>
              <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13 }}>
                <input type="checkbox" checked={form.allow_copy_paste} onChange={(e) => setForm({ ...form, allow_copy_paste: e.target.checked })} />
                Allow copy/paste during test
              </label>
              <div>
                <label className="form-label">Test Questions ({form.problem_ids.length})</label>
                <div style={{ maxHeight: 130, overflowY: "auto", border: "1px solid var(--border)", borderRadius: 8, padding: 8, display: "flex", flexDirection: "column", gap: 4 }}>
                  {allProblems.map((p) => (
                    <label key={p.id} style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13 }}>
                      <input type="checkbox" checked={form.problem_ids.includes(p.id)} onChange={() => toggleId("problem_ids", p.id)} />
                      #{p.id} {p.title} ({p.difficulty})
                    </label>
                  ))}
                </div>
                <div style={{ fontSize: 11.5, color: "var(--text-muted)", marginTop: 4 }}>
                  Safeguard: Questions with existing student submissions cannot be removed, and duration cannot be shortened after attempts start.
                </div>
              </div>
            </>
          )}

          {kind === "practical" && (
            <>
              <div style={{ display: "grid", gridTemplateColumns: "110px 1fr 120px", gap: 10 }}>
                <div>
                  <label className="form-label">Practical #</label>
                  <input type="number" min="1" className="form-input" value={form.practical_number} onChange={(e) => setForm({ ...form, practical_number: e.target.value })} />
                </div>
                <div>
                  <label className="form-label">Subject Name</label>
                  <input className="form-input" required value={form.subject_name} onChange={(e) => setForm({ ...form, subject_name: e.target.value })} />
                </div>
                <div>
                  <label className="form-label">Max Marks</label>
                  <input type="number" min="1" step="0.5" className="form-input" value={form.max_marks} onChange={(e) => setForm({ ...form, max_marks: e.target.value })} />
                </div>
              </div>
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 10 }}>
                <div>
                  <label className="form-label">Subject Code</label>
                  <input className="form-input" value={form.subject_code} onChange={(e) => setForm({ ...form, subject_code: e.target.value })} />
                </div>
                <div>
                  <label className="form-label">Semester</label>
                  <input className="form-input" value={form.semester} onChange={(e) => setForm({ ...form, semester: e.target.value })} />
                </div>
                <div>
                  <label className="form-label">Deadline</label>
                  <input type="datetime-local" className="form-input" value={form.deadline} onChange={(e) => setForm({ ...form, deadline: e.target.value })} />
                </div>
              </div>
              <div>
                <label className="form-label">Description</label>
                <textarea className="form-input" rows={3} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
              </div>
              <div>
                <label className="form-label">Objectives / Submission Instructions</label>
                <textarea className="form-input" rows={2} value={form.objectives} onChange={(e) => setForm({ ...form, objectives: e.target.value })} />
              </div>
            </>
          )}

          {kind !== "problem" && (
            <PenaltySettingsPanel
              activityType={kind}
              value={penaltyPolicy}
              onChange={setPenaltyPolicy}
            />
          )}

          <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 8 }}>
            <button type="button" className="btn btn-outline" onClick={onClose} disabled={saving}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={saving}>
              <Save size={14} /> {saving ? "Saving..." : "Save Changes"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
