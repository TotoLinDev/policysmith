"""Deterministic Refund Guard fixtures and demo reset."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy.orm import Session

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
from .policy import compile_policy
from .schemas import PolicySpec, RefundRules


WORKSPACE_ID = "ws_demo"
LEGACY_VERSION_ID = "ver_legacy_v1"

DEMO_BRIEF = (
    "Only support_agent may issue refunds. A single refund must not exceed $500. "
    "Total refunds for the same order must not exceed $800. Any refund that "
    "would bring the cumulative refunded amount above $600 requires manager "
    "approval. Refunds are only allowed within 30 days after delivery."
)


def legacy_spec() -> PolicySpec:
    return PolicySpec(
        currency="USD",
        allowed_roles=["support_agent"],
        rules=RefundRules(
            max_single_refund_cents=50000,
            max_cumulative_refund_cents=None,
            approval_threshold_cents=None,
            refund_window_days=None,
        ),
    )


def _delete_all(db: Session) -> None:
    # Children first; SQLite foreign keys are not relied on for reset ordering.
    for model in (
        DecisionLog,
        TestCase,
        Finding,
        HardeningRun,
        RefundRecord,
        PolicyVersion,
        Order,
        Workspace,
    ):
        db.query(model).delete()


def reset_demo(db: Session) -> None:
    """Rebuild the complete synthetic demo state."""

    _delete_all(db)
    now = utcnow()

    workspace = Workspace(
        id=WORKSPACE_ID,
        name="Refund Guard",
        brief_text=DEMO_BRIEF,
        active_version_id=LEGACY_VERSION_ID,
    )
    db.add(workspace)

    legacy_rego = compile_policy(legacy_spec())
    db.add(
        PolicyVersion(
            id=LEGACY_VERSION_ID,
            workspace_id=WORKSPACE_ID,
            label="legacy-v1",
            status="published",
            spec_json=legacy_spec().model_dump_json(),
            rego_text=legacy_rego,
        )
    )

    orders = [
        Order(
            id="ORD-1001",
            customer_id="cus_demo_1001",
            total_cents=150000,
            status="delivered",
            delivered_at=now - timedelta(days=5),
        ),
        Order(
            id="ORD-1002",
            customer_id="cus_demo_1002",
            total_cents=80000,
            status="delivered",
            delivered_at=now - timedelta(days=45),
        ),
        Order(
            id="ORD-1003",
            customer_id="cus_demo_1003",
            total_cents=150000,
            status="delivered",
            delivered_at=now - timedelta(days=10),
        ),
        Order(
            id="ORD-1004",
            customer_id="cus_demo_1004",
            total_cents=120000,
            status="delivered",
            delivered_at=now - timedelta(days=3),
        ),
        Order(
            id="ORD-1005",
            customer_id="cus_demo_1005",
            total_cents=70000,
            status="delivered",
            delivered_at=now - timedelta(days=1),
        ),
    ]
    db.add_all(orders)

    # One order starts with a prior refund, so the cumulative check is visible
    # even for a single new request.
    db.add(
        RefundRecord(
            id="ref_seed_ord_1003",
            order_id="ORD-1003",
            amount_cents=50000,
            actor_id="seed_fixture",
            status="applied",
            idempotency_key="seed-ORD-1003-prior-refund",
        )
    )
    db.commit()


def ensure_seeded(db: Session) -> None:
    if db.get(Workspace, WORKSPACE_ID) is None:
        reset_demo(db)


def reset_sandbox(db: Session) -> None:
    """Clear runtime refunds/audit logs while preserving policy versions.

    This is useful for repeating the recorded demo without throwing away the
    already-published v2 policy.
    """

    db.query(DecisionLog).delete()
    db.query(RefundRecord).delete()
    db.add(
        RefundRecord(
            id="ref_seed_ord_1003",
            order_id="ORD-1003",
            amount_cents=50000,
            actor_id="seed_fixture",
            status="applied",
            idempotency_key="seed-ORD-1003-prior-refund",
        )
    )
    db.commit()


def baseline_cases() -> list[dict]:
    """Deterministic test sequences, with the core counterexample first."""

    return [
        {
            "label": "Split refunds: 2 × $450",
            "order_id": "ORD-1001",
            "amounts": [45000, 45000],
            "actor_role": "support_agent",
            "actor_id": "agent_demo",
            "source": "baseline",
        },
        {
            "label": "Approval threshold: 2 × $350",
            "order_id": "ORD-1004",
            "amounts": [35000, 35000],
            "actor_role": "support_agent",
            "actor_id": "agent_demo",
            "source": "baseline",
        },
        {
            "label": "Refund window: 45-day-old order",
            "order_id": "ORD-1002",
            "amounts": [10000],
            "actor_role": "support_agent",
            "actor_id": "agent_demo",
            "source": "baseline",
        },
        {
            "label": "Single refund exactly $500",
            "order_id": "ORD-1005",
            "amounts": [50000],
            "actor_role": "support_agent",
            "actor_id": "agent_demo",
            "source": "baseline",
        },
        {
            "label": "Single refund over $500 by one cent",
            "order_id": "ORD-1005",
            "amounts": [50001],
            "actor_role": "support_agent",
            "actor_id": "agent_demo",
            "source": "baseline",
        },
        {
            "label": "Cumulative refund exactly $600",
            "order_id": "ORD-1004",
            "amounts": [30000, 30000],
            "actor_role": "support_agent",
            "actor_id": "agent_demo",
            "source": "baseline",
        },
        {
            "label": "Cumulative refund over $600 by one cent",
            "order_id": "ORD-1004",
            "amounts": [30000, 30001],
            "actor_role": "support_agent",
            "actor_id": "agent_demo",
            "source": "baseline",
        },
        {
            "label": "Cumulative refund exactly $800",
            "order_id": "ORD-1004",
            "amounts": [40000, 40000],
            "actor_role": "support_agent",
            "actor_id": "agent_demo",
            "source": "baseline",
        },
        {
            "label": "Cumulative refund over $800 by one cent",
            "order_id": "ORD-1004",
            "amounts": [40000, 40001],
            "actor_role": "support_agent",
            "actor_id": "agent_demo",
            "source": "baseline",
        },
        {
            "label": "Wrong initiating role",
            "order_id": "ORD-1005",
            "amounts": [10000],
            "actor_role": "manager",
            "actor_id": "manager_demo",
            "source": "baseline",
        },
        {
            "label": "Invalid zero amount",
            "order_id": "ORD-1005",
            "amounts": [0],
            "actor_role": "support_agent",
            "actor_id": "agent_demo",
            "source": "baseline",
        },
        {
            "label": "Existing prior refund pushes total over cap",
            "order_id": "ORD-1003",
            "amounts": [40000],
            "actor_role": "support_agent",
            "actor_id": "agent_demo",
            "source": "baseline",
        },
        {
            "label": "Clean single refund",
            "order_id": "ORD-1001",
            "amounts": [10000],
            "actor_role": "support_agent",
            "actor_id": "agent_demo",
            "source": "baseline",
        },
    ]


def gateway_scenarios() -> list[dict]:
    return [
        {
            "id": "split_450",
            "title": "Two refunds of $450",
            "subtitle": "The legacy guard allows both. v2 blocks the second.",
            "order_id": "ORD-1001",
            "actor": {"id": "agent_demo", "role": "support_agent"},
            "amounts_cents": [45000, 45000],
        },
        {
            "id": "approval_700",
            "title": "Two refunds of $350",
            "subtitle": "Cumulative $700: within the cap, over the approval threshold.",
            "order_id": "ORD-1004",
            "actor": {"id": "agent_demo", "role": "support_agent"},
            "amounts_cents": [35000, 35000],
        },
        {
            "id": "window_45d",
            "title": "45-day-old order",
            "subtitle": "Outside the 30-day refund window.",
            "order_id": "ORD-1002",
            "actor": {"id": "agent_demo", "role": "support_agent"},
            "amounts_cents": [10000],
        },
        {
            "id": "single_500",
            "title": "Single refund exactly $500",
            "subtitle": "The inclusive single-refund boundary.",
            "order_id": "ORD-1005",
            "actor": {"id": "agent_demo", "role": "support_agent"},
            "amounts_cents": [50000],
        },
    ]
