/// <reference types="vite/client" />

export const SCHEMA_VERSION = "1.0" as const;

export interface AnswerComponent {
  schema_version: typeof SCHEMA_VERSION;
  type: "answer";
  delta: string;
  done: boolean;
}

export interface CitationItem {
  chunk_id: string;
  document_id: string;
  title: string;
  source_filename: string;
  snippet: string;
  score: number;
}

export interface CitationListComponent {
  schema_version: typeof SCHEMA_VERSION;
  type: "citation_list";
  citations: CitationItem[];
  dropped_hallucinated_ids: string[];
}

export interface AbstainNoticeComponent {
  schema_version: typeof SCHEMA_VERSION;
  type: "abstain_notice";
  message: string;
  reason: string;
  top_score: number | null;
  threshold: number;
}

export type ApprovalStatus =
  | "PENDING"
  | "APPROVED"
  | "REJECTED"
  | "EXECUTED"
  | "FAILED";

export interface ApprovalCardComponent {
  schema_version: typeof SCHEMA_VERSION;
  type: "approval_card";
  approval_id: string;
  tool_name: string;
  summary: string;
  idempotency_key: string;
  parameters: Record<string, unknown>;
  status: ApprovalStatus;
}

export interface ApprovalDecisionResponse {
  approval: {
    id: string;
    status: ApprovalStatus;
    idempotency_key: string;
  };
  ticket: {
    id: string;
    title: string;
    priority: string;
  } | null;
  idempotent_replay: boolean;
  message: string;
}

export interface ErrorComponent {
  schema_version: typeof SCHEMA_VERSION;
  type: "error";
  code: string;
  message: string;
}

export type SDUIComponent =
  | AnswerComponent
  | CitationListComponent
  | AbstainNoticeComponent
  | ApprovalCardComponent
  | ErrorComponent;

export interface UnknownSDUIComponent {
  schema_version?: string;
  type: string;
  [key: string]: unknown;
}

export type AnySDUIPayload = SDUIComponent | UnknownSDUIComponent;

export interface TokenResponse {
  access_token: string;
  token_type: string;
  workspace_id: string;
  roles: string[];
}
