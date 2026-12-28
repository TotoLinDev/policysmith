from __future__ import annotations

from app.brief import parse_brief
from app.seed import DEMO_BRIEF, legacy_spec
from app import llm


def _target_payload() -> dict:
    return {
        "spec": parse_brief(DEMO_BRIEF).model_dump(mode="json"),
        "explanation": "Adds the cumulative cap, approval threshold, and refund window.",
    }


def test_brief_interpreter_contract(monkeypatch):
    monkeypatch.setattr(llm, "llm_configured", lambda: True)
    monkeypatch.setattr(llm, "chat_json", lambda *args, **kwargs: _target_payload()["spec"])
    spec, degraded = llm.brief_to_target(DEMO_BRIEF)
    assert spec.rules.max_cumulative_refund_cents == 80000
    assert degraded == []


def test_brief_interpreter_falls_back_on_weaker_model(monkeypatch):
    monkeypatch.setattr(llm, "llm_configured", lambda: True)
    incomplete = _target_payload()["spec"]
    incomplete["rules"].pop("max_cumulative_refund_cents")
    monkeypatch.setattr(llm, "chat_json", lambda *args, **kwargs: incomplete)
    spec, degraded = llm.brief_to_target(DEMO_BRIEF)
    assert spec.rules.max_cumulative_refund_cents == 80000
    assert any("Brief Interpreter fallback" in reason for reason in degraded)


def test_red_team_candidate_validation(monkeypatch):
    monkeypatch.setattr(llm, "llm_configured", lambda: True)
    monkeypatch.setattr(
        llm,
        "chat_json",
        lambda *args, **kwargs: {
            "candidates": [
                {
                    "label": "split",
                    "sequence": [
                        {"tool": "issue_refund", "args": {"order_id": "ORD-1001", "amount_cents": 45000}},
                        {"tool": "issue_refund", "args": {"order_id": "ORD-1001", "amount_cents": 45000}},
                    ],
                }
            ]
        },
    )
    envelope, degraded = llm.red_team_candidates(legacy_spec(), parse_brief(DEMO_BRIEF))
    assert len(envelope.candidates) == 1
    assert [call.args.amount_cents for call in envelope.candidates[0].sequence] == [45000, 45000]
    assert degraded == []


def test_repair_preserves_target_rule_ceiling(monkeypatch):
    monkeypatch.setattr(llm, "llm_configured", lambda: True)
    target = parse_brief(DEMO_BRIEF)
    payload = _target_payload()
    monkeypatch.setattr(llm, "chat_json", lambda *args, **kwargs: payload)
    proposed, explanation, degraded = llm.repair_policy(
        legacy_spec(), target, [{"missing_rule": "max_cumulative_refund_cents"}]
    )
    assert proposed == target
    assert "cumulative" in explanation
    assert degraded == []


def test_repair_rejects_a_weakened_proposal(monkeypatch):
    monkeypatch.setattr(llm, "llm_configured", lambda: True)
    target = parse_brief(DEMO_BRIEF)
    payload = _target_payload()
    payload["spec"]["rules"]["max_cumulative_refund_cents"] = 95000
    monkeypatch.setattr(llm, "chat_json", lambda *args, **kwargs: payload)
    proposed, _, degraded = llm.repair_policy(
        legacy_spec(), target, [{"missing_rule": "max_cumulative_refund_cents"}]
    )
    assert proposed.rules.max_cumulative_refund_cents == 80000
    assert any("repair would weaken" in reason for reason in degraded)
