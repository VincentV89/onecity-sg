// UI-side views of additive response fields (ADR-0008). Wire contracts come from ./contracts (generated).
import type { Answer, EffectiveConfig, ErrorBody, QueryEvidence, RunEvent } from "./contracts-ext";

export type { Answer, RunEvent };

export type Evidence = {
  source_id: string;
  uri: string;
  title: string;
  kind: string;
  excerpt: string;
  table_ids: string[];
  relationship_hints: { from: string; to: string; edge_type: string }[];
  observed_graph_ids: string[] | null;
};

export type RunView = {
  run_id: string;
  status: string;
  config: EffectiveConfig & {
    discovery: "glue_bm25" | "aws_context";
    budgets: Record<string, number>;
    model_settings: Record<string, unknown>;
    requested_at: string;
    execution_kind: string;
    corpus_digest: string;
    common_settings_hash: string;
    run_config_hash: string;
    context_id?: string | null;
  };
  queries: (QueryEvidence & {
    engine_verification_status: "verified" | "mismatch" | "unverified";
    selected_engine?: string | null;
    dialect?: string | null;
    row_count?: number | null;
    truncated?: boolean | null;
    error_code?: string | null;
    error_message?: string | null;
    metrics_null_reasons?: Record<string, string>;
  })[];
  answer: (Answer & { suggested_alternative?: string | null }) | null;
  accuracy: number | null;
  accuracy_status: "not_evaluated" | "pending_offline_scoring" | "scored";
  end_to_end_ms: number | null;
  error: (ErrorBody & { validation_errors?: string[] }) | null;
  question: string;
  gold_id: string | null;
  job_id: string | null;
  created_at: string;
  completed_at: string | null;
  discovery: { adapter: string; calls: Record<string, unknown>[]; evidence: Evidence[]; budget: Record<string, number> } | null;
  path_counters: Record<string, number>;
  timeline: Record<string, unknown>;
  fixture_mode: boolean;
};

export type Release = {
  release_id: string;
  frozen: boolean;
  months: string[];
  M0: string | null;
  M1: string;
  dataset_hash: string;
  glue_database: string;
  label: string;
  synthetic: boolean;
  frozen_at: string | null;
  context_status: string;
  mapping_coverage: Record<string, Record<string, { both: number; origin: number; destination: number; total_trips: number }>>;
  disabled_cases: { id: string; reason: string }[];
  tables: Record<string, { rows: number; bytes: number; partitions: string[]; columns: string[] }>;
  sources: { id: string; url: string | null; licence: string | null; retrieved_utc?: string; sha256: string | null; rows?: number; bytes?: number }[];
  coverage_gaps: string[];
  corpus_digest: string;
  baseline_index_digest: string | null;
};

export type Question = {
  id: string;
  question: string;
  template: string;
  suggested: boolean;
  requires_geo: boolean;
  status: "enabled" | "disabled";
  disabled_reason: string | null;
};

export type JobView = {
  job_id: string;
  status: string;
  run_ids: string[];
  kind: "compare" | "performance";
  execution?: string | null;
  seed?: number | null;
  order?: string[] | null;
  benchmark?: boolean | null;
  label?: string | null;
  created_at: string;
  summary?: Record<string, unknown> | null;
  error?: ErrorBody | null;
};

export type Health = {
  status: string;
  ready: boolean;
  fixture_mode: boolean;
  auth_mode: "cognito" | "dev";
  env: string;
  dependencies: Record<string, { status: "ok" | "degraded" | "unavailable"; reason?: string; [k: string]: unknown }>;
};
