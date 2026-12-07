import { useEffect, useState } from "react";
import { ShieldAlert, X } from "lucide-react";
import { fetchTestProctoringSummary } from "../api";
import { formatDate } from "./format";

const EVENT_LABELS = {
  tab_switch: "Tab Switch",
  window_blur: "Focus Lost",
  copy_attempt: "Copy Attempt",
  paste_attempt: "Paste Attempt",
  cut_attempt: "Cut Attempt",
};

export default function ProctoringSummaryModal({ testId, testTitle, onClose }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  useEffect(() => {
    let active = true;
    fetchTestProctoringSummary(testId)
      .then((res) => {
        if (active) setData(res);
      })
      .catch((err) => {
        if (active) setError(err.message);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [testId]);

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
        style={{ width: "100%", maxWidth: 760, maxHeight: "88vh", overflowY: "auto", padding: 22 }}
        onClick={(e) => e.stopPropagation()}
      >
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <ShieldAlert size={20} color="#d97706" />
            <h3 style={{ margin: 0, fontSize: 18 }}>Proctoring Audit Trail — {testTitle}</h3>
          </div>
          <button type="button" className="btn btn-outline btn-sm" onClick={onClose}>
            <X size={14} />
          </button>
        </div>

        {loading && <div style={{ color: "var(--text-muted)", fontSize: 13 }}>Loading proctoring logs...</div>}
        {error && <div className="auth-error">{error}</div>}

        {data && (
          <>
            <div
              style={{
                padding: "10px 12px",
                borderRadius: 8,
                background: "#fffbeb",
                border: "1px solid #fde68a",
                color: "#92400e",
                fontSize: 12.5,
                marginBottom: 14,
              }}
            >
              {data.disclaimer}
            </div>

            {data.students.length === 0 ? (
              <div style={{ color: "var(--text-muted)", fontSize: 13, padding: "12px 0" }}>
                No proctoring events recorded for this coding test.
              </div>
            ) : (
              <>
                <h4 style={{ fontSize: 14, fontWeight: 700, marginBottom: 8 }}>
                  Per-Student Summary ({data.total_events} total events)
                </h4>
                <div className="table-container" style={{ marginBottom: 16 }}>
                  <table className="clan-table">
                    <thead>
                      <tr>
                        <th>Student</th>
                        <th>Attempt</th>
                        <th>Total</th>
                        <th>Breakdown</th>
                        <th>Last Event</th>
                      </tr>
                    </thead>
                    <tbody>
                      {data.students.map((s) => (
                        <tr key={s.student_id}>
                          <td>
                            <div style={{ fontWeight: 600 }}>{s.student_name}</div>
                            <div style={{ fontSize: 12, color: "var(--text-muted)" }}>{s.student_email}</div>
                          </td>
                          <td><span className="badge badge-medium">{s.attempt_status}</span></td>
                          <td><strong>{s.total_events}</strong></td>
                          <td style={{ fontSize: 12 }}>
                            {Object.entries(s.counts_by_type).map(([k, v]) => (
                              <span key={k} className="badge badge-hard" style={{ marginRight: 6, marginBottom: 4 }}>
                                {EVENT_LABELS[k] || k}: {v}
                              </span>
                            ))}
                          </td>
                          <td style={{ fontSize: 12 }}>{s.last_event_at ? formatDate(s.last_event_at, true) : "—"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                <h4 style={{ fontSize: 14, fontWeight: 700, marginBottom: 8 }}>Recent Events</h4>
                <div className="table-container">
                  <table className="clan-table">
                    <thead>
                      <tr>
                        <th>Time (Server)</th>
                        <th>Student</th>
                        <th>Event</th>
                        <th>Detail</th>
                      </tr>
                    </thead>
                    <tbody>
                      {data.recent_events.slice(0, 30).map((ev) => (
                        <tr key={ev.id}>
                          <td style={{ fontSize: 12 }}>{formatDate(ev.created_at, true)}</td>
                          <td style={{ fontSize: 13 }}>{ev.student_name || `User #${ev.student_id}`}</td>
                          <td><span className="badge badge-medium">{EVENT_LABELS[ev.event_type] || ev.event_type}</span></td>
                          <td style={{ fontSize: 12, color: "var(--text-muted)" }}>{ev.detail || "—"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </>
        )}
      </div>
    </div>
  );
}
