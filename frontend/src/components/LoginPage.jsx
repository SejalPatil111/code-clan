import { useEffect, useState } from "react";
import { GraduationCap, BookOpen, LogIn, UserPlus, KeyRound } from "lucide-react";
import { fetchSsoConfig, login, register, resetPassword, ssoLoginUrl } from "../api";
import "./dashboard.css";

export default function LoginPage({ onAuthenticated }) {
  const [mode, setMode] = useState("login"); // 'login' | 'register' | 'reset'
  const [form, setForm] = useState({
    name: "",
    email: "",
    password: "",
    role: "student",
    invite_code: "",
    reset_code: "",
  });
  const [error, setError] = useState(() => new URLSearchParams(window.location.search).get("sso_error"));
  const [isLoading, setIsLoading] = useState(false);
  const [sso, setSso] = useState({ loaded: false, sso_enabled: false, local_auth_enabled: true });

  useEffect(() => {
    fetchSsoConfig()
      .then((cfg) => setSso({ loaded: true, ...cfg }))
      .catch(() => setSso((s) => ({ ...s, loaded: true })));
    if (new URLSearchParams(window.location.search).has("sso_error")) {
      window.history.replaceState({}, "", window.location.pathname);
    }
  }, []);

  const ssoOnly = sso.sso_enabled && !sso.local_auth_enabled;
  const ssoButton = (
    <a
      href={ssoLoginUrl}
      className="btn btn-primary"
      style={{ width: "100%", padding: 12, display: "flex", justifyContent: "center", gap: 8, textDecoration: "none" }}
    >
      <LogIn size={16} /> Sign in with SSO
    </a>
  );

  const update = (field) => (e) => setForm({ ...form, [field]: e.target.value });

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError(null);
    setIsLoading(true);
    try {
      let res;
      if (mode === "login") {
        res = await login(form.email.trim(), form.password);
      } else if (mode === "register") {
        res = await register({
          name: form.name.trim(),
          email: form.email.trim(),
          password: form.password,
          role: "student", // public sign-up always creates a student account
          invite_code: form.invite_code.trim() || undefined,
        });
      } else {
        res = await resetPassword({
          email: form.email.trim(),
          reset_code: form.reset_code.trim(),
          new_password: form.password,
        });
      }
      onAuthenticated(res.access_token, res.user);
    } catch (err) {
      setError(err.message);
    } finally {
      setIsLoading(false);
    }
  };

  const switchMode = (next) => {
    setMode(next);
    setError(null);
    setForm((prev) => ({ ...prev, password: "" }));
  };

  const heading =
    mode === "login"
      ? "Welcome back"
      : mode === "register"
        ? "Create your account"
        : "Reset your password";

  const subtitle =
    mode === "login"
      ? "Log in to open your dashboard."
      : mode === "register"
        ? "Create a student account, or activate an invited account with your one-time code."
        : "Enter the one-time reset code provided by your instructor or administrator.";

  return (
    <div className="auth-page">
      <section className="auth-showcase">
        <div>
          <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
            <div className="brand-logo-icon">&lt;/&gt;</div>
            <div>
              <div className="brand-title">Code Clan</div>
              <div className="brand-subtitle">Department Workspace</div>
            </div>
          </div>
          <h1>
            One platform.
            <br />
            Built for every role.
          </h1>
          <p>
            Sign in and Code Clan opens the right workspace for you: tools for running classes if you
            teach, and practice, tests, and progress tracking if you're a student.
          </p>

          <div className="auth-role-preview">
            <div>
              <h4>
                <GraduationCap size={16} /> Teachers
              </h4>
              <ul>
                <li>• Class analytics dashboard</li>
                <li>• Question bank &amp; test cases</li>
                <li>• Assignments &amp; deadlines</li>
                <li>• Proctored coding tests</li>
                <li>• Student progress roster</li>
              </ul>
            </div>
            <div>
              <h4>
                <BookOpen size={16} /> Students
              </h4>
              <ul>
                <li>• Personal progress &amp; XP</li>
                <li>• Practice coding workspace</li>
                <li>• Assigned coursework</li>
                <li>• Timed coding tests</li>
                <li>• Leaderboard</li>
              </ul>
            </div>
          </div>
        </div>
        <div style={{ fontSize: 12, color: "#64748b" }}>© {new Date().getFullYear()} Code Clan</div>
      </section>

      <section className="auth-form-wrap">
        <div className="auth-card">
          {ssoOnly ? (
            <>
              <h2>Welcome</h2>
              <p style={{ color: "var(--text-muted)", fontSize: 14 }}>
                Sign in with your institution account to open your dashboard.
              </p>
              {error && <div className="auth-error">{error}</div>}
              {ssoButton}
            </>
          ) : (
            <>
          {sso.sso_enabled && (
            <div style={{ marginBottom: 16 }}>{ssoButton}</div>
          )}
          <h2>{heading}</h2>
          <p style={{ color: "var(--text-muted)", fontSize: 14 }}>{subtitle}</p>

          <div className="auth-tabs">
            <button type="button" className={mode === "login" ? "active" : ""} onClick={() => switchMode("login")}>
              Log In
            </button>
            <button
              type="button"
              className={mode === "register" ? "active" : ""}
              onClick={() => switchMode("register")}
            >
              Sign Up
            </button>
            <button type="button" className={mode === "reset" ? "active" : ""} onClick={() => switchMode("reset")}>
              Reset Password
            </button>
          </div>

          {error && <div className="auth-error">{error}</div>}

          <form onSubmit={handleSubmit}>
            {mode === "register" && (
              <>
                <div className="form-group">
                  <label className="form-label">Invitation code (only if your instructor gave you one)</label>
                  <input
                    className="form-input"
                    autoComplete="off"
                    placeholder="Leave empty for a normal student account"
                    value={form.invite_code}
                    onChange={update("invite_code")}
                  />
                </div>

                <div className="form-group">
                  <label className="form-label">Full Name</label>
                  <input
                    className="form-input"
                    required
                    minLength={2}
                    placeholder="e.g. Aarav Sharma"
                    value={form.name}
                    onChange={update("name")}
                  />
                </div>
              </>
            )}

            <div className="form-group">
              <label className="form-label">Email</label>
              <input
                type="email"
                className="form-input"
                required
                placeholder="you@college.edu"
                value={form.email}
                onChange={update("email")}
                autoComplete="email"
              />
            </div>

            {mode === "reset" && (
              <div className="form-group">
                <label className="form-label">One-Time Reset Code</label>
                <input
                  className="form-input"
                  required
                  autoComplete="off"
                  placeholder="Paste code from your instructor or admin"
                  value={form.reset_code}
                  onChange={update("reset_code")}
                />
              </div>
            )}

            <div className="form-group">
              <label className="form-label">{mode === "reset" ? "New Password" : "Password"}</label>
              <input
                type="password"
                className="form-input"
                required
                minLength={mode === "login" ? 1 : 8}
                placeholder={mode === "login" ? "Your password" : "At least 8 characters (avoid common passwords)"}
                value={form.password}
                onChange={update("password")}
                autoComplete={mode === "login" ? "current-password" : "new-password"}
              />
            </div>

            <button type="submit" className="btn btn-primary" style={{ width: "100%", padding: 12 }} disabled={isLoading}>
              {mode === "login" ? (
                <LogIn size={16} />
              ) : mode === "register" ? (
                <UserPlus size={16} />
              ) : (
                <KeyRound size={16} />
              )}
              {isLoading
                ? "Please wait..."
                : mode === "login"
                  ? "Log In"
                  : mode === "register"
                    ? "Create Account"
                    : "Update Password & Log In"}
            </button>
          </form>

          {mode === "register" && (
            <p style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 14 }}>
              Teacher or pre-provisioned account? Enter your assigned email along with the one-time
              invitation code from your instructor or administrator.
            </p>
          )}

          {mode === "login" && (
            <p style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 14 }}>
              Forgot your password? Ask your instructor or administrator for a one-time reset code,
              then open the{" "}
              <button
                type="button"
                onClick={() => switchMode("reset")}
                style={{
                  background: "none",
                  border: "none",
                  padding: 0,
                  color: "var(--primary)",
                  cursor: "pointer",
                  fontWeight: 600,
                  fontSize: 12,
                }}
              >
                Reset Password
              </button>{" "}
              tab.
            </p>
          )}
            </>
          )}
        </div>
      </section>
    </div>
  );
}
