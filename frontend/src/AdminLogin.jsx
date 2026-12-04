import { useState } from "react";
import "./Login.css";

const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL ||
  import.meta.env.VITE_API_URL ||
  "http://127.0.0.1:8000";

function AdminLogin({ onAdminLogin, onBackToSplash }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError("");

    const trimmedEmail = email.trim().toLowerCase();
    const trimmedPassword = password.trim();

    if (!trimmedEmail || !trimmedPassword) {
      setError("Please enter your administrator email and password.");
      return;
    }

    setLoading(true);
    try {
      const response = await fetch(`${API_BASE_URL}/auth/admin/login`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        credentials: "include",
        body: JSON.stringify({
          email: trimmedEmail,
          password: trimmedPassword,
        }),
      });

      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(
          data.detail || "Invalid administrator credentials."
        );
      }

      if (data?.access_token) {
        localStorage.setItem("docquery_admin_token", data.access_token);
      }
      if (data?.user) {
        localStorage.setItem("docquery_admin_user", JSON.stringify(data.user));
      }

      onAdminLogin?.(data);
    } catch (err) {
      setError(
        err.message || "Unable to verify administrator credentials."
      );
    } finally {
      setLoading(false);
    }
  };

  return (
    <main className="login-page">
      <section className="login-card">
        {onBackToSplash && (
          <button
            type="button"
            className="auth-back-link"
            onClick={onBackToSplash}
            disabled={loading}
          >
            &larr; Back to role selection
          </button>
        )}

        <div className="login-brand">
          <div className="login-logo">D</div>
          <h1>DocQuery</h1>
          <p>Administrator Access</p>
        </div>

        <div className="login-heading">
          <h2>Administrator Login</h2>
          <p>Sign in to access the DocQuery administration panel.</p>
        </div>

        {error && (
          <div className="login-error-banner" role="alert">
            {error}
          </div>
        )}

        <form onSubmit={handleSubmit}>
          <label htmlFor="admin-email">Email</label>
          <input
            id="admin-email"
            type="email"
            placeholder="admin@company.com"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            disabled={loading}
            autoComplete="username"
            required
          />

          <div className="password-label">
            <label htmlFor="admin-password">Password</label>
          </div>
          <div className="password-input">
            <input
              id="admin-password"
              type={showPassword ? "text" : "password"}
              placeholder="Enter administrator password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              disabled={loading}
              autoComplete="current-password"
              required
            />
            <button
              type="button"
              className="show-password"
              onClick={() => setShowPassword(!showPassword)}
              disabled={loading}
            >
              {showPassword ? "Hide" : "Show"}
            </button>
          </div>

          <button type="submit" className="login-button" disabled={loading}>
            {loading ? "Signing in..." : "Sign In as Administrator"}
          </button>
        </form>
      </section>
    </main>
  );
}

export default AdminLogin;
