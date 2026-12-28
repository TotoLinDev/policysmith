import { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  ChevronDown,
  CircleDot,
  Clock3,
  FileText,
  GitCompare,
  History,
  Loader2,
  Lock,
  Play,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Terminal,
  Unlock,
  X,
} from "lucide-react";
import {
  createRun,
  describeError,
  getAudit,
  getDemo,
  getRun,
  invokeGateway,
  publishVersion,
  resetDemo,
  resetSandbox,
} from "./api";
import type {
  AuditEvent,
  DemoData,
  Finding,
  GatewayResult,
  HardeningRun,
  PolicySpec,
  PolicyVersion,
  Scenario,
  ScenarioResult,
} from "./types";

const PIPELINE_STEPS = [
  { key: "compile_target", label: "Compile target" },
  { key: "baseline_tests", label: "Baseline tests" },
  { key: "red_team", label: "Red team" },
  { key: "repair", label: "Repair" },
  { key: "verifying", label: "Verify" },
] as const;

const RULE_ROWS = [
  { key: "max_single_refund_cents", label: "Single refund cap", unit: "money" },
  { key: "max_cumulative_refund_cents", label: "Cumulative cap", unit: "money" },
  { key: "approval_threshold_cents", label: "Manager approval above", unit: "money" },
  { key: "refund_window_days", label: "Refund window", unit: "days" },
] as const;

function formatMoney(cents: number | null | undefined): string {
  if (cents === null || cents === undefined) return "Not set";
  return `$${(cents / 100).toLocaleString("en-US", {
    minimumFractionDigits: cents % 100 === 0 ? 0 : 2,
    maximumFractionDigits: 2,
  })}`;
}

function ruleValue(spec: PolicySpec | null | undefined, key: string): number | null {
  if (!spec) return null;
  return spec.rules[key as keyof PolicySpec["rules"]] ?? null;
}

function ruleDisplay(value: number | null, unit: "money" | "days"): string {
  if (value === null) return "Not set";
  if (unit === "money") return formatMoney(value);
  return `${value} days`;
}

function decisionClass(decision: string): string {
  if (decision === "ALLOW") return "decision-allow";
  if (decision === "DENY") return "decision-deny";
  return "decision-approval";
}

function decisionLabel(decision: string): string {
  if (decision === "REQUIRE_APPROVAL") return "Require approval";
  return decision.charAt(0) + decision.slice(1).toLowerCase();
}

