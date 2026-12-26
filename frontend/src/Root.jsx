import { useCallback, useEffect, useState } from "react";
import App from "./App.jsx";
import LoginPage from "./components/LoginPage.jsx";
import {
  clearSession,
  fetchMe,
  getStoredSession,
  isSsoEnabled,
  ssoLogoutUrl,
  logoutSession,
  setUnauthorizedHandler,
  storeSession,
} from "./api";

/**
 * Auth gate: restores the session from the backend HttpOnly cookie via /auth/me,
 * shows the login page when signed out, otherwise renders the role-aware App.
 */
export default function Root() {
  const [session, setSession] = useState(() => getStoredSession());
  const [checking, setChecking] = useState(true);

  const logout = useCallback(() => {
    clearSession();
    if (isSsoEnabled()) {
      // Clears Code Clan cookies and ends the Keycloak session, then returns here.
      window.location.assign(ssoLogoutUrl);
      return;
    }
    logoutSession().catch(() => {});
    setSession(null);
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      clearSession();
      setSession(null);
    });
  }, []);

  // Re-validate (or restore) the HttpOnly cookie session on initial load.
  useEffect(() => {
    let active = true;
    fetchMe()
      .then((user) => {
        if (!active) return;
        storeSession(null, user);
        setSession({ user });
      })
      .catch(() => {
        if (!active) return;
        clearSession();
        setSession(null);
      })
      .finally(() => {
        if (active) setChecking(false);
      });
    return () => {
      active = false;
    };
  }, []);

  const handleAuthenticated = (token, user) => {
    storeSession(token, user);
    setSession({ user });
  };

  if (checking && !session) {
    return (
      <div style={{ minHeight: "100vh", display: "flex", alignItems: "center", justifyContent: "center", color: "var(--text-muted)" }}>
        Restoring session...
      </div>
    );
  }

  if (!session) {
    return <LoginPage onAuthenticated={handleAuthenticated} />;
  }

  // key forces a clean App state when a different user logs in
  return (
    <App
      key={session.user.id}
      currentUser={session.user}
      onLogout={logout}
      onSessionUpdate={handleAuthenticated}
    />
  );
}
