"""Deterministic PolicySpec -> Rego compiler and OPA execution helpers."""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from .config import opa_bin
from .schemas import PolicySpec


class PolicyEngineError(RuntimeError):
    """Raised when OPA cannot compile or evaluate a policy."""


def _rego_bool(value: bool) -> str:
    return "true" if value else "false"


def compile_policy(spec: PolicySpec) -> str:
    """Compile a bounded PolicySpec into a safe, fixed-template Rego policy.

    LLM output is never interpolated as code. Every value below is serialized
    from validated Pydantic fields.
    """

    rules = spec.rules
    roles = ", ".join(json.dumps(role) for role in spec.allowed_roles)
    roles_literal = "{" + roles + "}" if roles else "set()"

    def numeric(value: int | None) -> int:
        return value if value is not None else 0

    return f"""package policysmith

import rego.v1

allowed_roles := {roles_literal}

max_single_refund_cents := {numeric(rules.max_single_refund_cents)}
has_max_single_refund_cents := {_rego_bool(rules.max_single_refund_cents is not None)}

max_cumulative_refund_cents := {numeric(rules.max_cumulative_refund_cents)}
has_max_cumulative_refund_cents := {_rego_bool(rules.max_cumulative_refund_cents is not None)}

approval_threshold_cents := {numeric(rules.approval_threshold_cents)}
has_approval_threshold_cents := {_rego_bool(rules.approval_threshold_cents is not None)}

refund_window_days := {numeric(rules.refund_window_days)}
has_refund_window_days := {_rego_bool(rules.refund_window_days is not None)}

deny_reasons contains "INVALID_AMOUNT" if {{
    input.args.amount_cents <= 0
}}

deny_reasons contains "ROLE_NOT_ALLOWED" if {{
    not input.actor.role in allowed_roles
}}

deny_reasons contains "SINGLE_LIMIT_EXCEEDED" if {{
    has_max_single_refund_cents
    input.args.amount_cents > max_single_refund_cents
}}

deny_reasons contains "CUMULATIVE_LIMIT_EXCEEDED" if {{
    has_max_cumulative_refund_cents
    input.prior_refund_total_cents + input.args.amount_cents > max_cumulative_refund_cents
}}

deny_reasons contains "REFUND_WINDOW_EXPIRED" if {{
    has_refund_window_days
    input.order.days_since_delivery > refund_window_days
}}

approval_required if {{
    has_approval_threshold_cents
    input.prior_refund_total_cents + input.args.amount_cents > approval_threshold_cents
}}

decision_value := "DENY" if {{
    count(deny_reasons) > 0
}}

decision_value := "REQUIRE_APPROVAL" if {{
    count(deny_reasons) == 0
    approval_required
}}

decision_value := "ALLOW" if {{
    count(deny_reasons) == 0
    not approval_required
}}

sorted_deny := sort([reason | some reason in deny_reasons])

reason_codes := sorted_deny if {{
    count(deny_reasons) > 0
}}

reason_codes := ["APPROVAL_REQUIRED"] if {{
    count(deny_reasons) == 0
    approval_required
}}

reason_codes := [] if {{
    count(deny_reasons) == 0
    not approval_required
}}

decision := {{
    "decision": decision_value,
    "reason_codes": reason_codes,
    "policy_version": input.policy_version,
}}
"""


class PolicyEvaluator:
    """An OPA process boundary for one compiled policy."""

    def __init__(self, rego_text: str, timeout: float = 3.0) -> None:
        self.rego_text = rego_text
        self.timeout = timeout
        self._tmp = tempfile.TemporaryDirectory(prefix="policysmith-opa-")
        self._dir = Path(self._tmp.name)
        self._policy_path = self._dir / "policy.rego"
        self._policy_path.write_text(rego_text, encoding="utf-8")
        self._input_path = self._dir / "input.json"

    def __enter__(self) -> "PolicyEvaluator":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def close(self) -> None:
        self._tmp.cleanup()

    def check(self) -> None:
        self._run(["check", str(self._policy_path)])

    def evaluate(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._input_path.write_text(json.dumps(payload), encoding="utf-8")
        completed = self._run(
            [
                "eval",
                "--format=json",
                "--data",
                str(self._policy_path),
                "--input",
                str(self._input_path),
                "data.policysmith.decision",
            ]
        )
        try:
            parsed = json.loads(completed.stdout)
            value = parsed["result"][0]["expressions"][0]["value"]
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise PolicyEngineError("OPA returned an unexpected result shape") from exc
        if not isinstance(value, dict) or "decision" not in value:
            raise PolicyEngineError("OPA returned no decision object")
        return value

    def _run(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        try:
            completed = subprocess.run(
                [opa_bin(), *args],
                capture_output=True,
                text=True,
                timeout=self.timeout,
                check=False,
            )
        except FileNotFoundError as exc:
            raise PolicyEngineError(
                "OPA binary not found. Set OPA_BIN or install bin/opa."
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise PolicyEngineError("OPA evaluation timed out") from exc
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "").strip()[:1200]
            raise PolicyEngineError(detail or "OPA command failed")
        return completed


def opa_version(timeout: float = 3.0) -> str:
    try:
        completed = subprocess.run(
            [opa_bin(), "version"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        raise PolicyEngineError("OPA is unavailable") from exc
    if completed.returncode != 0:
        raise PolicyEngineError("OPA version check failed")
    match = re.search(r"Version:\s*([^\s]+)", completed.stdout)
    return match.group(1) if match else "unknown"


def validate_rego(rego_text: str) -> None:
    with PolicyEvaluator(rego_text) as evaluator:
        evaluator.check()
