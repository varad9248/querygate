import type { TokenResponse } from "../types/sdui";

interface HeaderBarProps {
  auth: TokenResponse | null;
  uploadsEnabled: boolean;
  hasTurns: boolean;
  streaming: boolean;
  onOpenUpload: () => void;
  onOpenOps: () => void;
  onNewChat: () => void;
  onSignOut: () => void;
}

export function HeaderBar({
  auth,
  uploadsEnabled,
  hasTurns,
  streaming,
  onOpenUpload,
  onOpenOps,
  onNewChat,
  onSignOut,
}: HeaderBarProps) {
  return (
    <header className="header">
      <h1>QueryGate</h1>
      {auth ? (
        <div className="header-actions">
          {uploadsEnabled && (
            <button type="button" className="btn-secondary btn-sm" onClick={onOpenUpload}>
              Upload Doc
            </button>
          )}
          <button type="button" className="btn-secondary btn-sm" onClick={onOpenOps}>
            Ops &amp; Audit
          </button>
          {hasTurns && (
            <button
              type="button"
              className="btn-link"
              onClick={onNewChat}
              disabled={streaming}
            >
              New chat
            </button>
          )}
          <div className="user-pill">
            <span>
              <strong>{auth.workspace_id}</strong> · {auth.roles.join(", ")}
            </span>
            <button type="button" className="btn-link" onClick={onSignOut}>
              Sign out
            </button>
          </div>
        </div>
      ) : (
        <span className="muted small">Permission-Aware Enterprise RAG</span>
      )}
    </header>
  );
}
