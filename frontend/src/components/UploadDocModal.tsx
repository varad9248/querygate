import { FormEvent, useState } from "react";

interface UploadDocModalProps {
  open: boolean;
  onClose: () => void;
  apiBase: string;
  authToken: string;
  workspaceId: string;
}

const ALL_ROLES = ["public_employee", "engineer", "admin"] as const;

type JobUiState =
  | { kind: "idle" }
  | { kind: "uploading" }
  | { kind: "queued"; jobId: string }
  | { kind: "indexed"; chunks: number; docId: string }
  | { kind: "duplicate"; docId: string }
  | { kind: "failed"; message: string };

export function UploadDocModal({
  open,
  onClose,
  apiBase,
  authToken,
  workspaceId,
}: UploadDocModalProps) {
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [selectedRoles, setSelectedRoles] = useState<string[]>([
    "engineer",
    "admin",
  ]);
  const [state, setState] = useState<JobUiState>({ kind: "idle" });

  if (!open) return null;

  function toggleRole(role: string) {
    setSelectedRoles((prev) =>
      prev.includes(role) ? prev.filter((r) => r !== role) : [...prev, role]
    );
  }

  async function pollJob(jobId: string) {
    const headers = { Authorization: `Bearer ${authToken}` };
    for (let attempt = 0; attempt < 30; attempt++) {
      await new Promise((r) => setTimeout(r, 1000));
      const resp = await fetch(`${apiBase}/documents/jobs/${jobId}`, { headers });
      if (!resp.ok) continue;
      const data = await resp.json();
      if (data.status === "completed") {
        if (data.deduplicated) {
          setState({ kind: "duplicate", docId: data.document_id ?? "" });
        } else {
          setState({
            kind: "indexed",
            chunks: data.chunks_created ?? 0,
            docId: data.document_id ?? "",
          });
        }
        return;
      }
      if (data.status === "failed") {
        setState({ kind: "failed", message: data.error ?? "Ingestion failed" });
        return;
      }
    }
    setState({
      kind: "failed",
      message: "Timed out waiting for worker (is app.workers.ingestion_worker running?)",
    });
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!file || selectedRoles.length === 0) return;

    setState({ kind: "uploading" });
    const form = new FormData();
    form.append("file", file);
    if (title.trim()) form.append("title", title.trim());
    form.append("allowed_roles", selectedRoles.join(","));

    try {
      const resp = await fetch(`${apiBase}/documents/ingest`, {
        method: "POST",
        headers: { Authorization: `Bearer ${authToken}` },
        body: form,
      });
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({ detail: `HTTP ${resp.status}` }));
        setState({ kind: "failed", message: err.detail ?? "Upload failed" });
        return;
      }
      const data = await resp.json();
      setState({ kind: "queued", jobId: data.job_id });
      await pollJob(data.job_id);
    } catch (err) {
      setState({
        kind: "failed",
        message: err instanceof Error ? err.message : "Network error",
      });
    }
  }

  return (
    <div className="overlay overlay-center" onClick={onClose}>
      <div className="modal card" onClick={(e) => e.stopPropagation()}>
        <div className="drawer-header">
          <div>
            <h2>Upload Document</h2>
            <span className="muted small">Target workspace: {workspaceId}</span>
          </div>
          <button type="button" className="btn-secondary btn-sm" onClick={onClose}>
            Close
          </button>
        </div>

        <form className="form" onSubmit={handleSubmit}>
          <label>
            File (.md or .txt)
            <input
              type="file"
              accept=".md,.txt,text/markdown,text/plain"
              onChange={(e) => setFile(e.target.files?.[0] ?? null)}
              required
            />
          </label>
          <label>
            Title (optional)
            <input
              type="text"
              placeholder="e.g. Incident Runbook Addendum"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
            />
          </label>
          <fieldset className="role-fieldset">
            <legend>Allowed Roles</legend>
            {ALL_ROLES.map((role) => (
              <label key={role} className="role-check">
                <input
                  type="checkbox"
                  checked={selectedRoles.includes(role)}
                  onChange={() => toggleRole(role)}
                />
                <span>{role}</span>
              </label>
            ))}
          </fieldset>

          <button
            type="submit"
            className="btn-primary"
            disabled={
              !file ||
              selectedRoles.length === 0 ||
              state.kind === "uploading" ||
              state.kind === "queued"
            }
          >
            {state.kind === "uploading"
              ? "Uploading…"
              : state.kind === "queued"
                ? "Indexing…"
                : "Upload & Index"}
          </button>
        </form>

        {state.kind === "queued" && (
          <div className="toast toast-info">
            Queued in Redis — waiting for worker (job {state.jobId.slice(0, 8)})…
          </div>
        )}
        {state.kind === "indexed" && (
          <div className="toast toast-success">
            <strong>INDEXED</strong> — {state.chunks} chunk(s) embedded and workspace cache cleared.
          </div>
        )}
        {state.kind === "duplicate" && (
          <div className="toast toast-warn">
            <strong>DUPLICATE</strong> — Exact content hash already exists; zero duplicates created.
          </div>
        )}
        {state.kind === "failed" && (
          <div className="toast toast-error">
            <strong>FAILED</strong> — {state.message}
          </div>
        )}
      </div>
    </div>
  );
}
