import { ShieldAlert } from "lucide-react";
import { defaultPenaltyForm } from "./penaltyHelpers";

/**
 * Reusable Deadline & Penalty Configuration panel for Create & Edit forms.
 */
export default function PenaltySettingsPanel({ activityType = "assignment", value, onChange }) {
  const cfg = value || defaultPenaltyForm(activityType);
  const update = (patch) => onChange({ ...cfg, ...patch });

  return (
    <div
      style={{
        border: "1px solid var(--border)",
        borderRadius: 10,
        padding: 14,
        background: "var(--bg-subtle, #f8fafc)",
        marginTop: 12,
      }}
    >
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
        <div style={{ display: "flex", alignItems: "center", gap: 8, fontWeight: 700, fontSize: 13 }}>
          <ShieldAlert size={15} color="#d97706" />
          Deadline Penalty &amp; Late Policy
        </div>
        <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 13, cursor: "pointer", fontWeight: 600 }}>
          <input
            type="checkbox"
            checked={Boolean(cfg.enabled)}
            onChange={(e) => update({ enabled: e.target.checked })}
          />
          Enable automated deadline penalties
        </label>
      </div>

      {cfg.enabled && (
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(170px, 1fr))", gap: 10, marginTop: 12 }}>
          <div className="form-group" style={{ marginBottom: 0 }}>
            <label className="form-label" style={{ fontSize: 12 }}>Grace Period (mins)</label>
            <input
              type="number"
              min="0"
              max="10080"
              className="form-input"
              value={cfg.grace_minutes}
              onChange={(e) => update({ grace_minutes: e.target.value })}
            />
          </div>
          <div className="form-group" style={{ marginBottom: 0 }}>
            <label className="form-label" style={{ fontSize: 12 }}>Penalty % per Period</label>
            <input
              type="number"
              min="0"
              max="100"
              step="0.5"
              className="form-input"
              value={cfg.penalty_percent}
              onChange={(e) => update({ penalty_percent: e.target.value })}
            />
          </div>
          <div className="form-group" style={{ marginBottom: 0 }}>
            <label className="form-label" style={{ fontSize: 12 }}>Period Length (hours)</label>
            <input
              type="number"
              min="1"
              max="720"
              step="1"
              className="form-input"
              value={cfg.period_hours}
              onChange={(e) => update({ period_hours: e.target.value })}
            />
          </div>
          <div className="form-group" style={{ marginBottom: 0 }}>
            <label className="form-label" style={{ fontSize: 12 }}>Max Marks Deduction (%)</label>
            <input
              type="number"
              min="0"
              max="100"
              step="1"
              className="form-input"
              value={cfg.max_penalty_percent}
              onChange={(e) => update({ max_penalty_percent: e.target.value })}
            />
          </div>
          <div className="form-group" style={{ marginBottom: 0 }}>
            <label className="form-label" style={{ fontSize: 12 }}>XP Penalty / Period</label>
            <input
              type="number"
              min="0"
              max="500"
              className="form-input"
              value={cfg.xp_penalty_per_period}
              onChange={(e) => update({ xp_penalty_per_period: e.target.value })}
            />
          </div>
          <div className="form-group" style={{ marginBottom: 0 }}>
            <label className="form-label" style={{ fontSize: 12 }}>Max XP Penalty (0 = no cap)</label>
            <input
              type="number"
              min="0"
              max="1000"
              className="form-input"
              value={cfg.max_xp_penalty}
              onChange={(e) => update({ max_xp_penalty: e.target.value })}
            />
          </div>
          <div className="form-group" style={{ marginBottom: 0 }}>
            <label className="form-label" style={{ fontSize: 12 }}>Missed Deadline XP Penalty</label>
            <input
              type="number"
              min="0"
              max="1000"
              className="form-input"
              value={cfg.missed_xp_penalty}
              onChange={(e) => update({ missed_xp_penalty: e.target.value })}
            />
          </div>
          <div className="form-group" style={{ marginBottom: 0 }}>
            <label className="form-label" style={{ fontSize: 12 }}>Final Late Cut-off (optional)</label>
            <input
              type="datetime-local"
              className="form-input"
              value={cfg.final_deadline || ""}
              onChange={(e) => update({ final_deadline: e.target.value })}
            />
          </div>
          <label
            style={{
              gridColumn: "1 / -1",
              display: "flex",
              alignItems: "center",
              gap: 8,
              fontSize: 12,
              marginTop: 4,
              cursor: "pointer",
            }}
          >
            <input
              type="checkbox"
              checked={Boolean(cfg.allow_late_submission)}
              onChange={(e) => update({ allow_late_submission: e.target.checked })}
            />
            Allow late submissions after the deadline (uncheck for strict deadline / zero for missed attempts)
          </label>
        </div>
      )}
    </div>
  );
}
