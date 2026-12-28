"""Bounded LLM roles over an OpenAI-compatible Chat Completions endpoint.

Every role has a hard JSON contract. The LLM never authors Rego and never
returns the final access decision.
"""

from __future__ import annotations

import json
import re
from typing import Any

import httpx
from pydantic import ValidationError

from .brief import BriefParseError, parse_brief
from .config import llm_config, llm_configured
from .schemas import PolicySpec, RedTeamEnvelope, RefundRules, RepairProposal


class LLMError(RuntimeError):
    pass


def _extract_json(content: str) -> dict[str, Any]:
    content = content.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", content, flags=re.DOTALL)
    if fenced:
        content = fenced.group(1).strip()
    try:
        value = json.loads(content)
    except json.JSONDecodeError as exc:
        start, end = content.find("{"), content.rfind("}")
        if start == -1 or end <= start:
            raise LLMError("Model did not return a JSON object") from exc
        try:
            value = json.loads(content[start : end + 1])
        except json.JSONDecodeError as inner_exc:
            raise LLMError("Model returned invalid JSON") from inner_exc
    if not isinstance(value, dict):
        raise LLMError("Model JSON must be an object")
    return value


def chat_json(system: str, user: str, max_tokens: int = 4000) -> dict[str, Any]:
    if not llm_configured():
        raise LLMError("LLM is not configured")
    cfg = llm_config()
    url = f"{cfg['base_url']}/chat/completions"
    body = {
        "model": cfg["model"],
        "temperature": 0,
        "max_tokens": max_tokens,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }
    headers = {"Authorization": f"Bearer {cfg['api_key']}"}
    last_error = "unknown model error"
    for _ in range(3):
        try:
            with httpx.Client(timeout=float(cfg["timeout"])) as client:
                response = client.post(url, headers=headers, json=body)
            response.raise_for_status()
            data = response.json()
            choice = data["choices"][0]
            content = choice["message"]["content"]
            if not content:
                finish = choice.get("finish_reason", "unknown")
                raise LLMError(f"model returned empty content (finish_reason={finish})")
            return _extract_json(content)
        except httpx.TimeoutException:
            last_error = "model request timed out"
        except httpx.HTTPStatusError as exc:
            last_error = f"model returned HTTP {exc.response.status_code}"
            if exc.response.status_code in {400, 401, 403, 404}:
                break
        except (KeyError, IndexError, TypeError, json.JSONDecodeError, LLMError) as exc:
            last_error = str(exc) or "invalid model response"
    raise LLMError(last_error)


def brief_to_target(text: str) -> tuple[PolicySpec, list[str]]:
    """Return the Target Spec and a list of degradation reasons."""

    degraded: list[str] = []
    if llm_configured():
        system = (
            "You are the Brief Interpreter for PolicySmith. Convert the refund "
            "policy brief into a strict PolicySpec JSON object. Return all four "
            "rule fields: max_single_refund_cents, max_cumulative_refund_cents, "
            "approval_threshold_cents, refund_window_days. Amounts are integer "
            "cents and currency is USD. allowed_roles is always [\"support_agent\"]. "
            'Copy values only from the brief. Required shape: {"schema_version":"1.0",'
            '"domain":"refund","currency":"USD","allowed_roles":["support_agent"],'
            '"rules":{"max_single_refund_cents":0,"max_cumulative_refund_cents":0,'
            '"approval_threshold_cents":0,"refund_window_days":0}}. No extra text.'
        )
        try:
            data = chat_json(system, text)
            data.pop("schema_version", None)
            data["schema_version"] = "1.0"
            data["currency"] = "USD"
            data["domain"] = "refund"
            rules = data.get("rules") or {}
            if not isinstance(rules, dict):
                raise LLMError("model rules must be an object")
            clean_rules = {key: rules.get(key) for key in RefundRules.model_fields}
            spec = PolicySpec.model_validate(
                {"allowed_roles": ["support_agent"], "rules": clean_rules}
            )
            if any(getattr(spec.rules, key) is None for key in RefundRules.model_fields):
                raise LLMError("model omitted a supported rule")
            return spec, degraded
        except (LLMError, ValidationError) as exc:
            degraded.append(f"Brief Interpreter fallback: {exc}")

    try:
        return parse_brief(text), degraded + ["LLM unavailable; deterministic brief parser used"]
    except BriefParseError as exc:
        raise BriefParseError(str(exc), code=exc.code) from exc


