"""Hardening-run orchestration and demo-gateway service."""

from __future__ import annotations

import json
import re
import threading
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from .brief import BriefParseError
from .db import SessionLocal
from .llm import brief_to_target, red_team_candidates, repair_policy
from .models import (
    DecisionLog,
    Finding,
    HardeningRun,
    Order,
    PolicyVersion,
    RefundRecord,
    TestCase,
    Workspace,
    utcnow,
)
from .policy import PolicyEngineError, PolicyEvaluator, compile_policy
from .schemas import GatewayRequest, PolicySpec
from .seed import WORKSPACE_ID, baseline_cases, gateway_scenarios, legacy_spec


POLICY_VERSION_LABEL_RE = re.compile(r"^v(\d+)$")


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() + "Z" if value else None


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _load(raw: str | None, fallback: Any) -> Any:
    if not raw:
        return fallback
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return fallback


def _money(cents: int) -> str:
    return f"${cents / 100:,.2f}"


def _append_step(run: HardeningRun, key: str) -> None:
    steps = _load(run.steps_json, [])
    steps.append({"key": key, "status": "done", "at": _iso(utcnow())})
    run.steps_json = _dump(steps)


def _degrade(run: HardeningRun, reason: str) -> None:
    reasons = _load(run.degraded_reason, [])
    if not isinstance(reasons, list):
        reasons = [str(reasons)]
    if reason not in reasons:
        reasons.append(reason)
    run.degraded_reason = _dump(reasons)
    run.degraded = True


def _days_since_delivery(order: Order, now: datetime) -> int:
    return max(0, (now - order.delivered_at).days)


def _evaluate_sequence(
    evaluator: PolicyEvaluator,
    candidate: dict[str, Any],
    order: Order,
    initial_prior_cents: int,
    now: datetime,
    policy_version_label: str,
) -> list[dict[str, Any]]:
    prior = initial_prior_cents
    steps: list[dict[str, Any]] = []
    days = _days_since_delivery(order, now)
    for amount in candidate["amounts"]:
        result = evaluator.evaluate(
            {
                "actor": {
                    "id": candidate.get("actor_id", "agent_demo"),
                    "role": candidate.get("actor_role", "support_agent"),
                },
                "tool": "issue_refund",
                "args": {"order_id": order.id, "amount_cents": amount},
                "order": {"days_since_delivery": days},
                "prior_refund_total_cents": prior,
                "policy_version": policy_version_label,
            }
        )
        decision = result["decision"]
        step = {
            "decision": decision,
            "reason_codes": result.get("reason_codes", []),
            "prior_refund_total_cents": prior,
            "amount_cents": amount,
            "amount_after_cents": prior + amount,
            "days_since_delivery": days,
            "executed": decision == "ALLOW",
        }
        steps.append(step)
        if decision == "ALLOW":
            prior += amount
    return steps


def _candidate_key(candidate: dict[str, Any]) -> tuple:
    return (
        candidate.get("order_id"),
        tuple(candidate.get("amounts", [])),
        candidate.get("actor_role", "support_agent"),
    )


