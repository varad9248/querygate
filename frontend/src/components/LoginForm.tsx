import { FormEvent, useState } from "react";
import type { TokenResponse } from "../types/sdui";

interface LoginFormProps {
  apiBase: string;
  onSuccess: (auth: TokenResponse) => void;
}

export function LoginForm({ apiBase, onSuccess }: LoginFormProps) {
  const [email, setEmail] = useState("bob.eng@querygate.local");
  const [password, setPassword] = useState("password123");
  const [authError, setAuthError] = useState<string | null>(null);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setAuthError(null);
    try {
      const resp = await fetch(`${apiBase}/auth/login`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, password }),
      });
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({ detail: "Login failed" }));
        setAuthError(err.detail ?? "Login failed");
        return;
      }
      const data = (await resp.json()) as TokenResponse;
      onSuccess(data);
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : "Network error");
    }
  }

  return (
    <main className="login-wrap">
      <form className="card form" onSubmit={handleSubmit}>
        <div className="card-label">Sign In</div>
        <label>
          Email
          <input
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            required
          />
        </label>
        <label>
          Password
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
          />
        </label>
        {authError && <p className="error-inline">{authError}</p>}
        <button type="submit" className="btn-primary">
          Login
        </button>
        <p className="muted small demo-notice">
          Shared public demo — do not enter real or private data.
        </p>
      </form>
    </main>
  );
}
