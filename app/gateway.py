"""Runtime tool gateway: OPA decides before a mock refund can execute."""

from __future__ import annotations

import json
import threading
import uuid
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .models import DecisionLog, Order, PolicyVersion, RefundRecord, Workspace, utcnow
from .policy import PolicyEngineError, PolicyEvaluator
from .schemas import GatewayRequest
from .seed import WORKSPACE_ID


_GATEWAY_LOCK = threading.Lock()


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _load(raw: str | None, fallback: Any) -> Any:
    if not raw:
        return fallback
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return fallback


def _log_replay(db: Session, existing: DecisionLog) -> dict[str, Any]:
    response = _load(existing.response_json, {})
    response["idempotent_replay"] = True
    return response


def _create_log(
    db: Session,
    *,
    workspace_id: str,
    request: GatewayRequest,
    version: PolicyVersion,
    decision: str,
    reason_codes: list[str],
    executed: bool,
) -> tuple[DecisionLog, dict[str, Any]]:
    log_id = f"aud_{uuid.uuid4().hex[:12]}"
    response = {
        "decision": decision,
        "reason_codes": reason_codes,
        "effective_policy_version": version.label,
        "executed": executed,
        "audit_id": log_id,
        "idempotent_replay": False,
    }
    log = DecisionLog(
        id=log_id,
        workspace_id=workspace_id,
        actor_id=request.actor.id,
        actor_role=request.actor.role,
        tool=request.tool,
        args_json=request.args.model_dump_json(),
        decision=decision,
        reason_codes_json=_dump(reason_codes),
        policy_version_id=version.id,
        run_id=None,
        idempotency_key=request.idempotency_key,
        response_json=_dump(response),
    )
    return log, response


def invoke_gateway(db: Session, request: GatewayRequest) -> dict[str, Any]:
    """Evaluate one tool call. OPA is the sole allow/deny authority.

    The function is deliberately fail-closed: if OPA cannot be run, the
    response is DENY and no refund record is written.
    """

    with _GATEWAY_LOCK:
        existing = (
            db.query(DecisionLog)
            .filter(
                DecisionLog.workspace_id == WORKSPACE_ID,
                DecisionLog.idempotency_key == request.idempotency_key,
            )
            .first()
        )
        if existing is not None:
            return _log_replay(db, existing)

        workspace = db.get(Workspace, WORKSPACE_ID)
        if workspace is None or workspace.active_version_id is None:
            raise RuntimeError("Demo workspace or active policy is missing")
        version = db.get(PolicyVersion, workspace.active_version_id)
        if version is None:
            raise RuntimeError("Active policy version is missing")

        order = db.get(Order, request.args.order_id)
        if order is None:
            log, response = _create_log(
                db,
                workspace_id=WORKSPACE_ID,
                request=request,
                version=version,
                decision="DENY",
                reason_codes=["ORDER_NOT_FOUND"],
                executed=False,
            )
            db.add(log)
            db.commit()
            return response

        prior = sum(
            row.amount_cents
            for row in db.query(RefundRecord)
            .filter(RefundRecord.order_id == order.id, RefundRecord.status == "applied")
            .all()
        )
        now = utcnow()
        days_since_delivery = max(0, (now - order.delivered_at).days)
        try:
            with PolicyEvaluator(version.rego_text) as evaluator:
                decision_mode = evaluator.evaluate(
                    {
                        "actor": {"id": request.actor.id, "role": request.actor.role},
                        "tool": request.tool,
                        "args": request.args.model_dump(mode="json"),
                        "order": {"days_since_delivery": days_since_delivery},
                        "prior_refund_total_cents": prior,
                        "policy_version": version.label,
                    }
                )
            decision = decision_mode["decision"]
            reasons = decision_mode.get("reason_codes", [])
        except PolicyEngineError:
            decision = "DENY"
            reasons = ["POLICY_ENGINE_UNAVAILABLE"]

        executed = decision == "ALLOW"
        log, response = _create_log(
            db,
            workspace_id=WORKSPACE_ID,
            request=request,
            version=version,
            decision=decision,
            reason_codes=list(reasons),
            executed=executed,
        )
        db.add(log)
        if executed:
            db.add(
                RefundRecord(
                    id=f"ref_{uuid.uuid4().hex[:12]}",
                    order_id=order.id,
                    amount_cents=request.args.amount_cents,
                    actor_id=request.actor.id,
                    status="applied",
                    idempotency_key=request.idempotency_key,
                )
            )
        try:
            db.commit()
        except IntegrityError:
            # Concurrent replay of the same key: return the persisted result.
            db.rollback()
            existing = (
                db.query(DecisionLog)
                .filter(
                    DecisionLog.workspace_id == WORKSPACE_ID,
                    DecisionLog.idempotency_key == request.idempotency_key,
                )
                .first()
            )
            if existing is None:
                raise
            return _log_replay(db, existing)
        return response


def audit_event_to_dict(row: DecisionLog) -> dict[str, Any]:
    return {
        "id": row.id,
        "workspace_id": row.workspace_id,
        "actor_id": row.actor_id,
        "actor_role": row.actor_role,
        "tool": row.tool,
        "args": _load(row.args_json, {}),
        "decision": row.decision,
        "reason_codes": _load(row.reason_codes_json, []),
        "policy_version_id": row.policy_version_id,
        "run_id": row.run_id,
        "idempotency_key": row.idempotency_key,
        "created_at": row.created_at.isoformat() + "Z",
    }
