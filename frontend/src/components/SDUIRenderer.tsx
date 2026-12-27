import { useState } from "react";
import type {
  AnySDUIPayload,
  ApprovalCardComponent,
  ApprovalDecisionResponse,
  ApprovalStatus,
  CitationItem,
  SDUIComponent,
} from "../types/sdui";

function isKnownComponent(payload: AnySDUIPayload): payload is SDUIComponent {
  return (
    payload.type === "answer" ||
    payload.type === "citation_list" ||
    payload.type === "abstain_notice" ||
    payload.type === "approval_card" ||
    payload.type === "error"
  );
}

interface CitationListProps {
  citations: CitationItem[];
  droppedIds: string[];
}

function CitationListView({ citations, droppedIds }: CitationListProps) {
  const [expandedId, setExpandedId] = useState<string | null>(
    citations[0]?.chunk_id ?? null
  );

  if (citations.length === 0) {
    return (
      <div className="card card-muted">
        <div className="card-label">Sources</div>
        <p className="muted">No verified inline citations returned.</p>
        {droppedIds.length > 0 && (
          <p className="muted small">
            Dropped unverified citation IDs: {droppedIds.join(", ")}
          </p>
        )}
      </div>
    );
  }

  return (
    <div className="card">
      <div className="card-label">Verified Sources ({citations.length})</div>
      <ul className="citation-list">
        {citations.map((item, idx) => {
          const isOpen = expandedId === item.chunk_id;
          return (
            <li key={item.chunk_id} className={`citation-item ${isOpen ? "open" : ""}`}>
              <button
                type="button"
                className="citation-toggle"
                onClick={() => setExpandedId(isOpen ? null : item.chunk_id)}
              >
                <span className="citation-badge">[{idx + 1}]</span>
                <span className="citation-title">{item.title}</span>
                <span className="citation-meta">{item.source_filename}</span>
                <span className="citation-score">{item.score.toFixed(2)}</span>
              </button>
              {isOpen && (
                <div className="citation-body">
                  <p className="snippet">{item.snippet}</p>
                  <code className="chunk-id">chunk_id: {item.chunk_id}</code>
                </div>
              )}
            </li>
          );
        })}
      </ul>
      {droppedIds.length > 0 && (
        <p className="muted small">
          Filtered out hallucinated citation IDs: {droppedIds.join(", ")}
        </p>
      )}
    </div>
  );
}

interface ApprovalCardViewProps {
  component: ApprovalCardComponent;
  apiBase?: string;
  authToken?: string;
}

function ApprovalCardView({ component, apiBase, authToken }: ApprovalCardViewProps) {
  const [status, setStatus] = useState<ApprovalStatus>(component.status);
  const [busy, setBusy] = useState(false);
  const [resultMsg, setResultMsg] = useState<string | null>(null);
  const [ticketId, setTicketId] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  async function decide(action: "confirm" | "reject") {
    if (!apiBase || !authToken || busy) return;
    setBusy(true);
    setErrorMsg(null);
    setResultMsg(null);

    try {
      const headers: Record<string, string> = {
        Authorization: `Bearer ${authToken}`,
      };
      if (action === "confirm" && component.idempotency_key) {
        headers["Idempotency-Key"] = component.idempotency_key;
      }

      const resp = await fetch(
        `${apiBase}/approvals/${component.approval_id}/${action}`,
        { method: "POST", headers }
      );
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({ detail: `HTTP ${resp.status}` }));
        setErrorMsg(err.detail ?? `Request failed (${resp.status})`);
        return;
      }

      const data = (await resp.json()) as ApprovalDecisionResponse;
      setStatus(data.approval.status);
      setResultMsg(data.message);
      if (data.ticket) {
        setTicketId(data.ticket.id);
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Network error");
    } finally {
      setBusy(false);
    }
  }

  const priority =
    typeof component.parameters.priority === "string"
      ? component.parameters.priority
      : "medium";
  const description =
    typeof component.parameters.description === "string"
      ? component.parameters.description
      : "";

  return (
    <div className="card card-approval">
      <div className="card-label">
        Approval Required — {component.tool_name} ({status})
      </div>
      <p style={{ margin: "0 0 0.4rem 0" }}>
        <strong>{component.summary}</strong> · Priority: <code>{priority}</code>
      </p>
      {description && <p className="snippet muted">{description}</p>}
      <p className="muted small">
        Approval ID: <code>{component.approval_id}</code>
      </p>

      {status === "PENDING" || status === "FAILED" ? (
        <div className="approval-actions">
          <button
            type="button"
            className="btn-primary"
            disabled={busy || !authToken}
            onClick={() => decide("confirm")}
          >
            {busy ? "Processing…" : "Approve"}
          </button>
          <button
            type="button"
            className="btn-secondary"
            disabled={busy || !authToken}
            onClick={() => decide("reject")}
          >
            Reject
          </button>
        </div>
      ) : null}

      {ticketId && (
        <p className="success-inline">
          Ticket created: <code>{ticketId}</code>
        </p>
      )}
      {resultMsg && !ticketId && <p className="muted small">{resultMsg}</p>}
      {errorMsg && <p className="error-inline">{errorMsg}</p>}
    </div>
  );
}

interface SDUIRendererProps {
  component: AnySDUIPayload;
  apiBase?: string;
  authToken?: string;
}

export function SDUIRenderer({ component, apiBase, authToken }: SDUIRendererProps) {
  if (!isKnownComponent(component)) {
    return (
      <div className="card card-fallback">
        <div className="card-label">Unsupported Component</div>
        <p className="muted">
          Received unknown SDUI component type: <code>{String(component.type)}</code>
        </p>
      </div>
    );
  }

  switch (component.type) {
    case "answer":
      return (
        <div className="card card-answer">
          <div className="card-label">Answer</div>
          <p className="answer-text">{component.delta}</p>
        </div>
      );

    case "citation_list":
      return (
        <CitationListView
          citations={component.citations}
          droppedIds={component.dropped_hallucinated_ids}
        />
      );

    case "abstain_notice":
      return (
        <div className="card card-abstain">
          <div className="card-label">Abstained</div>
          <p className="abstain-msg">{component.message}</p>
          <p className="muted small">{component.reason}</p>
        </div>
      );

    case "approval_card":
      return (
        <ApprovalCardView
          component={component}
          apiBase={apiBase}
          authToken={authToken}
        />
      );

    case "error":
      return (
        <div className="card card-error">
          <div className="card-label">Error ({component.code})</div>
          <p>{component.message}</p>
        </div>
      );
  }
}
