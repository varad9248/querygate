import { FormEvent, useState } from "react";
import { SDUIRenderer } from "./components/SDUIRenderer";
import type { AnySDUIPayload, TokenResponse } from "./types/sdui";

const API_BASE = import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000";

function parseSseFrames(buffer: string): { events: AnySDUIPayload[]; remainder: string } {
  const events: AnySDUIPayload[] = [];
  const blocks = buffer.split("\n\n");
  const remainder = blocks.pop() ?? "";

  for (const block of blocks) {
    const dataLine = block
      .split("\n")
      .find((line) => line.startsWith("data:"));
    if (!dataLine) continue;
    const rawJson = dataLine.slice(5).trim();
    if (!rawJson) continue;
    try {
      events.push(JSON.parse(rawJson) as AnySDUIPayload);
    } catch {
      events.push({ type: "error", schema_version: "1.0", code: "parse_error", message: "Invalid SSE JSON frame" });
    }
  }
  return { events, remainder };
}

export function App() {
  const [email, setEmail] = useState("bob.eng@querygate.local");
  const [password, setPassword] = useState("password123");
  const [auth, setAuth] = useState<TokenResponse | null>(null);
  const [authError, setAuthError] = useState<string | null>(null);

  const [query, setQuery] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [streamedAnswer, setStreamedAnswer] = useState("");
  const [components, setComponents] = useState<AnySDUIPayload[]>([]);

  async function handleLogin(e: FormEvent) {
    e.preventDefault();
    setAuthError(null);
    try {
      const resp = await fetch(`${API_BASE}/auth/login`, {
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
      setAuth(data);
      setComponents([]);
      setStreamedAnswer("");
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : "Network error");
    }
  }

  async function handleAsk(e: FormEvent) {
    e.preventDefault();
    if (!auth || !query.trim() || streaming) return;

    setStreaming(true);
    setStreamedAnswer("");
    setComponents([]);

    try {
      const resp = await fetch(`${API_BASE}/query/stream`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${auth.access_token}`,
        },
        body: JSON.stringify({ query: query.trim(), top_k: 5 }),
      });

      if (!resp.ok || !resp.body) {
        const text = await resp.text().catch(() => "Request failed");
        setComponents([
          { schema_version: "1.0", type: "error", code: `http_${resp.status}`, message: text },
        ]);
        return;
      }

      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const { events, remainder } = parseSseFrames(buffer);
        buffer = remainder;

        for (const ev of events) {
          if (ev.type === "answer") {
            const delta = typeof ev.delta === "string" ? ev.delta : "";
            if (delta) {
              setStreamedAnswer((prev) => prev + delta);
            }
          } else {
            setComponents((prev) => [...prev, ev]);
          }
        }
      }
    } catch (err) {
      setComponents([
        {
          schema_version: "1.0",
          type: "error",
          code: "network_error",
          message: err instanceof Error ? err.message : "Stream error",
        },
      ]);
    } finally {
      setStreaming(false);
    }
  }

  return (
    <main className="container">
      <header className="header">
        <h1>QueryGate</h1>
        {auth ? (
          <div className="user-pill">
            <span>
              <strong>{auth.workspace_id}</strong> · {auth.roles.join(", ")}
            </span>
            <button type="button" className="btn-link" onClick={() => setAuth(null)}>
              Sign out
            </button>
          </div>
        ) : (
          <span className="muted small">Permission-Aware Enterprise RAG</span>
        )}
      </header>

      {!auth ? (
        <form className="card form" onSubmit={handleLogin}>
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
        </form>
      ) : (
        <>
          <form className="card query-bar" onSubmit={handleAsk}>
            <input
              type="text"
              placeholder="Ask about engineering runbooks, policies, or incidents…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              disabled={streaming}
            />
            <button type="submit" className="btn-primary" disabled={streaming || !query.trim()}>
              {streaming ? "Streaming…" : "Ask"}
            </button>
          </form>

          <section className="results">
            {(streamedAnswer || streaming) && (
              <SDUIRenderer
                component={{
                  schema_version: "1.0",
                  type: "answer",
                  delta: streamedAnswer || "Thinking…",
                  done: !streaming,
                }}
              />
            )}
            {components.map((comp, idx) => (
              <SDUIRenderer
                key={`${comp.type}-${idx}`}
                component={comp}
                apiBase={API_BASE}
                authToken={auth.access_token}
              />
            ))}
          </section>
        </>
      )}
    </main>
  );
}

export default App;