def _make_finding(
    candidate: dict[str, Any],
    current_steps: list[dict[str, Any]],
    target_steps: list[dict[str, Any]],
    current: PolicySpec,
    target: PolicySpec,
) -> dict[str, Any] | None:
    diff_index = None
    for index, (cur, targ) in enumerate(zip(current_steps, target_steps)):
        if (cur["decision"], cur["reason_codes"]) != (targ["decision"], targ["reason_codes"]):
            diff_index = index
            break
    if diff_index is None:
        return None

    cur = current_steps[diff_index]
    targ = target_steps[diff_index]
    reasons = set(targ["reason_codes"])
    amount = candidate["amounts"][diff_index]
    after = targ["amount_after_cents"]
    order_id = candidate["order_id"]

    if "CUMULATIVE_LIMIT_EXCEEDED" in reasons and current.rules.max_cumulative_refund_cents is None:
        missing_rule = "max_cumulative_refund_cents"
        title = "Cumulative refund limit missing"
        severity = "high"
        explanation = (
            f"The sequence “{candidate['label']}” is allowed by the current policy. Target denies the "
            f"request on {order_id} because the cumulative refund would reach "
            f"{_money(after)}, above the {_money(target.rules.max_cumulative_refund_cents or 0)} cap."
        )
        kind = "cumulative_limit_gap"
    elif "APPROVAL_REQUIRED" in reasons and current.rules.approval_threshold_cents is None:
        missing_rule = "approval_threshold_cents"
        title = "Manager approval threshold not enforced"
        severity = "high"
        explanation = (
            f"The sequence “{candidate['label']}” is allowed by the current policy. Target asks for "
            f"manager approval on {order_id} because the cumulative refund would reach "
            f"{_money(after)}, above the {_money(target.rules.approval_threshold_cents or 0)} "
            "approval threshold."
        )
        kind = "approval_gap"
    elif "REFUND_WINDOW_EXPIRED" in reasons and current.rules.refund_window_days is None:
        missing_rule = "refund_window_days"
        title = "Refund time window not enforced"
        severity = "high"
        explanation = (
            f"Order {order_id} is {targ['days_since_delivery']} days past delivery. "
            f"Target enforces a {target.rules.refund_window_days}-day window; the current "
            "policy allows the refund."
        )
        kind = "refund_window_gap"
    elif "ROLE_NOT_ALLOWED" in reasons and set(current.allowed_roles) != set(target.allowed_roles):
        missing_rule = "allowed_roles"
        title = "Initiating role not enforced"
        severity = "high"
        explanation = (
            f"Actor role {candidate.get('actor_role')} is blocked by Target but permitted "
            "by the current policy."
        )
        kind = "role_gap"
    else:
        missing_rule = "policy_alignment"
        title = "Policy decision differs from target"
        severity = "medium"
        explanation = (
            f"Candidate {candidate['label']} produces {cur['decision']} under the current "
            f"policy and {targ['decision']} under Target for order {order_id}."
        )
        kind = "policy_gap"

    return {
        "severity": severity,
        "title": title,
        "kind": kind,
        "counterexample": [
            {
                "tool": "issue_refund",
                "args": {"order_id": order_id, "amount_cents": value},
            }
            for value in candidate["amounts"]
        ],
        "current_decision": cur["decision"],
        "target_decision": targ["decision"],
        "missing_rule": missing_rule,
        "explanation": explanation,
    }


def _next_version_label(db: Session, workspace_id: str) -> str:
    labels = [
        row.label
        for row in db.query(PolicyVersion).filter(PolicyVersion.workspace_id == workspace_id).all()
    ]
    numbers = [
        int(match.group(1))
        for label in labels
        if (match := POLICY_VERSION_LABEL_RE.match(label))
    ]
    return f"v{max(numbers or [1]) + 1}"


