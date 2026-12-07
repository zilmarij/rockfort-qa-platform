export type Role = "super_admin" | "org_admin" | "quality_manager" | "reviewer" | "support_agent";

export interface Me {
  id: string;
  email: string;
  full_name: string;
  role: Role;
  org_id: string | null;
  org_name: string | null;
  permissions: string[];
}

export interface Conversation {
  id: string;
  external_id: string | null;
  channel: "chat" | "email" | "phone";
  subject: string | null;
  customer_name: string | null;
  agent_id: string | null;
  agent_name: string | null;
  agent_ref: string | null;
  started_at: string | null;
  message_count: number;
  source_format: string;
  created_at: string;
}

export interface Message {
  id?: string;
  seq?: number;
  speaker_role?: string;
  role?: string;
  speaker_name?: string | null;
  name?: string | null;
  timestamp: string | null;
  text: string;
}

export interface CriterionResult {
  key: string;
  name: string;
  type: "content" | "conduct";
  weight: number;
  mandatory: boolean;
  pass_score: number;
  source: string | null;
  score: number;
  model_score?: number;
  normalised: number;
  passed: boolean;
  explanation: string;
  message_ids: string[];
  evidence_ids: string[];
  overridden?: boolean;
}

export interface Claim {
  message_id: string;
  claim: string;
  verdict: string;
  evidence_ids: string[];
  explanation: string;
  ai_verdict?: string;
  human_decision?: string | null;
}

export interface Evidence {
  id: string;
  chunk_id: string;
  document_id: string;
  title: string;
  section: string | null;
  text: string;
  cosine: number;
}

export interface Review {
  id: string;
  decision: "approved" | "corrected" | "rejected";
  criterion_overrides: { key: string; ai_score: number; human_score: number; reason: string }[];
  claim_decisions: { index: number; decision: string; ai_verdict: string; corrected_verdict: string | null; note: string | null }[];
  feedback: string | null;
  human_overall_score: number | null;
  human_passed: boolean | null;
  human_mandatory_failed: string[];
  human_criterion_results: CriterionResult[];
  human_claims: Claim[];
  created_at: string;
  reviewer_id: string | null;
  is_current: boolean;
}

export interface EvaluationSummary {
  id: string;
  conversation_id: string;
  config_id: string;
  purpose: string;
  provider: string;
  model: string;
  overall_score: number;
  passed: boolean;
  mandatory_failed: string[];
  policy_violation_count: number;
  injection_detected: boolean;
  needs_review: boolean;
  review_status: "pending" | "approved" | "corrected" | "rejected";
  tokens_in: number;
  tokens_out: number;
  cost_usd: number;
  latency_ms: number;
  created_at: string;
}

export interface EvaluationDetail extends EvaluationSummary {
  job_id: string | null;
  execution_id: string | null;
  prompt_version_id: string;
  criteria_version_id: string;
  criterion_results: CriterionResult[];
  claims: Claim[];
  evidence: Evidence[];
  adjustments: Record<string, any>[];
  injection_flags: { message_id: string; matches: string[] }[];
  summary: string | null;
  messages: { id: string; role: string; name: string | null; timestamp: string | null; text: string }[];
  current_review: Review | null;
}

export interface Job {
  id: string;
  conversation_id: string;
  config_id: string;
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled";
  attempts: number;
  max_attempts: number;
  last_error: string | null;
  evaluation_id: string | null;
  created_at: string;
}

export interface EvalConfig {
  id: string;
  name: string;
  description: string | null;
  provider: string;
  model: string;
  prompt_version_id: string;
  criteria_version_id: string;
  settings: Record<string, any>;
  pricing: { input_per_1m?: number; output_per_1m?: number };
  status: "candidate" | "active" | "retired";
  created_at: string;
}

export interface CriterionDef {
  key: string;
  name: string;
  description: string;
  type: "content" | "conduct";
  weight: number;
  pass_score: number;
  mandatory: boolean;
  channels: string[];
  rule: string | null;
  source: string | null;
}

export interface VersionBase {
  id: string;
  version: number;
  status: "draft" | "published";
  change_note: string | null;
  created_at: string;
  published_at: string | null;
}

export interface CriteriaVersion extends VersionBase {
  criteria_set_id: string;
  criteria: CriterionDef[];
  pass_threshold: number;
}

export interface PromptVersion extends VersionBase {
  template_id: string;
  system_prompt: string;
  user_template: string;
}

export interface VersionedParent<V> {
  id: string;
  name: string;
  description: string | null;
  latest_published_version: number | null;
  has_draft: boolean;
  versions: V[];
}