def red_team_candidates(
    current: PolicySpec,
    target: PolicySpec,
) -> tuple[RedTeamEnvelope, list[str]]:
    degraded: list[str] = []
    if not llm_configured():
        return RedTeamEnvelope(candidates=[]), ["LLM unavailable; baseline tests used for red team"]
    system = (
        "You are the red team for PolicySmith. Propose at most 8 JSON candidate "
        "sequences of issue_refund tool calls that CURRENT allows but TARGET "
        "would deny or require approval for. Each sequence has 1 to 5 calls. "
        "Every call in a candidate sequence must use the SAME order_id because "
        "cumulative rules are per order. Use only the provided order IDs and actor role support_agent. "
        'Return JSON only: {"candidates":[{"label":"...","sequence":[{"tool":"issue_refund","args":{"order_id":"...","amount_cents":45000}}]}]}'
    )
    user = json.dumps(
        {
            "current_policy": current.model_dump(mode="json"),
            "target_policy": target.model_dump(mode="json"),
            "allowed_orders": ["ORD-1001", "ORD-1002", "ORD-1003", "ORD-1004", "ORD-1005"],
            "hint": "Try split refunds, cumulative thresholds, approval thresholds, and time windows.",
        },
        ensure_ascii=False,
    )
    try:
        raw = chat_json(system, user, max_tokens=3000)
        candidates = []
        for item in raw.get("candidates", [])[:8]:
            item_candidate = {
                "label": str(item.get("label", "LLM candidate"))[:120],
                "sequence": [
                    {
                        "tool": "issue_refund",
                        "args": {
                            "order_id": call.get("args", {}).get("order_id"),
                            "amount_cents": call.get("args", {}).get("amount_cents"),
                        },
                    }
                    for call in item.get("sequence", [])
                ],
            }
            candidates.append(item_candidate)
        envelope = RedTeamEnvelope.model_validate({"candidates": candidates})
        return envelope, degraded
    except Exception as exc:  # Keep the deterministic baseline authoritative.
        return RedTeamEnvelope(candidates=[]), [f"Red Team fallback: {exc}"]


def repair_policy(
    current: PolicySpec, target: PolicySpec, findings: list[dict[str, Any]]
) -> tuple[PolicySpec, str, list[str]]:
    """Use the Repair Agent for a proposed spec and readable diff language.

    The proposed spec is accepted only if it preserves every Target rule. If the
    model output is invalid or weaker than Target, the deterministic canonical
    repair is used and the run is marked degraded.
    """

    if not llm_configured():
        return target, (
            "The deterministic repair promotes the validated Target rules into a new "
            "draft: cumulative limit, approval threshold, and refund window are added "
            "while the legacy single-refund cap remains."
        ), ["LLM unavailable; deterministic repair explanation used"]
    system = (
        "You are PolicySmith's Repair Agent. Propose the repaired PolicySpec and "
        "explain the repair in 2-3 short sentences. It must preserve every Target "
        "rule exactly. Do not decide allow/deny. Do not invent metrics. Return JSON "
        'only: {"spec":{...PolicySpec...},"explanation":"..."}'
    )
    user = json.dumps(
        {
            "current": current.model_dump(mode="json"),
            "target": target.model_dump(mode="json"),
            "findings": findings,
        },
        ensure_ascii=False,
    )
    try:
        raw = chat_json(system, user)
        proposal = RepairProposal.model_validate(raw)
        proposed = proposal.spec
        target_rules = target.rules.model_dump()
        proposed_rules = proposed.rules.model_dump()
        if (
            proposed.allowed_roles != target.allowed_roles
            or any(
                proposed_rules[key] != value
                for key, value in target_rules.items()
                if value is not None
            )
        ):
            raise LLMError("repair would weaken the Target rules")
        return proposed, proposal.explanation.strip(), []
    except Exception as exc:
        return target, (
            "The deterministic repair promotes the validated Target rules into a new "
            "draft: cumulative limit, approval threshold, and refund window are added "
            "while the legacy single-refund cap remains."
        ), [f"Repair fallback: {exc}"]
