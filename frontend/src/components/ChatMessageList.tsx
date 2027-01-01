import type { RefObject } from "react";
import type { ChatTurn } from "../types/chat";
import type { TokenResponse } from "../types/sdui";
import { SDUIRenderer } from "./SDUIRenderer";

interface ChatMessageListProps {
  threadRef: RefObject<HTMLElement | null>;
  turns: ChatTurn[];
  auth: TokenResponse;
  apiBase: string;
  onScroll: () => void;
  onToggleSteps: (turnId: string) => void;
  onSelectCitation: (turnId: string, id: string | null, scrollIntoView?: boolean) => void;
}

export function ChatMessageList({
  threadRef,
  turns,
  auth,
  apiBase,
  onScroll,
  onToggleSteps,
  onSelectCitation,
}: ChatMessageListProps) {
  return (
    <main ref={threadRef} className="chat-thread" onScroll={onScroll}>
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
                    onClick={() => onToggleSteps(turn.id)}
                  >
                    <span className={`steps-dot ${turn.streaming ? "pulse" : ""}`} />
                    <span>
                      {turn.streaming
                        ? turn.steps[turn.steps.length - 1]
                        : `Thought through ${turn.steps.length} step${turn.steps.length === 1 ? "" : "s"}`}
                    </span>
                    <span className="steps-caret">{turn.stepsOpen ? "▾" : "▸"}</span>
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
                  onSelectCitation={(id) => onSelectCitation(turn.id, id, true)}
                />
              )}
              {turn.components.map((comp, idx) => (
                <SDUIRenderer
                  key={`${turn.id}-${comp.type}-${idx}`}
                  component={comp}
                  apiBase={apiBase}
                  authToken={auth.access_token}
                  expandedCitationId={turn.expandedCitationId}
                  onSelectCitation={(id) => onSelectCitation(turn.id, id, false)}
                />
              ))}
            </div>
          </article>
        ))
      )}
    </main>
  );
}
