import { useEffect, useState } from "react";

interface MetricsSummary {
  workspace_id: string;
  total_queries: number;
  abstained_queries: number;
  abstention_rate: number;
  cache_hits: number;
  cache_hit_rate: number;
  avg_total_ms: number;
  p95_total_ms: number;
  avg_ttft_ms: number | null;
  total_tokens_in: number;
  total_tokens_out: number;
  total_estimated_cost_usd: number;
}

interface TicketRow {
  id: string;
  title: string;
  priority: string;
  created_at: string;
}

interface AuditLogRow {
  id: string;
  action: string;
  resource_id: string;
  metadata: Record<string, unknown>;
  created_at: string;
}

interface OpsAuditDrawerProps {
  open: boolean;
  onClose: () => void;
  apiBase: string;
  authToken: string;
}

function auditBadgeClass(action: string): string {
  if (action === "APPROVAL_DENIED_RBAC") return "badge badge-red";
  if (action === "TICKET_CREATED") return "badge badge-green";
  if (action === "APPROVAL_PROPOSED") return "badge badge-blue";
  if (action === "APPROVAL_REJECTED") return "badge badge-amber";
  return "badge";
}

export function OpsAuditDrawer({
  open,
  onClose,
  apiBase,
  authToken,
}: OpsAuditDrawerProps) {
  const [metrics, setMetrics] = useState<MetricsSummary | null>(null);
  const [tickets, setTickets] = useState<TicketRow[]>([]);
  const [logs, setLogs] = useState<AuditLogRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function refresh() {
    setLoading(true);
    setError(null);
    const headers = { Authorization: `Bearer ${authToken}` };
    try {
      const [mResp, tResp, aResp] = await Promise.all([
        fetch(`${apiBase}/metrics/queries?limit=10`, { headers }),
        fetch(`${apiBase}/tickets`, { headers }),
        fetch(`${apiBase}/audit-logs`, { headers }),
      ]);
      if (!mResp.ok || !tResp.ok || !aResp.ok) {
        throw new Error("Failed to fetch Ops & Audit data");
      }
      setMetrics((await mResp.json()) as MetricsSummary);
      setTickets((await tResp.json()) as TicketRow[]);
      setLogs((await aResp.json()) as AuditLogRow[]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    if (open) {
      void refresh();
    }
  }, [open]);

  if (!open) return null;

  return (
    <div className="overlay" onClick={onClose}>
      <aside className="drawer" onClick={(e) => e.stopPropagation()}>
        <div className="drawer-header">
          <div>
            <h2>Ops &amp; Audit</h2>
            <span className="muted small">Workspace telemetry, tickets &amp; audit trail</span>
          </div>
          <div className="drawer-header-actions">
            <button type="button" className="btn-link" onClick={refresh} disabled={loading}>
              {loading ? "Loading…" : "Refresh"}
            </button>
            <button type="button" className="btn-secondary btn-sm" onClick={onClose}>
              Close
            </button>
          </div>
        </div>

        {error && <p className="error-inline">{error}</p>}

        {metrics && (
          <section className="drawer-section">
            <div className="card-label">Query Metrics ({metrics.workspace_id})</div>
            <p className="muted small">
              Non-admin accounts see aggregate metrics and their own tickets/audit entries only.
            </p>
            <div className="metric-grid">
              <div className="metric-card">
                <span className="metric-val">{metrics.total_queries}</span>
                <span className="metric-lbl">Total Queries</span>
              </div>
              <div className="metric-card">
                <span className="metric-val">{metrics.avg_total_ms.toFixed(0)} ms</span>
                <span className="metric-lbl">Avg Latency</span>
              </div>
              <div className="metric-card">
                <span className="metric-val">{metrics.p95_total_ms.toFixed(0)} ms</span>
                <span className="metric-lbl">P95 Latency</span>
              </div>
              <div className="metric-card">
                <span className="metric-val">
                  {metrics.avg_ttft_ms !== null ? `${metrics.avg_ttft_ms.toFixed(0)} ms` : "—"}
                </span>
                <span className="metric-lbl">Avg TTFT</span>
              </div>
              <div className="metric-card">
                <span className="metric-val">{(metrics.abstention_rate * 100).toFixed(1)}%</span>
                <span className="metric-lbl">Abstention Rate</span>
              </div>
              <div className="metric-card">
                <span className="metric-val">{(metrics.cache_hit_rate * 100).toFixed(1)}%</span>
                <span className="metric-lbl">Cache Hit Rate</span>
              </div>
              <div className="metric-card">
                <span className="metric-val">
                  {metrics.total_tokens_in + metrics.total_tokens_out}
                </span>
                <span className="metric-lbl">Total Tokens</span>
              </div>
              <div className="metric-card">
                <span className="metric-val">
                  ${metrics.total_estimated_cost_usd.toFixed(5)}
                </span>
                <span className="metric-lbl">Est. Cost (USD)</span>
              </div>
            </div>
          </section>
        )}

        <section className="drawer-section">
          <div className="card-label">Created Tickets ({tickets.length})</div>
          {tickets.length === 0 ? (
            <p className="muted small">No approved tickets yet.</p>
          ) : (
            <ul className="compact-list">
              {tickets.map((t) => (
                <li key={t.id} className="compact-item">
                  <div className="compact-top">
                    <strong>{t.title}</strong>
                    <span className="badge">{t.priority}</span>
                  </div>
                  <span className="muted small">
                    {new Date(t.created_at).toLocaleString()} · {t.id.slice(0, 8)}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="drawer-section">
          <div className="card-label">Audit Trail ({logs.length})</div>
          {logs.length === 0 ? (
            <p className="muted small">No audit entries yet.</p>
          ) : (
            <ul className="compact-list">
              {logs.map((entry) => (
                <li key={entry.id} className="compact-item">
                  <div className="compact-top">
                    <span className={auditBadgeClass(entry.action)}>{entry.action}</span>
                    <span className="muted small">
                      {new Date(entry.created_at).toLocaleTimeString()}
                    </span>
                  </div>
                  <span className="muted small">resource: {entry.resource_id.slice(0, 12)}</span>
                </li>
              ))}
            </ul>
          )}
        </section>
      </aside>
    </div>
  );
}
