import { useState } from "react";
import { Shield, KeyRound, LogOut, X, CheckCircle2 } from "lucide-react";
import { changePassword, logoutAllSessions } from "../api";
import "./dashboard.css";

export default function AccountSecurityModal({ currentUser, onClose, onSessionUpdate, onLogout }) {
  const [currentPw, setCurrentPw] = useState("");
  const [newPw, setNewPw] = useState("");
  const [confirmPw, setConfirmPw] = useState("");
  const [error, setError] = useState(null);
  const [success, setSuccess] = useState(null);
  const [isSaving, setIsSaving] = useState(false);
  const [isRevoking, setIsRevoking] = useState(false);

  const handleChangePassword = async (e) => {
    e.preventDefault();
    setError(null);
    setSuccess(null);

    if (newPw !== confirmPw) {
      setError("New password and confirmation do not match.");
      return;
    }
    setIsSaving(true);
    try {
      const res = await changePassword(currentPw, newPw);
      if (onSessionUpdate) onSessionUpdate(res.access_token, res.user);
      setCurrentPw("");
      setNewPw("");
      setConfirmPw("");
      setSuccess("Password updated. All other active sessions have been signed out.");
    } catch (err) {
      setError(err.message);
    } finally {
      setIsSaving(false);
    }
  };

  const handleLogoutAll = async () => {
    if (!window.confirm("Sign out of Code Clan on every device (including this browser)?")) return;
    setError(null);
    setIsRevoking(true);
    try {
      await logoutAllSessions();
      onLogout();
    } catch (err) {
      setError(err.message);
      setIsRevoking(false);
    }
  };

  return (
    <div
      style={{
        position: "fixed",
        inset: 0,
        backgroundColor: "rgba(15, 23, 42, 0.55)",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        padding: 16,
        zIndex: 1000,
      }}
      onClick={onClose}
    >
      <div
        className="card"
        style={{ width: "100%", maxWidth: 460, margin: 0, boxShadow: "0 20px 45px rgba(15, 23, 42, 0.25)" }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="section-head" style={{ marginBottom: 14 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <Shield size={18} style={{ color: "var(--primary)" }} />
            <div>
              <h3 style={{ fontSize: 17, margin: 0 }}>Account Security</h3>
              <p style={{ fontSize: 12, color: "var(--text-muted)", margin: 0 }}>
                {currentUser.name} • {currentUser.email}
              </p>
            </div>
          </div>
          <button type="button" className="btn btn-outline btn-sm" onClick={onClose} aria-label="Close">
            <X size={15} />
          </button>
        </div>

        {error && <div className="auth-error">{error}</div>}
        {success && (
          <div
            style={{
              padding: "10px 12px",
              borderRadius: 8,
              background: "#f0fdf4",
              border: "1px solid #bbf7d0",
              color: "#166534",
              fontSize: 13,
              marginBottom: 14,
              display: "flex",
              alignItems: "center",
              gap: 8,
            }}
          >
            <CheckCircle2 size={16} />
            <span>{success}</span>
          </div>
        )}

        <form onSubmit={handleChangePassword}>
          <div className="form-group">
            <label className="form-label">Current Password</label>
            <input
              type="password"
              className="form-input"
              required
              autoComplete="current-password"
              value={currentPw}
              onChange={(e) => setCurrentPw(e.target.value)}
            />
          </div>

          <div className="form-group">
            <label className="form-label">New Password</label>
            <input
              type="password"
              className="form-input"
              required
              minLength={8}
              placeholder="At least 8 characters"
              autoComplete="new-password"
              value={newPw}
              onChange={(e) => setNewPw(e.target.value)}
            />
          </div>

          <div className="form-group">
            <label className="form-label">Confirm New Password</label>
            <input
              type="password"
              className="form-input"
              required
              minLength={8}
              autoComplete="new-password"
              value={confirmPw}
              onChange={(e) => setConfirmPw(e.target.value)}
            />
          </div>

          <button type="submit" className="btn btn-primary" style={{ width: "100%" }} disabled={isSaving}>
            <KeyRound size={15} /> {isSaving ? "Updating..." : "Update Password"}
          </button>
        </form>

        <hr style={{ border: "none", borderTop: "1px solid var(--border)", margin: "18px 0" }} />

        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12 }}>
          <div>
            <div style={{ fontWeight: 600, fontSize: 13 }}>Sign out everywhere</div>
            <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
              Immediately revokes tokens on all other browsers and devices.
            </div>
          </div>
          <button
            type="button"
            className="btn btn-outline btn-sm"
            style={{ color: "#b91c1c", borderColor: "#fecaca", whiteSpace: "nowrap" }}
            onClick={handleLogoutAll}
            disabled={isRevoking}
          >
            <LogOut size={14} /> {isRevoking ? "Signing out..." : "Sign Out All"}
          </button>
        </div>
      </div>
    </div>
  );
}