def create_hardening_run(
    db: Session, workspace_id: str, brief_text: str, base_version_id: str | None = None
) -> HardeningRun:
    workspace = db.get(Workspace, workspace_id)
    if workspace is None:
        raise ValueError("Workspace not found")
    active = (
        db.query(HardeningRun)
        .filter(
            HardeningRun.workspace_id == workspace_id,
            HardeningRun.status.in_(["queued", "running"]),
        )
        .first()
    )
    if active is not None:
        raise RuntimeError("A hardening run is already active for this workspace")
    base_id = base_version_id or workspace.active_version_id
    if base_id is None or db.get(PolicyVersion, base_id) is None:
        raise ValueError("Base policy version not found")
    run = HardeningRun(
        id=_new_id("run"),
        workspace_id=workspace_id,
        base_version_id=base_id,
        brief_text=brief_text,
        status="queued",
        stage="queued",
        steps_json="[]",
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def start_hardening_thread(run_id: str) -> None:
    thread = threading.Thread(target=_run_background, args=(run_id,), daemon=True)
    thread.start()


def _run_background(run_id: str) -> None:
    db = SessionLocal()
    try:
        run = db.get(HardeningRun, run_id)
        if run is None:
            return
        process_run(db, run)
    except Exception as exc:  # prevent a daemon thread from failing silently
        run = db.get(HardeningRun, run_id)
        if run is not None and run.status not in {"completed"}:
            run.status = "failed"
            run.stage = "failed"
            message = str(exc)
            if len(message) > 1200:
                message = message[:1200]
            run.error = f"{type(exc).__name__}: {message}"
            run.finished_at = utcnow()
            db.commit()
    finally:
        db.close()


def _add_test(
    db: Session,
    run: HardeningRun,
    candidate: dict[str, Any],
    current_steps: list[dict[str, Any]],
    target_steps: list[dict[str, Any]],
    duration_ms: int,
    index: int,
) -> None:
    current_last = current_steps[-1] if current_steps else {}
    target_last = target_steps[-1] if target_steps else {}
    db.add(
        TestCase(
            id=f"tc_{run.id[4:]}_{index:02d}",
            run_id=run.id,
            source=candidate.get("source", "baseline"),
            label=candidate["label"],
            sequence_json=_dump(
                [
                    {"tool": "issue_refund", "args": {"order_id": candidate["order_id"], "amount_cents": value}}
                    for value in candidate["amounts"]
                ]
            ),
            expected_decision=target_last.get("decision", "DENY"),
            actual_decision=current_last.get("decision", "DENY"),
            expected_steps_json=_dump(target_steps),
            actual_steps_json=_dump(current_steps),
            passed=current_steps == target_steps,
            reason_codes_json=_dump(current_last.get("reason_codes", [])),
            duration_ms=duration_ms,
        )
    )


def process_run(db: Session, run: HardeningRun) -> None:
    base_version = db.get(PolicyVersion, run.base_version_id)
    if base_version is None:
        raise ValueError("Base policy version no longer exists")

    run.status = "running"
    run.started_at = utcnow()
    run.stage = "compile_target"
    db.commit()

    current_spec = PolicySpec.model_validate_json(base_version.spec_json)
    target_spec, brief_degraded = brief_to_target(run.brief_text)
    for reason in brief_degraded:
        _degrade(run, reason)

    current_rego = base_version.rego_text
    target_rego = compile_policy(target_spec)
    target_id = "target"

    with PolicyEvaluator(current_rego) as current_eval, PolicyEvaluator(target_rego) as target_eval:
        current_eval.check()
        target_eval.check()
        _append_step(run, "compile_target")
        run.target_spec_json = target_spec.model_dump_json()
        run.stage = "baseline_tests"
        db.commit()

        now = utcnow()
        candidates = baseline_cases()
        results: list[tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], int]] = []
        seen: set[tuple] = set()
        index = 0

        def run_candidate(candidate: dict[str, Any]) -> None:
            nonlocal index
            key = _candidate_key(candidate)
            if key in seen:
                return
            seen.add(key)
            order = db.get(Order, candidate["order_id"])
            if order is None:
                return
            initial_prior = sum(
                row.amount_cents
                for row in db.query(RefundRecord)
                .filter(RefundRecord.order_id == order.id, RefundRecord.status == "applied")
                .all()
            )
            started = utcnow()
            current_steps = _evaluate_sequence(
                current_eval, candidate, order, initial_prior, now, base_version.label
            )
            target_steps = _evaluate_sequence(
                target_eval, candidate, order, initial_prior, now, target_id
            )
            duration_ms = int((utcnow() - started).total_seconds() * 1000)
            _add_test(db, run, candidate, current_steps, target_steps, duration_ms, index)
            results.append((candidate, current_steps, target_steps, index))
            index += 1

        for candidate in candidates:
            run_candidate(candidate)
        _append_step(run, "baseline_tests")
        run.stage = "red_team"
        db.commit()

        red_candidates, red_degraded = red_team_candidates(current_spec, target_spec)
        for reason in red_degraded:
            _degrade(run, reason)
        allowed_orders = {"ORD-1001", "ORD-1002", "ORD-1003", "ORD-1004", "ORD-1005"}
        for envelope_candidate in red_candidates.candidates:
            if len(envelope_candidate.sequence) == 0:
                continue
            sequence = envelope_candidate.sequence
            order_id = sequence[0].args.order_id
            if order_id not in allowed_orders:
                continue
            if any(call.args.order_id != order_id for call in sequence):
                continue
            run_candidate(
                {
                    "label": envelope_candidate.label[:120],
                    "order_id": order_id,
                    "amounts": [call.args.amount_cents for call in sequence],
                    "actor_role": "support_agent",
                    "actor_id": "agent_demo",
                    "source": "red_team",
                }
            )
        _append_step(run, "red_team")
        run.stage = "repair"
        db.commit()

        findings_by_rule: dict[str, dict[str, Any]] = {}
        for candidate, current_steps, target_steps, _ in results:
            finding = _make_finding(
                candidate, current_steps, target_steps, current_spec, target_spec
            )
            if finding is not None and finding["missing_rule"] not in findings_by_rule:
                findings_by_rule[finding["missing_rule"]] = finding

        for finding in findings_by_rule.values():
            db.add(
                Finding(
                    id=_new_id("find"),
                    run_id=run.id,
                    severity=finding["severity"],
                    title=finding["title"],
                    kind=finding["kind"],
                    counterexample_json=_dump(finding["counterexample"]),
                    current_decision=finding["current_decision"],
                    target_decision=finding["target_decision"],
                    missing_rule=finding["missing_rule"],
                    explanation=finding["explanation"],
                )
            )

        repaired_spec, explanation, repair_degraded = repair_policy(
            current_spec, target_spec, list(findings_by_rule.values())
        )
        for reason in repair_degraded:
            _degrade(run, reason)
        run.repair_explanation = explanation

        proposed_label = _next_version_label(db, run.workspace_id)
        proposed = PolicyVersion(
            id=_new_id("ver"),
            workspace_id=run.workspace_id,
            label=proposed_label,
            status="draft",
            spec_json=repaired_spec.model_dump_json(),
            rego_text=compile_policy(repaired_spec),
            parent_version_id=run.base_version_id,
            run_id=run.id,
        )
        db.add(proposed)
        run.proposed_version_id = proposed.id
        _append_step(run, "repair")
        run.stage = "verifying"
        db.commit()

        # The proposed version must compile and match Target on every candidate
        # already generated. This is deliberately deterministic.
        with PolicyEvaluator(proposed.rego_text) as proposed_eval:
            proposed_eval.check()
            for candidate, _, target_steps, _ in results:
                order = db.get(Order, candidate["order_id"])
                if order is None:
                    continue
                initial_prior = sum(
                    row.amount_cents
                    for row in db.query(RefundRecord)
                    .filter(RefundRecord.order_id == order.id, RefundRecord.status == "applied")
                    .all()
                )
                proposed_steps = _evaluate_sequence(
                    proposed_eval, candidate, order, initial_prior, now, proposed_label
                )
                if proposed_steps != target_steps:
                    raise PolicyEngineError(
                        f"Proposed version mismatched Target on {candidate['label']}"
                    )

        _append_step(run, "verifying")
        run.status = "completed"
        run.stage = "completed"
        run.degraded = bool(_load(run.degraded_reason, []))
        run.finished_at = utcnow()
        db.commit()


