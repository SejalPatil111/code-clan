import { useMemo, useState } from "react";
import { Check, Search, X } from "lucide-react";

/**
 * Reusable Question Bank Problem Statement Search & Selector.
 * Supports searching by title, topic, difficulty, keywords, or description.
 * - `multiple = true`: for Coding Tests & Assignments (array of problem IDs)
 * - `multiple = false`: for Academic Practicals (single problem ID or "")
 */
export default function ProblemSearchSelector({
  problems = [],
  multiple = true,
  selectedIds = [],
  selectedId = "",
  onChange,
  label = "Search & Select Existing Problem Statements",
}) {
  const [query, setQuery] = useState("");

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return problems;
    return problems.filter((p) => {
      const hay = `${p.id} ${p.title || ""} ${p.topic || ""} ${p.difficulty || ""} ${p.description || ""} ${p.problem_type || ""}`.toLowerCase();
      return q.split(/\s+/).every((tok) => hay.includes(tok));
    });
  }, [problems, query]);

  const selectedList = useMemo(() => {
    if (multiple) {
      const set = new Set(selectedIds.map(Number));
      return problems.filter((p) => set.has(p.id));
    }
    const found = problems.find((p) => String(p.id) === String(selectedId));
    return found ? [found] : [];
  }, [problems, multiple, selectedIds, selectedId]);

  const toggleMulti = (pid) => {
    if (!onChange) return;
    const exists = selectedIds.includes(pid);
    onChange(exists ? selectedIds.filter((id) => id !== pid) : [...selectedIds, pid]);
  };

  const selectSingle = (pid) => {
    if (!onChange) return;
    onChange(String(selectedId) === String(pid) ? "" : String(pid));
  };

  return (
    <div style={{ marginTop: 10, marginBottom: 14 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 6, gap: 8, flexWrap: "wrap" }}>
        <label className="form-label" style={{ margin: 0 }}>
          {label} ({selectedList.length} selected)
        </label>
        <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
          {filtered.length} of {problems.length} existing problem(s)
        </span>
      </div>

      {/* Selected Problem(s) Review Chips */}
      {selectedList.length > 0 && (
        <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginBottom: 8 }}>
          {selectedList.map((p) => (
            <span
              key={p.id}
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: 6,
                padding: "4px 10px",
                borderRadius: 999,
                background: "#eef2ff",
                color: "#3730a3",
                fontSize: 12,
                fontWeight: 600,
              }}
            >
              #{p.id} {p.title} ({p.difficulty})
              <button
                type="button"
                onClick={() => (multiple ? toggleMulti(p.id) : onChange(""))}
                style={{ background: "none", border: "none", padding: 0, cursor: "pointer", color: "#4338ca", display: "inline-flex" }}
                title="Remove selection"
              >
                <X size={12} />
              </button>
            </span>
          ))}
        </div>
      )}

      {/* Search Input */}
      <div style={{ position: "relative", marginBottom: 8 }}>
        <Search size={14} style={{ position: "absolute", left: 10, top: 10, color: "var(--text-muted)" }} />
        <input
          type="text"
          className="form-input"
          style={{ paddingLeft: 32 }}
          placeholder="Search existing problems by title, topic, keywords, or description…"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
      </div>

      {/* Results List */}
      <div
        style={{
          maxHeight: 220,
          overflowY: "auto",
          border: "1px solid var(--border-light, #e2e8f0)",
          borderRadius: 8,
          background: "#f8fafc",
          padding: 8,
          display: "grid",
          gridTemplateColumns: "repeat(auto-fill, minmax(260px, 1fr))",
          gap: 8,
        }}
      >
        {filtered.length === 0 ? (
          <div style={{ gridColumn: "1 / -1", fontSize: 12.5, color: "var(--text-muted)", padding: 10 }}>
            No existing problem statements match &ldquo;{query}&rdquo;.
          </div>
        ) : (
          filtered.map((p) => {
            const isSel = multiple
              ? selectedIds.includes(p.id)
              : String(selectedId) === String(p.id);
            const descSnippet = (p.description || "").replace(/\s+/g, " ").trim().slice(0, 95);
            return (
              <div
                key={p.id}
                onClick={() => (multiple ? toggleMulti(p.id) : selectSingle(p.id))}
                style={{
                  cursor: "pointer",
                  padding: "8px 10px",
                  borderRadius: 8,
                  background: isSel ? "#eef2ff" : "#fff",
                  border: isSel ? "2px solid #4f46e5" : "1px solid #e2e8f0",
                  display: "flex",
                  flexDirection: "column",
                  gap: 4,
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 6 }}>
                  <div style={{ fontWeight: 700, fontSize: 13, color: "#0f172a" }}>
                    #{p.id} · {p.title}
                  </div>
                  {isSel && <Check size={14} color="#4f46e5" />}
                </div>
                <div style={{ fontSize: 11, color: "#475569", display: "flex", gap: 6, flexWrap: "wrap" }}>
                  <span className="badge badge-easy" style={{ fontSize: 10 }}>{p.difficulty}</span>
                  <span>{p.topic}</span>
                  {p.problem_type && <span>· {p.problem_type}</span>}
                </div>
                {descSnippet && (
                  <div style={{ fontSize: 11.5, color: "#64748b", lineHeight: 1.35 }}>
                    {descSnippet}{(p.description || "").length > 95 ? "…" : ""}
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
