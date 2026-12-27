import { useState } from "react";
import type { AnySDUIPayload, CitationItem, SDUIComponent } from "../types/sdui";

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

interface SDUIRendererProps {
  component: AnySDUIPayload;
}

export function SDUIRenderer({ component }: SDUIRendererProps) {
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
        <div className="card card-approval">
          <div className="card-label">Approval Requested ({component.status})</div>
          <p>
            <strong>{component.tool_name}:</strong> {component.summary}
          </p>
          <p className="muted small">
            Approval ID: <code>{component.approval_id}</code> (Execution enabled in Phase 4)
          </p>
        </div>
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
