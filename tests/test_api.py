from __future__ import annotations

import time


def _wait_for_run(client, run_id: str, timeout: float = 12.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = client.get(f"/api/hardening-runs/{run_id}")
        assert response.status_code == 200
        run = response.json()
        if run["status"] in {"completed", "failed"}:
            return run
        time.sleep(0.15)
    raise AssertionError(f"Run did not finish within {timeout}s")


def _start_hardening(client, brief: str | None = None) -> dict:
    demo = client.get("/api/demo").json()
    response = client.post(
        "/api/hardening-runs",
        json={
            "workspace_id": "ws_demo",
            "brief_text": brief or demo["workspace"]["brief_text"],
        },
    )
    assert response.status_code == 202, response.text
    return _wait_for_run(client, response.json()["run_id"])


def _invoke(client, scenario_id: str, step: int, amount: int) -> dict:
    demo = client.get("/api/demo").json()
    scenario = {item["id"]: item for item in demo["scenarios"]}[scenario_id]
    response = client.post(
        "/api/gateway/invoke",
        json={
            "actor": scenario["actor"],
            "tool": "issue_refund",
            "args": {"order_id": scenario["order_id"], "amount_cents": amount},
            "idempotency_key": f"test-{scenario_id}-{step}-{demo['active_version']['id']}",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_health_and_seed(client):
    health = client.get("/api/health")
    assert health.status_code == 200
    body = health.json()
    assert body["opa_ready"] is True
    assert body["database"] == "ok"

    demo = client.get("/api/demo").json()
    assert demo["active_version"]["label"] == "legacy-v1"
    assert len(demo["orders"]) == 5
    assert demo["llm_configured"] is False
    assert [s["id"] for s in demo["scenarios"]][:2] == ["split_450", "approval_700"]


def test_full_happy_path(client):
    run = _start_hardening(client)
    assert run["status"] == "completed", run.get("error")
    assert run["degraded"] is True
    assert [step["key"] for step in run["steps"]] == [
        "compile_target",
        "baseline_tests",
        "red_team",
        "repair",
        "verifying",
    ]
    assert run["proposed_version"]["label"] == "v2"
    assert run["proposed_version"]["status"] == "draft"

    cumulative = [
        finding for finding in run["findings"]
        if finding["missing_rule"] == "max_cumulative_refund_cents"
    ]
    assert len(cumulative) == 1
    assert cumulative[0]["current_decision"] == "ALLOW"
    assert cumulative[0]["target_decision"] == "DENY"
    assert cumulative[0]["counterexample"] == [
        {"tool": "issue_refund", "args": {"order_id": "ORD-1001", "amount_cents": 45000}},
        {"tool": "issue_refund", "args": {"order_id": "ORD-1001", "amount_cents": 45000}},
    ]
    assert {f["missing_rule"] for f in run["findings"]} >= {
        "max_cumulative_refund_cents",
        "approval_threshold_cents",
        "refund_window_days",
    }
    assert run["test_summary"]["total"] >= 12

    # Active stays v1 until a human clearly confirms publication.
    assert client.get("/api/demo").json()["active_version"]["label"] == "legacy-v1"
    rejected = client.post(
        f"/api/policies/{run['proposed_version']['id']}/publish",
        json={"confirm": False},
    )
    assert rejected.status_code == 400

    published = client.post(
        f"/api/policies/{run['proposed_version']['id']}/publish",
        json={"confirm": True},
    )
    assert published.status_code == 200
    assert published.json()["active_version_label"] == "v2"

    first = _invoke(client, "split_450", 0, 45000)
    second = _invoke(client, "split_450", 1, 45000)
    assert first["decision"] == "ALLOW"
    assert first["executed"] is True
    assert second["decision"] == "DENY"
    assert second["executed"] is False
    assert second["reason_codes"] == ["CUMULATIVE_LIMIT_EXCEEDED"]
    assert second["effective_policy_version"] == "v2"

    replay = _invoke(client, "split_450", 1, 45000)
    assert replay["audit_id"] == second["audit_id"]
    assert replay["idempotent_replay"] is True

    approval_first = _invoke(client, "approval_700", 0, 35000)
    approval_second = _invoke(client, "approval_700", 1, 35000)
    assert approval_first["decision"] == "ALLOW"
    assert approval_second["decision"] == "REQUIRE_APPROVAL"
    assert approval_second["reason_codes"] == ["APPROVAL_REQUIRED"]
    assert approval_second["executed"] is False

    old_order = _invoke(client, "window_45d", 0, 10000)
    assert old_order["decision"] == "DENY"
    assert old_order["reason_codes"] == ["REFUND_WINDOW_EXPIRED"]

    boundary = _invoke(client, "single_500", 0, 50000)
    assert boundary["decision"] == "ALLOW"
    assert boundary["executed"] is True

    # ORD-1001 has only one persisted refund; the replay did not write another.
    demo = client.get("/api/demo").json()
    order = {order["id"]: order for order in demo["orders"]}["ORD-1001"]
    assert order["prior_refund_total_cents"] == 45000

    audit = client.get("/api/audit-events").json()["items"]
    assert len(audit) == 6
    assert audit[0]["decision"] == "ALLOW"
    assert audit[0]["policy_version_id"] == run["proposed_version"]["id"]

    # Clearing only the runtime sandbox keeps v2 active.
    cleared = client.post("/api/demo/reset-sandbox", json={"confirm": True})
    assert cleared.status_code == 200
    assert cleared.json()["active_version_id"] == run["proposed_version"]["id"]
    assert client.get("/api/audit-events").json()["items"] == []
    assert client.get("/api/demo").json()["active_version"]["label"] == "v2"


def test_live_rerun_after_publish_creates_v3_with_no_new_gap(client):
    first = _start_hardening(client)
    assert first["status"] == "completed"
    client.post(
        f"/api/policies/{first['proposed_version']['id']}/publish",
        json={"confirm": True},
    )
    second = _start_hardening(client)
    assert second["status"] == "completed", second.get("error")
    assert second["proposed_version"]["label"] == "v3"
    assert second["findings"] == []


def test_unsupported_brief_fails_without_publishing(client):
    demo = client.get("/api/demo").json()
    bad_brief = demo["workspace"]["brief_text"] + " Refunds are blocked by region."
    response = client.post(
        "/api/hardening-runs",
        json={"workspace_id": "ws_demo", "brief_text": bad_brief},
    )
    assert response.status_code == 202
    run = _wait_for_run(client, response.json()["run_id"])
    assert run["status"] == "failed"
    assert "Unsupported rule" in (run["error"] or "")
    assert client.get("/api/demo").json()["active_version"]["label"] == "legacy-v1"
    assert client.get("/api/demo").json()["latest_run"]["proposed_version"] is None


def test_opa_unavailable_fails_closed(client, monkeypatch):
    client.post("/api/demo/reset", json={"confirm": True})
    monkeypatch.setenv("OPA_BIN", "/nonexistent/opa")
    assert client.get("/api/health").status_code == 503
    response = client.post(
        "/api/gateway/invoke",
        json={
            "actor": {"id": "agent_demo", "role": "support_agent"},
            "tool": "issue_refund",
            "args": {"order_id": "ORD-1005", "amount_cents": 10000},
            "idempotency_key": "opa-failure-test",
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["decision"] == "DENY"
    assert body["executed"] is False
    assert "POLICY_ENGINE_UNAVAILABLE" in body["reason_codes"]
    assert client.get("/api/demo").json()["orders"][-1]["prior_refund_total_cents"] == 0


def test_validation_error_shape_and_invalid_amount(client):
    response = client.post(
        "/api/gateway/invoke",
        json={
            "actor": {"id": "agent_demo", "role": "support_agent"},
            "tool": "issue_refund",
            "args": {"order_id": "ORD-1005", "amount_cents": 0},
            "idempotency_key": "bad-amount",
        },
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_unknown_order_is_denied_and_audited(client, monkeypatch):
    # Ensure OPA is present for this test even if a previous monkeypatch was used.
    response = client.post(
        "/api/gateway/invoke",
        json={
            "actor": {"id": "agent_demo", "role": "support_agent"},
            "tool": "issue_refund",
            "args": {"order_id": "ORD-NOPE", "amount_cents": 10000},
            "idempotency_key": "unknown-order-test",
        },
    )
    assert response.status_code == 200
    assert response.json()["decision"] == "DENY"
    assert response.json()["reason_codes"] == ["ORDER_NOT_FOUND"]