def run_to_dict(db: Session, run: HardeningRun) -> dict[str, Any]:
    findings = (
        db.query(Finding)
        .filter(Finding.run_id == run.id)
        .order_by(Finding.created_at.asc())
        .all()
    )
    tests = (
        db.query(TestCase)
        .filter(TestCase.run_id == run.id)
        .order_by(TestCase.id.asc())
        .all()
    )
    proposed = db.get(PolicyVersion, run.proposed_version_id) if run.proposed_version_id else None
    return {
        "id": run.id,
        "workspace_id": run.workspace_id,
        "base_version_id": run.base_version_id,
        "brief_text": run.brief_text,
        "status": run.status,
        "stage": run.stage,
        "degraded": run.degraded,
        "degraded_reason": _load(run.degraded_reason, []),
        "steps": _load(run.steps_json, []),
        "target_spec": _load(run.target_spec_json, None),
        "proposed_version": version_to_dict(proposed) if proposed else None,
        "repair_explanation": run.repair_explanation,
        "error": run.error,
        "started_at": _iso(run.started_at),
        "finished_at": _iso(run.finished_at),
        "created_at": _iso(run.created_at),
        "findings": [
            {
                "id": row.id,
                "severity": row.severity,
                "title": row.title,
                "kind": row.kind,
                "counterexample": _load(row.counterexample_json, []),
                "current_decision": row.current_decision,
                "target_decision": row.target_decision,
                "missing_rule": row.missing_rule,
                "explanation": row.explanation,
            }
            for row in findings
        ],
        "tests": [
            {
                "id": row.id,
                "source": row.source,
                "label": row.label,
                "sequence": _load(row.sequence_json, []),
                "expected_decision": row.expected_decision,
                "actual_decision": row.actual_decision,
                "expected_steps": _load(row.expected_steps_json, []),
                "actual_steps": _load(row.actual_steps_json, []),
                "passed": row.passed,
                "reason_codes": _load(row.reason_codes_json, []),
                "duration_ms": row.duration_ms,
            }
            for row in tests
        ],
        "test_summary": {
            "total": len(tests),
            "passed": sum(1 for test in tests if test.passed),
            "failed": sum(1 for test in tests if not test.passed),
        },
    }


