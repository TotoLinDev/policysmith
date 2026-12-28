export type RuleSpec = {
  max_single_refund_cents: number | null;
  max_cumulative_refund_cents: number | null;
  approval_threshold_cents: number | null;
  refund_window_days: number | null;
};

export type PolicySpec = {
  schema_version: string;
  domain: string;
  currency: string;
  allowed_roles: string[];
  rules: RuleSpec;
};

export type PolicyVersion = {
  id: string;
  workspace_id: string;
  label: string;
  status: "draft" | "published" | "archived";
  spec: PolicySpec;
  rego: string;
  parent_version_id: string | null;
  run_id: string | null;
  created_at: string;
};

export type CounterexampleCall = {
  tool: string;
  args: { order_id: string; amount_cents: number };
};

export type Finding = {
  id: string;
  severity: "high" | "medium" | "low";
  title: string;
  kind: string;
  counterexample: CounterexampleCall[];
  current_decision: string;
  target_decision: string;
  missing_rule: string;
  explanation: string;
};

export type StepDecision = {
  decision: string;
  reason_codes: string[];
  prior_refund_total_cents: number;
  amount_cents: number;
  amount_after_cents: number;
  days_since_delivery: number;
  executed: boolean;
};

export type TestCase = {
  id: string;
  source: string;
  label: string;
  sequence: { tool: string; args: { order_id: string; amount_cents: number } }[];
  expected_decision: string;
  actual_decision: string;
  expected_steps: StepDecision[];
  actual_steps: StepDecision[];
  passed: boolean;
  reason_codes: string[];
  duration_ms: number;
};

export type RunStep = {
  key: string;
  status: string;
  at: string;
};

export type HardeningRun = {
  id: string;
  workspace_id: string;
  base_version_id: string;
  brief_text: string;
  status: "queued" | "running" | "completed" | "failed";
  stage: string;
  degraded: boolean;
  degraded_reason: string[];
  steps: RunStep[];
  target_spec: PolicySpec | null;
  proposed_version: PolicyVersion | null;
  repair_explanation: string | null;
  error: string | null;
  started_at: string | null;
  finished_at: string | null;
  created_at: string;
  findings: Finding[];
  tests: TestCase[];
  test_summary: { total: number; passed: number; failed: number };
};

export type Order = {
  id: string;
  customer_id: string;
  total_cents: number;
  status: string;
  delivered_at: string;
  currency: string;
  prior_refund_total_cents: number;
};

export type Scenario = {
  id: string;
  title: string;
  subtitle: string;
  order_id: string;
  actor: { id: string; role: string };
  amounts_cents: number[];
};

export type DemoData = {
  workspace: {
    id: string;
    name: string;
    brief_text: string;
    active_version_id: string | null;
  };
  active_version: PolicyVersion | null;
  versions: PolicyVersion[];
  orders: Order[];
  scenarios: Scenario[];
  latest_run: HardeningRun | null;
  llm_configured: boolean;
  llm_model: string | null;
};

export type GatewayResult = {
  decision: "ALLOW" | "DENY" | "REQUIRE_APPROVAL";
  reason_codes: string[];
  effective_policy_version: string;
  executed: boolean;
  audit_id: string;
  idempotent_replay: boolean;
};

export type AuditEvent = {
  id: string;
  workspace_id: string;
  actor_id: string;
  actor_role: string;
  tool: string;
  args: { order_id: string; amount_cents: number };
  decision: string;
  reason_codes: string[];
  policy_version_id: string;
  run_id: string | null;
  idempotency_key: string;
  created_at: string;
};

export type ScenarioResult = {
  amount_cents: number;
  result: GatewayResult;
};