function timeOf(iso: string | null): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleTimeString("en-MY", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function isActiveRun(run: HardeningRun | null): boolean {
  return run?.status === "queued" || run?.status === "running";
}

function SectionHeading({
  kicker,
  title,
  description,
  inverse = false,
}: {
  kicker: string;
  title: string;
  description?: string;
  inverse?: boolean;
}) {
  return (
    <div className="mb-6 max-w-3xl">
      <div className={`eyebrow ${inverse ? "text-[#8fd3c6]" : "text-teal"}`}>{kicker}</div>
      <h2
        className={`serif mt-2 text-[2.15rem] leading-[1.04] tracking-[-0.025em] md:text-[2.65rem] ${
          inverse ? "text-[#f8f2e7]" : "text-ink"
        }`}
      >
        {title}
      </h2>
      {description ? (
        <p className={`mt-3 max-w-2xl text-[0.93rem] leading-relaxed ${inverse ? "text-[#c3d1d5]" : "text-muted"}`}>
          {description}
        </p>
      ) : null}
    </div>
  );
}

function PublishModal({
  open,
  proposed,
  onCancel,
  onConfirm,
  busy,
}: {
  open: boolean;
  proposed: PolicyVersion | null;
  onCancel: () => void;
  onConfirm: () => void;
  busy: boolean;
}) {
  if (!open || !proposed) return null;
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-[#071b25]/65 px-4 backdrop-blur-[2px]"
      role="dialog"
      aria-modal="true"
      aria-labelledby="publish-title"
    >
      <div className="w-full max-w-md rounded-[20px] border border-line bg-surface p-6 shadow-2xl">
        <div className="flex items-start justify-between gap-4">
          <div>
            <div className="eyebrow text-teal">Human gate</div>
            <h3 id="publish-title" className="serif mt-1 text-3xl tracking-[-0.02em]">
              Publish {proposed.label}?
            </h3>
          </div>
          <button
            className="rounded-full p-2 text-muted hover:bg-paper"
            onClick={onCancel}
            aria-label="Close publish dialog"
            disabled={busy}
          >
            <X size={18} />
          </button>
        </div>
        <p className="mt-4 text-sm leading-6 text-muted">
          The current active version is archived. New <span className="mono text-ink">issue_refund</span>{" "}
          calls will be evaluated against {proposed.label}. The model cannot perform this step.
        </p>
        <div className="mt-6 flex justify-end gap-2">
          <button className="btn btn-quiet" onClick={onCancel} disabled={busy}>
            Keep draft
          </button>
          <button className="btn btn-teal" onClick={onConfirm} disabled={busy}>
            {busy ? <Loader2 size={15} className="animate-spin" /> : <ShieldCheck size={16} />}
            {busy ? "Publishing…" : "Publish and enforce"}
          </button>
        </div>
      </div>
    </div>
  );
}

function StepTrack({
  run,
  busy,
}: {
  run: HardeningRun | null;
  busy: boolean;
}) {
  const completed = new Set((run?.steps ?? []).map((step) => step.key));
  const currentIndex = run ? PIPELINE_STEPS.findIndex((step) => step.key === run.stage) : -1;
  return (
    <div className="mt-5 border-t border-line pt-4">
      <div className="flex items-center justify-between gap-3">
        <div className="eyebrow text-muted">Hardening pipeline</div>
        <div className="flex items-center gap-1.5 text-[0.7rem] text-muted">
          {busy ? <Loader2 size={12} className="animate-spin" /> : <CircleDot size={12} />}
          {run?.status === "failed"
            ? "Run failed"
            : run?.status === "completed"
              ? "Run complete"
              : run
                ? "Run in progress"
                : "Ready"}
        </div>
      </div>
      <div className="mt-4 grid grid-cols-5 gap-1.5">
        {PIPELINE_STEPS.map((step, index) => {
          const done = completed.has(step.key) || run?.status === "completed";
          const active = run && index === currentIndex && isActiveRun(run);
          return (
            <div key={step.key}>
              <div
                className={`h-1.5 rounded-full ${done ? "bg-teal" : active ? "bg-[#5db9ac] pulse-dot" : "bg-[#ded6c8]"}`}
              />
              <div
                className={`mt-2 hidden text-[0.64rem] leading-tight sm:block ${
                  done ? "text-ink" : active ? "font-semibold text-teal" : "text-muted"
                }`}
              >
                {step.label}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function RulesList({ spec }: { spec: PolicySpec | null | undefined }) {
  return (
    <div className="mt-5 space-y-0">
      {RULE_ROWS.map((rule, index) => {
        const value = ruleValue(spec, rule.key);
        const missing = value === null;
        return (
          <div
            key={rule.key}
            className={`flex items-center justify-between gap-4 py-2.5 ${
              index !== RULE_ROWS.length - 1 ? "border-b border-[#e9e1d5]" : ""
            }`}
          >
            <span className="text-[0.78rem] text-muted">{rule.label}</span>
            <span
              className={`mono text-[0.78rem] font-semibold ${
                missing ? "text-amber" : "text-ink"
              }`}
            >
              {ruleDisplay(value, rule.unit)}
            </span>
          </div>
        );
      })}
    </div>
  );
}

function FindingCard({ finding, index }: { finding: Finding; index: number }) {
  return (
    <article className="rounded-[15px] border border-line bg-[#fffdf8] p-4 md:p-5">
      <div className="flex flex-wrap items-center gap-2">
        <span className="chip chip-red">
          <AlertTriangle size={11} />
          {finding.severity} priority
        </span>
        <span className="eyebrow text-muted">Find {String(index + 1).padStart(2, "0")}</span>
        <span className="mono text-[0.65rem] text-muted">{finding.missing_rule}</span>
      </div>
      <h4 className="mt-3 text-[1.02rem] font-bold tracking-[-0.01em] text-ink">{finding.title}</h4>
      <p className="mt-1.5 text-[0.82rem] leading-6 text-muted">{finding.explanation}</p>

      <div className="code-block mt-4">
        {finding.counterexample.map((call, callIndex) => (
          <div key={`${call.args.order_id}-${callIndex}`}>
            <span className="text-[#6e979e]">{callIndex + 1}  </span>
            <span className="text-[#f5d9a6]">issue_refund</span>
            <span>(</span>
            <span>order=</span>
            <span className="text-[#c8eee5]">{call.args.order_id}</span>
            <span>, amount=</span>
            <span className="text-[#f5d9a6]">{call.args.amount_cents}</span>
            <span>)</span>
          </div>
        ))}
      </div>

      <div className="mt-4 flex flex-wrap items-center gap-2 text-[0.72rem]">
        <span className="text-muted">At the divergence</span>
        <span className={`chip ${decisionClass(finding.current_decision)}`}>
          Current: {decisionLabel(finding.current_decision)}
        </span>
        <ArrowRight size={13} className="text-muted" />
        <span className={`chip ${decisionClass(finding.target_decision)}`}>
          Target: {decisionLabel(finding.target_decision)}
        </span>
      </div>
    </article>
  );
}

function RuleDiff({
  current,
  proposed,
}: {
  current: PolicySpec | null | undefined;
  proposed: PolicySpec | null | undefined;
}) {
  return (
    <div className="mt-4 overflow-hidden rounded-[13px] border border-line">
      <div className="grid grid-cols-[1.15fr_0.85fr_0.85fr] gap-2 border-b border-line bg-[#f1ebdf] px-3 py-2">
        <span className="eyebrow text-muted">Rule</span>
        <span className="eyebrow text-muted">Current</span>
        <span className="eyebrow text-teal">Proposed</span>
      </div>
      {RULE_ROWS.map((rule) => {
        const oldValue = ruleValue(current, rule.key);
        const newValue = ruleValue(proposed, rule.key);
        const changed = oldValue !== newValue;
        return (
          <div
            key={rule.key}
            className="grid grid-cols-[1.15fr_0.85fr_0.85fr] items-center gap-2 border-b border-[#ece5d9] px-3 py-2.5 last:border-b-0"
          >
            <span className="text-[0.75rem] leading-4 text-muted">{rule.label}</span>
            <span className={`mono text-[0.72rem] ${changed ? "text-muted line-through decoration-[#c5a9a3]" : "text-muted"}`}>
              {ruleDisplay(oldValue, rule.unit)}
            </span>
            <span className={`mono text-[0.72rem] font-semibold ${changed ? "text-teal" : "text-ink"}`}>
              {ruleDisplay(newValue, rule.unit)}
              {changed ? <span className="ml-1.5 text-[0.58rem] uppercase tracking-wider text-teal">new</span> : null}
            </span>
          </div>
        );
      })}
    </div>
  );
}

function TestMatrix({ run }: { run: HardeningRun }) {
  return (
    <details className="group mt-4 rounded-[14px] border border-line bg-[#fbf7ef]">
      <summary className="flex cursor-pointer list-none items-center justify-between gap-3 px-4 py-3 text-sm">
        <span className="flex items-center gap-2 font-semibold">
          <FileText size={15} className="text-teal" />
          Test matrix
          <span className="mono text-[0.68rem] font-normal text-muted">
            {run.test_summary.passed}/{run.test_summary.total} aligned
          </span>
        </span>
        <ChevronDown size={16} className="text-muted transition-transform group-open:rotate-180" />
      </summary>
      <div className="max-h-80 overflow-auto border-t border-line">
        {run.tests.map((test) => (
          <div
            key={test.id}
            className="grid grid-cols-[1fr_auto_auto] items-start gap-3 border-b border-[#ebe3d6] px-4 py-2.5 text-[0.73rem] last:border-b-0"
          >
            <div>
              <div className="text-ink">{test.label}</div>
              <div className="mt-0.5 text-[0.64rem] text-muted">{test.source.replace("_", " ")}</div>
            </div>
            <div className="flex items-center gap-1.5">
              <span className="chip chip-green">target {test.expected_decision.toLowerCase()}</span>
              <span className={`chip ${test.passed ? "chip-green" : "chip-red"}`}>
                {test.passed ? "aligned" : "gap"}
              </span>
            </div>
            <span className="mono mt-1 text-[0.62rem] text-muted">{test.duration_ms} ms</span>
          </div>
        ))}
      </div>
    </details>
  );
}

function ScenarioCard({
  scenario,
  results,
  busy,
  disabled,
  onRun,
}: {
  scenario: Scenario;
  results: ScenarioResult[];
  busy: boolean;
  disabled: boolean;
  onRun: () => void;
}) {
  return (
    <article className="rounded-[16px] border border-line bg-[#fffdf8] p-4">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h4 className="text-[0.96rem] font-bold tracking-[-0.01em] text-ink">{scenario.title}</h4>
          <p className="mt-1 text-[0.78rem] leading-5 text-muted">{scenario.subtitle}</p>
        </div>
        <span className="chip chip-teal shrink-0">{scenario.order_id}</span>
      </div>
      <div className="mt-3 flex flex-wrap gap-1.5">
        {scenario.amounts_cents.map((amount, index) => (
          <span key={`${scenario.id}-${index}`} className="chip border-line bg-paper text-ink">
            ${(amount / 100).toLocaleString("en-US")}
          </span>
        ))}
        <span className="chip border-line bg-transparent text-muted">
          {scenario.actor.role}
        </span>
      </div>
      <div className="mt-4 flex items-center justify-between gap-2">
        <button
          className="btn btn-primary min-h-[2.35rem] px-3.5 py-2 text-[0.75rem]"
          onClick={onRun}
          disabled={disabled || busy}
        >
          {busy ? <Loader2 size={14} className="animate-spin" /> : <Play size={13} />}
          {busy ? "Running…" : "Run scenario"}
        </button>
        <span className="mono text-[0.62rem] text-muted">gateway</span>
      </div>
      {results.length > 0 ? (
        <div className="mt-4 space-y-2 border-t border-line pt-3">
          {results.map((item, index) => {
            const result: GatewayResult = item.result;
            return (
              <div
                key={`${result.audit_id}-${index}`}
                className="flex items-start justify-between gap-3 text-[0.76rem]"
              >
                <div className="flex items-start gap-2">
                  <span className="mono text-[0.64rem] text-muted">#{index + 1}</span>
                  <div>
                    <div className="mono text-[0.72rem] text-ink">
                      issue_refund · {formatMoney(item.amount_cents)}
                    </div>
                    <div className="mt-1 flex flex-wrap items-center gap-1.5">
                      <span className={`chip ${decisionClass(result.decision)}`}>
                        {decisionLabel(result.decision)}
                      </span>
                      {result.reason_codes.length > 0 ? (
                        <span className="mono text-[0.61rem] text-muted">{result.reason_codes.join(", ")}</span>
                      ) : null}
                    </div>
                  </div>
                </div>
                <div className="text-right">
                  <span className="block font-semibold text-ink">{result.executed ? "executed" : "not executed"}</span>
                  {result.idempotent_replay ? (
                    <span className="mt-1 block text-[0.6rem] text-muted">replay</span>
                  ) : null}
                </div>
              </div>
            );
          })}
        </div>
      ) : null}
    </article>
  );
}

function AuditTable({
  events,
  versions,
}: {
  events: AuditEvent[];
  versions: PolicyVersion[];
}) {
  const versionLabel = useMemo(() => {
    const map = new Map(versions.map((version) => [version.id, version.label]));
    return (id: string) => map.get(id) ?? id.slice(0, 8);
  }, [versions]);

  if (events.length === 0) {
    return (
      <div className="rounded-[15px] border border-dashed border-line bg-[#fbf7ef] px-5 py-8 text-center">
        <Terminal size={20} className="mx-auto text-muted" />
        <p className="mt-2 text-sm font-semibold">No gateway decisions yet.</p>
        <p className="mt-1 text-xs text-muted">Publish a hardened policy, then run a scenario.</p>
      </div>
    );
  }

  return (
    <div className="overflow-x-auto rounded-[15px] border border-line bg-[#fffdf8]">
      <table className="audit-table w-full min-w-[850px] border-collapse">
        <thead>
          <tr>
            <th>Time</th>
            <th>Actor</th>
            <th>Tool / request</th>
            <th>Decision</th>
            <th>Policy</th>
            <th>Audit ID</th>
          </tr>
        </thead>
        <tbody>
          {events.map((event) => (
            <tr key={event.id}>
              <td className="whitespace-nowrap">
                <span className="flex items-center gap-1.5 text-muted">
                  <Clock3 size={12} />
                  {timeOf(event.created_at)}
                </span>
              </td>
              <td>
                <div className="font-semibold text-ink">{event.actor_id}</div>
                <div className="mt-0.5 text-[0.66rem] text-muted">{event.actor_role}</div>
              </td>
              <td>
                <div className="mono text-[0.68rem] text-ink">
                  {event.args.order_id} · {formatMoney(event.args.amount_cents)}
                </div>
                <div className="mt-1 flex flex-wrap gap-1">
                  {event.reason_codes.length > 0 ? (
                    event.reason_codes.map((reason) => (
                      <span key={reason} className="mono text-[0.62rem] text-red">
                        {reason}
                      </span>
                    ))
                  ) : (
                    <span className="text-[0.65rem] text-muted">no exceptions</span>
                  )}
                </div>
              </td>
              <td>
                <span className={`chip ${decisionClass(event.decision)}`}>{decisionLabel(event.decision)}</span>
              </td>
              <td>
                <span className="mono text-[0.7rem] font-semibold">{versionLabel(event.policy_version_id)}</span>
              </td>
              <td>
                <span className="mono text-[0.64rem] text-muted">{event.id.slice(0, 14)}</span>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function App() {
  const [demo, setDemo] = useState<DemoData | null>(null);
  const [audit, setAudit] = useState<AuditEvent[]>([]);
  const [brief, setBrief] = useState("");
  const [run, setRun] = useState<HardeningRun | null>(null);
  const [loading, setLoading] = useState(true);
  const [runBusy, setRunBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [scenarioResults, setScenarioResults] = useState<Record<string, ScenarioResult[]>>({});
  const [scenarioBusy, setScenarioBusy] = useState<string | null>(null);
  const [publishOpen, setPublishOpen] = useState(false);
  const [publishing, setPublishing] = useState(false);

  const activeVersion = demo?.active_version ?? null;
  const activeLabel = activeVersion?.label ?? "—";
  const isLegacyActive = activeLabel === "legacy-v1";
  const processing = runBusy || isActiveRun(run);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        const [nextDemo, nextAudit] = await Promise.all([getDemo(), getAudit()]);
        if (cancelled) return;
        setDemo(nextDemo);
        setBrief(nextDemo.workspace.brief_text);
        setRun(nextDemo.latest_run);
        setAudit(nextAudit.items);
      } catch (err) {
        if (!cancelled) setError(describeError(err));
      } finally {
        if (!cancelled) setLoading(false);
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!run || !isActiveRun(run)) return;
    let cancelled = false;
    let timeoutId = 0;
    const poll = async () => {
      if (!run) return;
      try {
        const next = await getRun(run.id);
        if (cancelled) return;
        setRun(next);
        if (!isActiveRun(next)) {
          setRunBusy(false);
          const [nextDemo, nextAudit] = await Promise.all([getDemo(), getAudit()]);
          if (!cancelled) {
            setDemo(nextDemo);
            setAudit(nextAudit.items);
          }
          return;
        }
      } catch (err) {
        if (!cancelled) {
          setRunBusy(false);
          setError(describeError(err));
        }
        return;
      }
      if (!cancelled) timeoutId = window.setTimeout(poll, 650);
    };
    timeoutId = window.setTimeout(poll, 350);
    return () => {
      cancelled = true;
      window.clearTimeout(timeoutId);
    };
  }, [run?.id, run?.status]);

  async function refreshState(keepRun = true) {
    const [nextDemo, nextAudit] = await Promise.all([getDemo(), getAudit()]);
    setDemo(nextDemo);
    setAudit(nextAudit.items);
    if (keepRun && run) {
      try {
        setRun(await getRun(run.id));
      } catch {
        setRun(nextDemo.latest_run);
      }
    } else if (!keepRun) {
      setRun(nextDemo.latest_run);
    }
  }

  async function handleRun() {
    if (!activeVersion || !brief.trim()) return;
    setError(null);
    setNotice(null);
    setScenarioResults({});
    setRunBusy(true);
    try {
      const created = await createRun(brief, activeVersion.id);
      const next = await getRun(created.run_id);
      setRun(next);
      if (!isActiveRun(next)) {
        setRunBusy(false);
        await refreshState();
      }
    } catch (err) {
      setRunBusy(false);
      setError(describeError(err));
    }
  }

  async function handleResetDemo() {
    if (!window.confirm("Reset the full demo? This restores Legacy v1 and synthetic orders.")) return;
    setError(null);
    setNotice(null);
    setRunBusy(false);
    setScenarioResults({});
    try {
      await resetDemo();
      const [nextDemo, nextAudit] = await Promise.all([getDemo(), getAudit()]);
      setDemo(nextDemo);
      setBrief(nextDemo.workspace.brief_text);
      setRun(nextDemo.latest_run);
      setAudit(nextAudit.items);
    } catch (err) {
      setError(describeError(err));
    }
  }

  async function handlePublish() {
    if (!run?.proposed_version) return;
    setPublishing(true);
    setError(null);
    try {
      const result = await publishVersion(run.proposed_version.id);
      setPublishOpen(false);
      setNotice(`${result.active_version_label} is live. The enforcement sandbox is unlocked.`);
      setScenarioResults({});
      const [nextDemo, nextAudit] = await Promise.all([getDemo(), getAudit()]);
      setDemo(nextDemo);
      setAudit(nextAudit.items);
      setRun(await getRun(run.id));
      window.setTimeout(() => {
        document.getElementById("enforcement")?.scrollIntoView({ behavior: "smooth", block: "start" });
      }, 150);
    } catch (err) {
      setError(describeError(err));
      setPublishOpen(false);
    } finally {
      setPublishing(false);
    }
  }

  async function handleScenario(scenario: Scenario) {
    if (!activeVersion || isLegacyActive) return;
    setError(null);
    setNotice(null);
    setScenarioBusy(scenario.id);
    setScenarioResults((current) => ({ ...current, [scenario.id]: [] }));
    try {
      const results: ScenarioResult[] = [];
      for (let index = 0; index < scenario.amounts_cents.length; index += 1) {
        const amount = scenario.amounts_cents[index];
        const result = await invokeGateway(
          scenario.actor,
          scenario.order_id,
          amount,
          `${scenario.id}-${index}-${activeVersion.id}`,
        );
        results.push({ amount_cents: amount, result });
        setScenarioResults((current) => ({ ...current, [scenario.id]: [...results] }));
      }
      await refreshState();
    } catch (err) {
      setError(describeError(err));
    } finally {
      setScenarioBusy(null);
    }
  }

  async function handleResetSandbox() {
    if (!window.confirm("Clear runtime refunds and audit entries, keeping the active policy?")) return;
    setError(null);
    setNotice(null);
    setScenarioResults({});
    try {
      await resetSandbox();
      await refreshState();
      setNotice("Sandbox cleared. The active policy is unchanged.");
    } catch (err) {
      setError(describeError(err));
    }
  }

  if (loading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-paper">
        <div className="text-center">
          <Loader2 size={28} className="mx-auto animate-spin text-teal" />
          <p className="mt-3 text-sm text-muted">Loading Refund Guard…</p>
        </div>
      </div>
    );
  }

  if (!demo) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-paper px-5">
        <div className="panel max-w-md p-6 text-center">
          <AlertTriangle className="mx-auto text-red" size={28} />
          <h1 className="mt-3 text-xl font-bold">Could not load the demo</h1>
          <p className="mt-2 text-sm text-muted">{error ?? "The API is not reachable."}</p>
          <button className="btn btn-primary mt-5" onClick={() => window.location.reload()}>
            Reload
          </button>
        </div>
      </div>
    );
  }

  const baseVersion =
    demo.versions.find((version) => version.id === run?.base_version_id) ??
    demo.active_version ??
    null;
  const proposed = run?.proposed_version ?? null;
  const firstFinding = run?.findings[0] ?? null;
  const published = proposed?.status === "published";
  const hasProposedDraft = proposed?.status === "draft" && run?.status === "completed";
  const runFailed = run?.status === "failed";
  return (
    <div className="min-h-screen overflow-x-hidden bg-paper text-ink">
      <header className="relative overflow-hidden bg-navy text-[#f8f2e7]">
        <div className="paper-grain absolute inset-0 opacity-40" aria-hidden />
        <div className="relative mx-auto max-w-[1400px] px-5 pb-14 pt-0 lg:px-8">
          <nav className="flex h-[72px] items-center justify-between gap-4 border-b border-white/10">
            <a href="#" className="flex items-center gap-3" aria-label="PolicySmith home">
              <span className="flex h-9 w-9 items-center justify-center rounded-[10px] bg-[#e6d5b5] text-navy">
                <ShieldCheck size={20} strokeWidth={2.3} />
              </span>
              <span className="text-[1.02rem] font-bold tracking-[-0.02em]">PolicySmith</span>
              <span className="hidden border-l border-white/15 pl-3 text-[0.63rem] tracking-[0.16em] text-[#a7bdc4] sm:inline">
                AGENT GUARDRAILS
              </span>
            </a>
            <div className="flex items-center gap-2">
              <span className="chip chip-navy hidden sm:inline-flex">REFUND GUARD · USD</span>
              <span className="hidden items-center gap-2 rounded-full border border-white/15 px-3 py-1.5 text-[0.7rem] text-[#d7e5e6] md:flex">
                <span className="h-1.5 w-1.5 rounded-full bg-[#7bd0bf]" />
                active {activeLabel}
              </span>
              <button
                className="btn btn-ghost-on-dark min-h-[2.25rem] px-3 py-1.5 text-[0.72rem]"
                onClick={() => void handleResetDemo()}
                disabled={processing}
                title="Restore the synthetic demo"
              >
                <RotateCcw size={14} />
                <span className="hidden sm:inline">Reset demo</span>
              </button>
            </div>
          </nav>

          <div className="grid gap-10 pb-0 pt-10 lg:grid-cols-[1.3fr_0.7fr] lg:items-end lg:pt-12">
            <div>
              <div className="eyebrow text-[#8fd3c6]">THE REFUND GUARD DEMO</div>
              <h1 className="serif mt-4 max-w-3xl text-[3.2rem] leading-[0.95] tracking-[-0.045em] sm:text-[4.5rem] lg:text-[5.2rem]">
                Policy intent,
                <br />
                <span className="italic text-[#8fd3c6]">made enforceable.</span>
              </h1>
              <p className="mt-6 max-w-xl text-[0.98rem] leading-7 text-[#c8d8dc]">
                Turn refund rules into executable guardrails that can be red-teamed, published with a
                human gate, and enforced before the tool call.
              </p>
            </div>
            <div className="border-l border-white/15 pl-5 lg:pb-1">
              <div className="eyebrow text-[#a7bdc4]">THE INVARIANT</div>
              <div className="serif mt-3 text-[2.25rem] leading-[1.02] tracking-[-0.03em] text-white">
                LLM proposes.
                <br />
                <span className="text-[#8fd3c6]">OPA decides.</span>
              </div>
              <p className="mt-4 max-w-xs text-[0.82rem] leading-6 text-[#b9cbd0]">
                The model generates candidates. The policy engine determines the outcome. Every
                decision is tied to a version and an audit ID.
              </p>
            </div>
          </div>
        </div>
      </header>

      <main>
        {(error || notice) ? (
          <div className="mx-auto max-w-[1400px] px-5 pt-5 lg:px-8">
            {error ? (
              <div role="alert" className="flex items-start gap-3 rounded-[12px] border border-[#dcb3a8] bg-red-soft px-4 py-3 text-sm text-red">
                <AlertTriangle size={17} className="mt-0.5 shrink-0" />
                <span>{error}</span>
                <button className="ml-auto rounded p-0.5 hover:bg-[#efcfc8]" onClick={() => setError(null)} aria-label="Dismiss error">
                  <X size={15} />
                </button>
              </div>
            ) : null}
            {notice ? (
              <div className="flex items-start gap-3 rounded-[12px] border border-[#b8d7c3] bg-green-soft px-4 py-3 text-sm text-green">
                <CheckCircle2 size={17} className="mt-0.5 shrink-0" />
                <span>{notice}</span>
                <button className="ml-auto rounded p-0.5 hover:bg-[#cfe4d4]" onClick={() => setNotice(null)} aria-label="Dismiss notice">
                  <X size={15} />
                </button>
              </div>
            ) : null}
          </div>
        ) : null}

        <section className="mx-auto max-w-[1400px] px-5 py-11 lg:px-8 lg:py-14" id="workspace">
          <SectionHeading
            kicker="01 / HARDEN"
            title="A loose rule is a quiet liability."
            description="Start with the policy you wrote down. PolicySmith compiles it, attacks the implementation, and hands a human the verified next version."
          />

          <div className="grid gap-5 lg:grid-cols-[1.16fr_0.84fr]">
            <div className="panel p-5 md:p-6">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <div className="eyebrow text-teal">Policy brief</div>
                  <h3 className="serif mt-1 text-[1.85rem] leading-tight tracking-[-0.02em]">
                    The rule you meant to enforce.
                  </h3>
                </div>
                <span className="chip chip-teal">
                  <FileText size={11} />
                  Editable brief
                </span>
              </div>
              <label htmlFor="brief" className="mt-6 block text-[0.76rem] font-semibold text-muted">
                Refund policy · USD · support_agent
              </label>
              <textarea
                id="brief"
                className="policy-textarea mt-2"
                value={brief}
                onChange={(event) => setBrief(event.target.value)}
                disabled={processing}
                spellCheck={false}
              />
              <div className="mt-4 flex flex-wrap items-center gap-3">
                <button
                  className="btn btn-primary"
                  onClick={() => void handleRun()}
                  disabled={processing || !brief.trim() || !activeVersion}
                >
                  {processing ? <Loader2 size={15} className="animate-spin" /> : <Play size={14} />}
                  {processing ? "Hardening…" : "Run hardening"}
                </button>
                <div className="flex items-center gap-2 text-[0.72rem] text-muted">
                  <Clock3 size={13} />
                  {run?.status === "completed"
                    ? `last run ${timeOf(run.finished_at)}`
                    : run?.status === "failed"
                      ? "last run failed"
                      : "bounded run · 90s cap"}
                </div>
              </div>
              <StepTrack run={run} busy={processing} />
              {runFailed ? (
                <div className="mt-4 rounded-[11px] border border-[#dcb3a8] bg-red-soft px-3 py-2.5 text-[0.79rem] text-red">
                  <span className="font-semibold">Run failed.</span> {run?.error ?? "The brief could not be hardened."}
                </div>
              ) : null}
            </div>

            <aside className="panel p-5 md:p-6">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <div className="eyebrow text-muted">Current guardrail</div>
                  <div className="mt-2 flex items-baseline gap-2">
                    <div className="serif text-[2.6rem] leading-none tracking-[-0.04em]">{activeLabel}</div>
                    <span className="chip chip-green">live</span>
                  </div>
                </div>
                <div className="flex h-10 w-10 items-center justify-center rounded-[12px] bg-teal-soft text-teal">
                  {isLegacyActive ? <Lock size={19} /> : <Unlock size={19} />}
                </div>
              </div>
              <p className="mt-3 text-[0.79rem] leading-6 text-muted">
                {isLegacyActive
                  ? "This is the starting point. It enforces the role and single-refund cap, but not the cumulative or approval rules."
                  : "This is the published version. The gateway uses it for every new issue_refund request."}
              </p>
              <RulesList spec={activeVersion?.spec} />
              <div className="mt-5 border-t border-line pt-4">
                <div className="flex items-center gap-2 text-[0.7rem] font-semibold text-muted">
                  <History size={13} />
                  Version history
                </div>
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {demo.versions.map((version) => (
                    <span
                      key={version.id}
                      className={`chip ${version.status === "published" ? "chip-teal" : version.status === "draft" ? "chip-amber" : "border-line bg-transparent text-muted"}`}
                      title={version.status}
                    >
                      {version.label} · {version.status}
                    </span>
                  ))}
                </div>
              </div>
              {!demo.llm_configured ? (
                <div className="mt-5 rounded-[11px] border border-[#e3c8a0] bg-amber-soft px-3 py-2.5 text-[0.72rem] leading-5 text-amber">
                  <span className="font-semibold">Deterministic fallback active.</span> No model key is
                  configured; baseline tests and the canonical repair handle this run.
                </div>
              ) : null}
            </aside>
          </div>
        </section>

        {run && run.status === "completed" ? (
          <section className="border-y border-[#d9d0c0] bg-[#ebe4d7] py-12" id="hardening-report">
            <div className="mx-auto max-w-[1400px] px-5 lg:px-8">
              <div className="flex flex-wrap items-end justify-between gap-5">
                <div>
                  <div className="eyebrow text-teal">Hardening report</div>
                  <h2 className="serif mt-2 text-[2.45rem] leading-[1.02] tracking-[-0.03em] md:text-[3.2rem]">
                    The gap, the proof, the fix.
                  </h2>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="chip border-[#c9bca8] bg-[#f7f0e3] text-muted">run {run.id}</span>
                  <span className="chip border-[#c9bca8] bg-[#f7f0e3] text-muted">
                    {run.test_summary.passed}/{run.test_summary.total} aligned
                  </span>
                  {run.degraded ? <span className="chip chip-amber"><AlertTriangle size={11} /> deterministic fallback</span> : null}
                </div>
              </div>

              {run.degraded ? (
                <div className="mt-5 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-[11px] border border-[#e2c79f] bg-[#f8eddc] px-3.5 py-2.5 text-[0.76rem] text-amber">
                  <span className="font-semibold">Fallback transparency:</span>
                  <span>
                    {!demo.llm_configured
                      ? "Live LLM roles are not configured. The deterministic fallback handled Brief Interpreter, Red Team, and Repair."
                      : run.degraded_reason.join(" · ")}
                  </span>
                </div>
              ) : null}

              <div className="mt-7 grid items-start gap-5 lg:grid-cols-[1.12fr_0.88fr]">
                <div>
                  <div className="mb-3 flex items-center gap-2">
                    <span className="eyebrow text-muted">Red-team findings</span>
                    <span className="mono text-[0.68rem] text-muted">{run.findings.length} distinct gaps</span>
                  </div>
                  {firstFinding ? (
                    <div className="mb-3 flex items-start gap-3 rounded-[12px] border border-[#d9b9b0] bg-red-soft px-4 py-3 text-[0.8rem] leading-6 text-red">
                      <AlertTriangle size={16} className="mt-0.5 shrink-0" />
                      <span>
                        <strong className="font-bold">Primary gap:</strong> {firstFinding.explanation}
                      </span>
                    </div>
                  ) : null}
                  {run.findings.length > 0 ? (
                    <div className="space-y-3">
                      {run.findings.map((finding, index) => (
                        <FindingCard key={finding.id} finding={finding} index={index} />
                      ))}
                    </div>
                  ) : (
                    <div className="rounded-[14px] border border-[#b8d7c3] bg-green-soft p-5 text-sm text-green">
                      <CheckCircle2 size={18} />
                      <p className="mt-2 font-semibold">No divergence found in this run.</p>
                      <p className="mt-1 text-[0.77rem]">The current active policy already matches Target on the generated tests.</p>
                    </div>
                  )}
                  <TestMatrix run={run} />
                </div>

                <aside className="panel p-5 md:p-6">
                  <div className="flex items-start justify-between gap-3">
                    <div>
                      <div className="eyebrow text-teal">Repair proposal</div>
                      <div className="mt-2 flex items-baseline gap-2">
                        <div className="serif text-[2.35rem] leading-none tracking-[-0.04em]">
                          {proposed?.label ?? "v2"}
                        </div>
                        <span className={`chip ${published ? "chip-green" : "chip-amber"}`}>
                          {published ? "published" : "draft"}
                        </span>
                      </div>
                    </div>
                    <div className="flex h-10 w-10 items-center justify-center rounded-[12px] bg-[#f4e7d5] text-amber">
                      <GitCompare size={18} />
                    </div>
                  </div>
                  <p className="mt-4 text-[0.82rem] leading-6 text-muted">
                    {run.repair_explanation ??
                      "The deterministic repair promotes the validated Target rules into a new draft."}
                  </p>
                  <RuleDiff current={baseVersion?.spec} proposed={proposed?.spec} />
                  <div className="mt-5 border-t border-line pt-4">
                    {published ? (
                      <div className="flex items-start gap-3 rounded-[11px] border border-[#b8d7c3] bg-green-soft px-3.5 py-3 text-[0.79rem] text-green">
                        <Unlock size={16} className="mt-0.5 shrink-0" />
                        <span>
                          <strong>{proposed?.label} is live.</strong> The gateway now evaluates every
                          refund against this version.
                        </span>
                      </div>
                    ) : (
                      <>
                        <button
                          className="btn btn-teal w-full"
                          onClick={() => setPublishOpen(true)}
                          disabled={!hasProposedDraft}
                        >
                          <ShieldCheck size={15} />
                          Publish {proposed?.label ?? "proposal"}
                        </button>
                        <p className="mt-2 text-center text-[0.68rem] leading-4 text-muted">
                          A human action. The model never deploys.
                        </p>
                      </>
                    )}
                  </div>
                </aside>
              </div>
            </div>
          </section>
        ) : null}

        <section
          className="bg-navy py-12 text-[#f8f2e7]"
          id="enforcement"
          aria-labelledby="enforcement-title"
        >
          <div className="mx-auto max-w-[1400px] px-5 lg:px-8">
            <div className="flex flex-wrap items-end justify-between gap-5">
              <SectionHeading
                kicker="02 / ENFORCE"
                title="The prompt is not the enforcement point."
                description="These calls hit the same gateway a real agent would. The active policy is evaluated before any refund ledger write is allowed."
                inverse
              />
              <div className="mb-6 flex flex-wrap items-center gap-2">
                <span className={`chip ${isLegacyActive ? "chip-amber" : "chip-green"}`}>
                  <span className="h-1.5 w-1.5 rounded-full bg-current" />
                  active policy · {activeLabel}
                </span>
                <button
                  className="btn btn-ghost-on-dark min-h-[2.15rem] px-3 py-1.5 text-[0.7rem]"
                  onClick={() => void handleResetSandbox()}
                  disabled={isLegacyActive || processing || scenarioBusy !== null}
                  title="Clear runtime refunds and audit entries while keeping the active policy"
                >
                  <RefreshCw size={13} />
                  Reset sandbox
                </button>
              </div>
            </div>

            {isLegacyActive ? (
              <div className="mb-6 flex items-start gap-3 rounded-[13px] border border-[#e3c8a0]/30 bg-[#123646] px-4 py-3 text-[0.8rem] leading-6 text-[#d7e5e6]">
                <Lock size={16} className="mt-0.5 shrink-0 text-[#e8bf7d]" />
                <span>
                  <strong className="text-[#f5dfbc]">Sandbox locked.</strong> Publish a hardened policy
                  above to unlock it. The start state is intentionally the unsafe legacy guard.
                </span>
              </div>
            ) : null}

            <div className="grid gap-4 md:grid-cols-2">
              {demo.scenarios.map((scenario) => (
                <ScenarioCard
                  key={scenario.id}
                  scenario={scenario}
                  results={scenarioResults[scenario.id] ?? []}
                  busy={scenarioBusy === scenario.id}
                  disabled={isLegacyActive || processing || (scenarioBusy !== null && scenarioBusy !== scenario.id)}
                  onRun={() => void handleScenario(scenario)}
                />
              ))}
            </div>
            <p className="mt-5 max-w-2xl text-[0.72rem] leading-5 text-[#9eb6be]">
              Fresh order for the two-$350 path; the 45-day-old order is deliberately outside the
              window. The sandbox is synthetic and cannot move real money.
            </p>
          </div>
        </section>

        <section className="mx-auto max-w-[1400px] px-5 py-12 lg:px-8 lg:py-14" id="audit">
          <div className="flex flex-wrap items-end justify-between gap-5">
            <SectionHeading
              kicker="03 / AUDIT"
              title="Every decision has a receipt."
              description="The gateway logs the actor, the request, the reason, the policy version and the audit ID. This is the evidence a judge—or an incident reviewer—can replay."
            />
            <button
              className="btn btn-quiet mb-6 min-h-[2.25rem] px-3 py-1.5 text-[0.72rem]"
              onClick={() => void refreshState()}
              disabled={processing}
            >
              <RefreshCw size={13} />
              Refresh audit
            </button>
          </div>
          <AuditTable events={audit} versions={demo.versions} />
          <div className="mt-4 flex items-center gap-2 text-[0.69rem] text-muted">
            <Terminal size={12} />
            OPA is the decision authority. Model output never becomes an access-control verdict.
          </div>
        </section>

        <footer className="border-t border-line bg-[#ebe4d7]">
          <div className="mx-auto flex max-w-[1400px] flex-col gap-3 px-5 py-6 text-[0.72rem] text-muted sm:flex-row sm:items-center sm:justify-between lg:px-8">
            <div className="flex items-center gap-2">
              <span className="flex h-6 w-6 items-center justify-center rounded-[7px] bg-navy text-[#e6d5b5]">
                <ShieldCheck size={13} />
              </span>
              <span className="font-semibold text-ink">PolicySmith</span>
              <span>· Refund Guard demo</span>
            </div>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
              <span>Synthetic orders only. No real refunds.</span>
              <span className="hidden text-line sm:inline">/</span>
              <a className="underline decoration-line underline-offset-4 hover:text-ink" href="/docs">
                API docs
              </a>
              <span className="hidden text-line sm:inline">/</span>
              <span>LLM proposes. OPA decides.</span>
            </div>
          </div>
        </footer>
      </main>

      <PublishModal
        open={publishOpen}
        proposed={proposed}
        onCancel={() => setPublishOpen(false)}
        onConfirm={() => void handlePublish()}
        busy={publishing}
      />
    </div>
  );
}