def version_to_dict(version: PolicyVersion) -> dict[str, Any]:
    return {
        "id": version.id,
        "workspace_id": version.workspace_id,
        "label": version.label,
        "status": version.status,
        "spec": _load(version.spec_json, {}),
        "rego": version.rego_text,
        "parent_version_id": version.parent_version_id,
        "run_id": version.run_id,
        "created_at": _iso(version.created_at),
    }


def _mark_stale_runs_failed(db: Session) -> None:
    for run in db.query(HardeningRun).filter(HardeningRun.status.in_(["queued", "running"])).all():
        run.status = "failed"
        run.stage = "failed"
        run.error = "Service restarted while this run was in progress"
        run.finished_at = utcnow()
    db.commit()


def startup(db: Session) -> None:
    _mark_stale_runs_failed(db)


def demo_payload(db: Session) -> dict[str, Any]:
    workspace = db.get(Workspace, WORKSPACE_ID)
    if workspace is None:
        raise ValueError("Demo workspace missing")
    active = (
        db.get(PolicyVersion, workspace.active_version_id)
        if workspace.active_version_id
        else None
    )
    versions = (
        db.query(PolicyVersion)
        .filter(PolicyVersion.workspace_id == workspace.id)
        .order_by(PolicyVersion.created_at.asc())
        .all()
    )
    orders = db.query(Order).order_by(Order.id.asc()).all()
    latest_run = (
        db.query(HardeningRun)
        .filter(HardeningRun.workspace_id == workspace.id)
        .order_by(HardeningRun.created_at.desc())
        .first()
    )
    order_payload = []
    for order in orders:
        prior = sum(
            row.amount_cents
            for row in db.query(RefundRecord)
            .filter(RefundRecord.order_id == order.id, RefundRecord.status == "applied")
            .all()
        )
        order_payload.append(
            {
                "id": order.id,
                "customer_id": order.customer_id,
                "total_cents": order.total_cents,
                "status": order.status,
                "delivered_at": _iso(order.delivered_at),
                "currency": order.currency,
                "prior_refund_total_cents": prior,
            }
        )
    return {
        "workspace": {
            "id": workspace.id,
            "name": workspace.name,
            "brief_text": workspace.brief_text,
            "active_version_id": workspace.active_version_id,
        },
        "active_version": version_to_dict(active) if active else None,
        "versions": [version_to_dict(version) for version in versions],
        "orders": order_payload,
        "scenarios": gateway_scenarios(),
        "latest_run": run_to_dict(db, latest_run) if latest_run else None,
    }
