import { FormEvent, useEffect, useRef, useState } from "react";
import { OpsAuditDrawer } from "./components/OpsAuditDrawer";
import { SDUIRenderer } from "./components/SDUIRenderer";
import { UploadDocModal } from "./components/UploadDocModal";
import type { AnySDUIPayload, CitationItem, TokenResponse } from "./types/sdui";

const API_BASE = import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000";

interface ChatTurn {
  id: string;
  question: string;
  steps: string[];
  stepsOpen: boolean;
  answer: string;
  streaming: boolean;
  citations: CitationItem[];
  expandedCitationId: string | null;
  components: AnySDUIPayload[];
}

interface ParsedSseEvent {
  event: string;
  data: Record<string, unknown>;
}

function parseSseFrames(buffer: string): { events: ParsedSseEvent[]; remainder: string } {
  const events: ParsedSseEvent[] = [];
  const blocks = buffer.split("\n\n");
  const remainder = blocks.pop() ?? "";

  for (const block of blocks) {
    const lines = block.split("\n");
    const eventLine = lines.find((line) => line.startsWith("event:"));
    const dataLine = lines.find((line) => line.startsWith("data:"));
    if (!dataLine) continue;
    const rawJson = dataLine.slice(5).trim();
    if (!rawJson) continue;
    try {
      const data = JSON.parse(rawJson) as Record<string, unknown>;
      events.push({
        event: eventLine ? eventLine.slice(6).trim() : String(data.type ?? "message"),
        data,
      });
    } catch {
      events.push({
        event: "error",
        data: {
          type: "error",
          schema_version: "1.0",
          code: "parse_error",
          message: "Invalid SSE JSON frame",
        },
      });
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
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [showScrollDown, setShowScrollDown] = useState(false);
  const [opsOpen, setOpsOpen] = useState(false);
  const [uploadOpen, setUploadOpen] = useState(false);
  const [uploadsEnabled, setUploadsEnabled] = useState(true);
  const threadRef = useRef<HTMLElement | null>(null);
  const shouldAutoScrollRef = useRef(true);

  useEffect(() => {
    fetch(`${API_BASE}/health`)
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (data && typeof data.uploads_enabled === "boolean") {
          setUploadsEnabled(data.uploads_enabled);
        }
      })
      .catch(() => {
        // Keep default on network error during initial boot
      });
  }, []);

  function scrollToBottom(behavior: ScrollBehavior = "smooth") {
    const el = threadRef.current;
    if (!el) return;
    el.scrollTo({ top: el.scrollHeight, behavior });
    shouldAutoScrollRef.current = true;
    setShowScrollDown(false);
  }

  function handleThreadScroll() {
    const el = threadRef.current;
    if (!el) return;
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    const atBottom = distanceFromBottom < 80;
    shouldAutoScrollRef.current = atBottom;
    setShowScrollDown(!atBottom);
  }

  useEffect(() => {
    if (shouldAutoScrollRef.current) {
      const el = threadRef.current;
      if (el) {
        el.scrollTop = el.scrollHeight;
      }
    }
  }, [turns]);

  function updateTurn(turnId: string, updater: (turn: ChatTurn) => ChatTurn) {
    setTurns((prev) => prev.map((t) => (t.id === turnId ? updater(t) : t)));
  }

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
      setTurns([]);
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : "Network error");
    }
  }

  async function handleAsk(e: FormEvent) {
    e.preventDefault();
    if (!auth || !query.trim() || streaming) return;

    const question = query.trim();
    const turnId = `turn-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    // Send at most the last 3 completed turns (6 messages) to match API max_length=6.
    // Include abstained turns using "(no answer found)" so follow-ups keep earlier context.
    const history = turns
      .filter((t) => !t.streaming)
      .slice(-3)
      .flatMap((t) => {
        const hasAbstain = t.components.some((c) => c.type === "abstain_notice");
        const assistantText = (
          t.answer.trim() || (hasAbstain ? "(no answer found)" : "(no answer found)")
        ).slice(0, 600);
        return [
          { role: "user" as const, content: t.question.slice(0, 600) },
          { role: "assistant" as const, content: assistantText },
        ];
      });

    setQuery("");
    setStreaming(true);
    shouldAutoScrollRef.current = true;
    setShowScrollDown(false);
    setTurns((prev) => [
      ...prev,
      {
        id: turnId,
        question,
        steps: [],
        stepsOpen: true,
        answer: "",
        streaming: true,
        citations: [],
        expandedCitationId: null,
        components: [],
      },
    ]);

    try {
      const resp = await fetch(`${API_BASE}/query/stream`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${auth.access_token}`,
        },
        body: JSON.stringify({ query: question, top_k: 5, history }),
      });

      if (!resp.ok || !resp.body) {
        let friendlyMessage = "Request failed. Please try again.";
        if (resp.status === 429) {
          friendlyMessage =
            "Demo is temporarily busy or rate-limited — please try again shortly.";
        } else {
          const err = await resp.json().catch(() => null);
          if (err && typeof err.detail === "string") {
            friendlyMessage = err.detail;
          }
        }
        updateTurn(turnId, (t) => ({
          ...t,
          streaming: false,
          components: [
            ...t.components,
            {
              schema_version: "1.0",
              type: "error",
              code: resp.status === 429 ? "rate_limited" : `http_${resp.status}`,
              message: friendlyMessage,
            },
          ],
        }));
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

        for (const frame of events) {
          if (frame.event === "status") {
            const stepText = typeof frame.data.step === "string" ? frame.data.step : "";
            if (stepText) {
              updateTurn(turnId, (t) => ({ ...t, steps: [...t.steps, stepText] }));
            }
            continue;
          }

          const ev = frame.data as AnySDUIPayload;
          if (ev.type === "answer") {
            const delta = typeof ev.delta === "string" ? ev.delta : "";
            if (delta) {
              updateTurn(turnId, (t) => ({ ...t, answer: t.answer + delta }));
            }
          } else if (ev.type === "citation_list") {
            const list = Array.isArray(ev.citations)
              ? (ev.citations as CitationItem[])
              : [];
            updateTurn(turnId, (t) => ({
              ...t,
              citations: list,
              expandedCitationId: list[0]?.chunk_id ?? null,
              components: [...t.components, ev],
            }));
          } else {
            updateTurn(turnId, (t) => ({
              ...t,
              components: [...t.components, ev],
            }));
          }
        }
      }
    } catch (err) {
      updateTurn(turnId, (t) => ({
        ...t,
        components: [
          ...t.components,
          {
            schema_version: "1.0",
            type: "error",
            code: "network_error",
            message: err instanceof Error ? err.message : "Stream error",
          },
        ],
      }));
    } finally {
      updateTurn(turnId, (t) => ({ ...t, streaming: false, stepsOpen: false }));
      setStreaming(false);
    }
  }

  return (
    <div className="app-shell">
      <header className="header">
        <h1>QueryGate</h1>
        {auth ? (
          <div className="header-actions">
            {uploadsEnabled && (
              <button
                type="button"
                className="btn-secondary btn-sm"
                onClick={() => setUploadOpen(true)}
              >
                Upload Doc
              </button>
            )}
            <button
              type="button"
              className="btn-secondary btn-sm"
              onClick={() => setOpsOpen(true)}
            >
              Ops &amp; Audit
            </button>
            {turns.length > 0 && (
              <button
                type="button"
                className="btn-link"
                onClick={() => setTurns([])}
                disabled={streaming}
              >
                New chat
              </button>
            )}
            <div className="user-pill">
              <span>
                <strong>{auth.workspace_id}</strong> · {auth.roles.join(", ")}
              </span>
              <button type="button" className="btn-link" onClick={() => setAuth(null)}>
                Sign out
              </button>
            </div>
          </div>
        ) : (
          <span className="muted small">Permission-Aware Enterprise RAG</span>
        )}
      </header>

      {!auth ? (
        <main className="login-wrap">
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
            <p className="muted small demo-notice">
              Shared public demo — do not enter real or private data.
            </p>
          </form>
        </main>
      ) : (
        <>
          <main
            ref={threadRef}
            className="chat-thread"
            onScroll={handleThreadScroll}
          >
            {turns.length === 0 ? (
              <div className="empty-state">
                <p className="empty-title">Ask QueryGate anything</p>
                <p className="muted small">
                  Answers are strictly grounded in your workspace ({auth.workspace_id}) and role
                  permissions ({auth.roles.join(", ")}).
                </p>
              </div>
            ) : (
              turns.map((turn) => (
                <article key={turn.id} className="chat-turn">
                  <div className="user-bubble">{turn.question}</div>
                  <div className="assistant-turn">
                    {turn.steps.length > 0 && (
                      <div className="steps-box">
                        <button
                          type="button"
                          className="steps-toggle"
                          onClick={() =>
                            updateTurn(turn.id, (t) => ({
                              ...t,
                              stepsOpen: !t.stepsOpen,
                            }))
                          }
                        >
                          <span className={`steps-dot ${turn.streaming ? "pulse" : ""}`} />
                          <span>
                            {turn.streaming
                              ? turn.steps[turn.steps.length - 1]
                              : `Thought through ${turn.steps.length} step${turn.steps.length === 1 ? "" : "s"}`}
                          </span>
                          <span className="steps-caret">
                            {turn.stepsOpen ? "▾" : "▸"}
                          </span>
                        </button>
                        {turn.stepsOpen && (
                          <ol className="steps-list">
                            {turn.steps.map((step, i) => (
                              <li key={`${turn.id}-step-${i}`}>{step}</li>
                            ))}
                          </ol>
                        )}
                      </div>
                    )}
                    {(turn.answer || turn.streaming) && (
                      <SDUIRenderer
                        component={{
                          schema_version: "1.0",
                          type: "answer",
                          delta: turn.answer || "Thinking…",
                          done: !turn.streaming,
                        }}
                        citations={turn.citations}
                        onSelectCitation={(id) => {
                          updateTurn(turn.id, (t) => ({
                            ...t,
                            expandedCitationId: id,
                          }));
                          if (id) {
                            document
                              .getElementById(`source-${id}`)
                              ?.scrollIntoView({ behavior: "smooth", block: "nearest" });
                          }
                        }}
                      />
                    )}
                    {turn.components.map((comp, idx) => (
                      <SDUIRenderer
                        key={`${turn.id}-${comp.type}-${idx}`}
                        component={comp}
                        apiBase={API_BASE}
                        authToken={auth.access_token}
                        expandedCitationId={turn.expandedCitationId}
                        onSelectCitation={(id) =>
                          updateTurn(turn.id, (t) => ({ ...t, expandedCitationId: id }))
                        }
                      />
                    ))}
                  </div>
                </article>
              ))
            )}
          </main>

          <footer className="composer-bar">
            {showScrollDown && (
              <button
                type="button"
                className="scroll-down-btn"
                title="Jump to latest message"
                onClick={() => scrollToBottom("smooth")}
              >
                ↓
              </button>
            )}
            <form className="card query-bar" onSubmit={handleAsk}>
              <input
                type="text"
                placeholder="Ask about engineering runbooks, policies, or incidents…"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                disabled={streaming}
                autoFocus
              />
              <button
                type="submit"
                className="btn-primary"
                disabled={streaming || !query.trim()}
              >
                {streaming ? "Sending…" : "Send"}
              </button>
            </form>
            <p className="muted small demo-notice">
              Shared public demo — do not enter real or private data.
            </p>
          </footer>

          <OpsAuditDrawer
            open={opsOpen}
            onClose={() => setOpsOpen(false)}
            apiBase={API_BASE}
            authToken={auth.access_token}
          />
          {uploadsEnabled && (
            <UploadDocModal
              open={uploadOpen}
              onClose={() => setUploadOpen(false)}
              apiBase={API_BASE}
              authToken={auth.access_token}
              workspaceId={auth.workspace_id}
            />
          )}
        </>
      )}
    </div>
  );
}

export default App;
