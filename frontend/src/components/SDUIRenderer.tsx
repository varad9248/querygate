import { Fragment, useState, type ReactNode } from "react";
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

/**
 * Strip raw markdown markers (headings, bold, backticks) for clean snippet previews.
 */
function cleanSnippet(raw: string): string {
  return raw
    .replace(/(^|\s)#{1,6}\s+/g, "$1")
    .replace(/\*\*(.*?)\*\*/g, "$1")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/\s+/g, " ")
    .trim();
}

/**
 * Safely render inline code (`...`), bold (**...**), and [chunk_id] badges
 * as pure React elements (never raw HTML / dangerouslySetInnerHTML).
 */
function renderFormattedAnswer(
  text: string,
  citations: CitationItem[],
  onSelectCitation?: (chunkId: string) => void
): ReactNode[] {
  const indexById = new Map<string, number>();
  citations.forEach((c, idx) => indexById.set(c.chunk_id, idx + 1));

  // Match inline [uuid] or [uuid1, uuid2, ...] citations (and non-UUID tokens inside a mixed list),
  // `code`, **bold**, or *italic*
  const uuidAtom = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
  const idAtom = "[A-Za-z0-9][A-Za-z0-9_-]{3,}";
  const tokenRe = new RegExp(
    `\\[(${uuidAtom}(?:\\s*,\\s*${idAtom})*|${idAtom}(?:\\s*,\\s*${uuidAtom})+)\\]|` +
      "`([^`]+)`|\\*\\*([^*]+)\\*\\*|\\*([^*\n]+)\\*",
    "gi"
  );

  const nodes: ReactNode[] = [];
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  let keyCounter = 0;

  while ((match = tokenRe.exec(text)) !== null) {
    if (match.index > lastIndex) {
      nodes.push(text.slice(lastIndex, match.index));
    }

    const [, citationList, codeText, boldText, italicText] = match;
    if (citationList) {
      // Split comma-separated IDs inside one bracket; render each verified ID as [1][3] and drop invalid ones
      const parts = citationList.split(",").map((s) => s.trim()).filter(Boolean);
      for (const cid of parts) {
        const citNum = indexById.get(cid);
        if (citNum !== undefined) {
          nodes.push(
            <button
              key={`cit-${keyCounter++}`}
              type="button"
              className="inline-citation"
              title={`Jump to source [${citNum}]`}
              onClick={() => onSelectCitation?.(cid)}
            >
              [{citNum}]
            </button>
          );
        }
      }
    } else if (codeText !== undefined) {
      nodes.push(
        <code key={`code-${keyCounter++}`} className="inline-code">
          {codeText}
        </code>
      );
    } else if (boldText !== undefined) {
      nodes.push(<strong key={`bold-${keyCounter++}`}>{boldText}</strong>);
    } else if (italicText !== undefined) {
      nodes.push(<em key={`em-${keyCounter++}`}>{italicText}</em>);
    }

    lastIndex = tokenRe.lastIndex;
  }

  if (lastIndex < text.length) {
    nodes.push(text.slice(lastIndex));
  }

  // Collapse any double-space, space-before-punctuation, or stray Markdown asterisks
  return nodes.map((node, idx) => {
    if (typeof node === "string") {
      const cleaned = node
        .replace(/:\*/g, ":")
        .replace(/\*{1,2}/g, "")
        .replace(/\s+([.,;:!?])/g, "$1")
        .replace(/ {2,}/g, " ");
      return <Fragment key={`txt-${idx}`}>{cleaned}</Fragment>;
    }
    return node;
  });
}

interface CitationListProps {
  citations: CitationItem[];
  droppedIds: string[];
  expandedId?: string | null;
  onToggle?: (chunkId: string | null) => void;
}

function CitationListView({
  citations,
  droppedIds,
  expandedId: controlledExpanded,
  onToggle,
}: CitationListProps) {
  const [localExpanded, setLocalExpanded] = useState<string | null>(
    citations[0]?.chunk_id ?? null
  );
  const expandedId =
    controlledExpanded !== undefined ? controlledExpanded : localExpanded;

  function handleToggle(chunkId: string) {
    const next = expandedId === chunkId ? null : chunkId;
    if (onToggle) {
      onToggle(next);
    } else {
      setLocalExpanded(next);
    }
  }

  if (citations.length === 0) {
    return (
      <div className="card card-muted">
        <div className="card-label">Sources</div>
        <p className="muted">No verified inline citations returned.</p>
        {droppedIds.length > 0 && (
          <p className="muted small">
            {droppedIds.length} unverified reference(s) filtered out.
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
            <li
              key={item.chunk_id}
              id={`source-${item.chunk_id}`}
              className={`citation-item ${isOpen ? "open" : ""}`}
            >
              <button
                type="button"
                className="citation-toggle"
                onClick={() => handleToggle(item.chunk_id)}
              >
                <span className="citation-badge">[{idx + 1}]</span>
                <span className="citation-title">{item.title}</span>
                <span className="citation-meta">{item.source_filename}</span>
              </button>
              {isOpen && (
                <div className="citation-body">
                  <p className="snippet">{cleanSnippet(item.snippet)}</p>
                </div>
              )}
            </li>
          );
        })}
      </ul>
      {droppedIds.length > 0 && (
        <p className="muted small">
          {droppedIds.length} unverified reference(s) filtered out.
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
  citations?: CitationItem[];
  expandedCitationId?: string | null;
  onSelectCitation?: (chunkId: string | null) => void;
}

export function SDUIRenderer({
  component,
  apiBase,
  authToken,
  citations = [],
  expandedCitationId,
  onSelectCitation,
}: SDUIRendererProps) {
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
          <p className="answer-text">
            {renderFormattedAnswer(
              component.delta,
              citations,
              (id) => onSelectCitation?.(id)
            )}
          </p>
        </div>
      );

    case "citation_list":
      return (
        <CitationListView
          citations={component.citations}
          droppedIds={component.dropped_hallucinated_ids}
          expandedId={expandedCitationId}
          onToggle={onSelectCitation}
        />
      );

    case "abstain_notice":
      return (
        <div className="card card-abstain">
          <div className="card-label">Abstained</div>
          <p className="abstain-msg">{component.message}</p>
          <p className="muted small">
            Try rephrasing your question or asking about runbooks, policies, or incidents in your workspace.
          </p>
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
