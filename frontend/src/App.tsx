import { FormEvent, useEffect, useRef, useState } from "react";
import { ChatMessageList } from "./components/ChatMessageList";
import { HeaderBar } from "./components/HeaderBar";
import { LoginForm } from "./components/LoginForm";
import { OpsAuditDrawer } from "./components/OpsAuditDrawer";
import { UploadDocModal } from "./components/UploadDocModal";
import { useChatStream } from "./hooks/useChatStream";
import type { TokenResponse } from "./types/sdui";

const API_BASE = import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000";

export function App() {
  const [auth, setAuth] = useState<TokenResponse | null>(null);
  const [showScrollDown, setShowScrollDown] = useState(false);
  const [opsOpen, setOpsOpen] = useState(false);
  const [uploadOpen, setUploadOpen] = useState(false);
  const [uploadsEnabled, setUploadsEnabled] = useState(true);
  const threadRef = useRef<HTMLElement | null>(null);
  const shouldAutoScrollRef = useRef(true);

  const {
    query,
    setQuery,
    streaming,
    turns,
    sendQuestion,
    resetChat,
    toggleSteps,
    selectCitation,
  } = useChatStream(API_BASE, auth);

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
    if (shouldAutoScrollRef.current && threadRef.current) {
      threadRef.current.scrollTop = threadRef.current.scrollHeight;
    }
  }, [turns]);

  async function handleAsk(e: FormEvent) {
    e.preventDefault();
    shouldAutoScrollRef.current = true;
    setShowScrollDown(false);
    await sendQuestion(query);
  }

  return (
    <div className="app-shell">
      <HeaderBar
        auth={auth}
        uploadsEnabled={uploadsEnabled}
        hasTurns={turns.length > 0}
        streaming={streaming}
        onOpenUpload={() => setUploadOpen(true)}
        onOpenOps={() => setOpsOpen(true)}
        onNewChat={resetChat}
        onSignOut={() => setAuth(null)}
      />

      {!auth ? (
        <LoginForm
          apiBase={API_BASE}
          onSuccess={(token) => {
            setAuth(token);
            resetChat();
          }}
        />
      ) : (
        <>
          <ChatMessageList
            threadRef={threadRef}
            turns={turns}
            auth={auth}
            apiBase={API_BASE}
            onScroll={handleThreadScroll}
            onToggleSteps={toggleSteps}
            onSelectCitation={selectCitation}
          />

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
