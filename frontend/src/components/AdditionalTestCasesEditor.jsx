import { PlusCircle, Trash2 } from "lucide-react";
import { MAX_ADDITIONAL_TEST_CASES } from "./testCaseHelpers";

/**
 * Reusable optional Additional Test Cases editor.
 * Renders immediately below the existing Public Sample and Hidden Grading fields.
 */
export default function AdditionalTestCasesEditor({
  additionalTestCases = [],
  onChange,
  maxCases = MAX_ADDITIONAL_TEST_CASES,
  compact = false,
}) {
  const list = Array.isArray(additionalTestCases) ? additionalTestCases : [];

  const handleAddFirst = () => {
    if (list.length >= maxCases) return;
    onChange([...list, { input: "", expected_output: "", is_hidden: false }]);
  };

  const handleAddAnother = () => {
    if (list.length >= maxCases) return;
    onChange([...list, { input: "", expected_output: "", is_hidden: false }]);
  };

  const handleUpdate = (index, patch) => {
    const next = list.map((item, idx) => (idx === index ? { ...item, ...patch } : item));
    onChange(next);
  };

  const handleRemove = (index) => {
    const next = list.filter((_, idx) => idx !== index);
    onChange(next);
  };

  const labelFontSize = compact ? 12.5 : 13;

  return (
    <div style={{ marginBottom: 14 }}>
      {list.length === 0 ? (
        <button
          type="button"
          className="btn btn-outline btn-sm"
          style={{ fontSize: 12, padding: "5px 12px", backgroundColor: "white" }}
          onClick={handleAddFirst}
        >
          + Add Optional Inputs & Outputs (Not Required)
        </button>
      ) : (
        <div
          style={{
            display: "flex",
            flexDirection: "column",
            gap: 12,
            padding: compact ? 12 : 14,
            backgroundColor: "#f8fafc",
            borderRadius: 8,
            border: "1px solid var(--border-light)",
          }}
        >
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
            <div style={{ fontWeight: 700, fontSize: 13, color: "var(--text-main)" }}>
              Additional Test Cases ({list.length})
            </div>
            <span style={{ fontSize: 11.5, color: "var(--text-muted)" }}>
              Each pair is executed independently by the grader. Hidden pairs are never shown to students.
            </span>
          </div>

          {list.map((tc, idx) => (
            <div
              key={tc.id ? `tc-${tc.id}` : `extra-${idx}`}
              style={{
                backgroundColor: "white",
                border: "1px solid var(--border-light)",
                borderRadius: 8,
                padding: compact ? 10 : 12,
              }}
            >
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  flexWrap: "wrap",
                  gap: 10,
                  marginBottom: 10,
                }}
              >
                <div style={{ fontWeight: 700, fontSize: 13, color: "var(--text-main)" }}>
                  Additional Test Case {idx + 1}
                </div>

                <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
                  <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                    <label
                      className="form-label"
                      style={{ margin: 0, fontSize: 12, color: "var(--text-muted)", fontWeight: 600 }}
                    >
                      Test Case Visibility:
                    </label>
                    <select
                      className="form-select"
                      style={{ padding: "3px 8px", fontSize: 12, minWidth: 110 }}
                      value={tc.is_hidden ? "hidden" : "public"}
                      onChange={(e) => handleUpdate(idx, { is_hidden: e.target.value === "hidden" })}
                    >
                      <option value="public">Public</option>
                      <option value="hidden">Hidden</option>
                    </select>
                  </div>

                  <button
                    type="button"
                    className="btn btn-outline btn-sm"
                    style={{
                      padding: "3px 8px",
                      fontSize: 11.5,
                      color: "#b91c1c",
                      borderColor: "#fecaca",
                      backgroundColor: "#fef2f2",
                    }}
                    onClick={() => handleRemove(idx)}
                  >
                    <Trash2 size={12} /> Remove Test Case
                  </button>
                </div>
              </div>

              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 240px), 1fr))", gap: 12 }}>
                <div className="form-group" style={{ marginBottom: 0 }}>
                  <label className="form-label" style={{ fontSize: labelFontSize }}>
                    Additional Test Input *
                  </label>
                  <textarea
                    className="form-input"
                    rows={3}
                    style={{ fontFamily: "monospace", resize: "vertical" }}
                    placeholder={"e.g.\n4\n10 20 30 40"}
                    value={tc.input || ""}
                    onChange={(e) => handleUpdate(idx, { input: e.target.value })}
                  />
                </div>

                <div className="form-group" style={{ marginBottom: 0 }}>
                  <label className="form-label" style={{ fontSize: labelFontSize }}>
                    Additional Test Expected Output *
                  </label>
                  <textarea
                    className="form-input"
                    rows={3}
                    style={{ fontFamily: "monospace", resize: "vertical" }}
                    placeholder={"e.g.\nMaximum: 40"}
                    value={tc.expected_output || ""}
                    onChange={(e) => handleUpdate(idx, { expected_output: e.target.value })}
                  />
                </div>
              </div>
            </div>
          ))}

          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
            <button
              type="button"
              className="btn btn-outline btn-sm"
              style={{ fontSize: 12, padding: "5px 12px", backgroundColor: "white" }}
              onClick={handleAddAnother}
              disabled={list.length >= maxCases}
            >
              <PlusCircle size={13} /> + Add Another Input/Output Pair
            </button>
            {list.length >= maxCases && (
              <span style={{ fontSize: 11.5, color: "#b45309" }}>
                Maximum of {maxCases} additional test cases reached.
              </span>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
