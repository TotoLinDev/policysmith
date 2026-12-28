"""Deterministic parser for the bounded Refund Guard policy brief."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from .schemas import PolicySpec, RefundRules


class BriefParseError(ValueError):
    """Raised when the brief is unsupported or ambiguous."""

    def __init__(self, message: str, code: str = "needs_confirmation") -> None:
        super().__init__(message)
        self.code = code


UNSUPPORTED_TERMS = (
    "region",
    "country",
    "vip",
    "coupon",
    "customer tier",
    "tier",
    "payment method",
    "currency",
    "daily",
    "weekly",
    "per hour",
    "hours",
)


def _dollars_to_cents(token: str) -> int:
    try:
        amount = Decimal(token.replace(",", ""))
    except InvalidOperation as exc:
        raise BriefParseError(f"Could not parse amount ${token}.") from exc
    if amount <= 0 or amount > Decimal("1000000"):
        raise BriefParseError(f"Amount ${token} is outside the supported range.")
    cents = amount * 100
    if cents != cents.to_integral_value():
        raise BriefParseError(f"Amount ${token} has more than two decimal places.")
    return int(cents)


def parse_brief(text: str) -> PolicySpec:
    """Parse the supported English refund-policy phrases.

    This parser is both the no-LLM fallback and the guardrail for custom demo
    edits. Unsupported language must fail loudly rather than being ignored.
    """

    normalized = " ".join(text.split())
    lowered = normalized.lower()

    for term in UNSUPPORTED_TERMS:
        if term in lowered:
            raise BriefParseError(
                f'Unsupported rule mention “{term}”. The MVP supports the four '
                "refund limits shown in the sample brief.",
                code="unsupported_rule",
            )

    role_match = re.search(
        r"only\s+([a-z][a-z0-9_]*)\s+may\s+issue\s+refunds?",
        normalized,
        flags=re.IGNORECASE,
    )
    single_match = re.search(
        r"single\s+refund\s+must\s+not\s+exceed\s+\$([\d,]+(?:\.\d{1,2})?)",
        normalized,
        flags=re.IGNORECASE,
    )
    cumulative_match = re.search(
        r"total\s+refunds\s+for\s+the\s+same\s+order\s+must\s+not\s+exceed\s+\$([\d,]+(?:\.\d{1,2})?)",
        normalized,
        flags=re.IGNORECASE,
    )
    approval_match = re.search(
        r"cumulative\s+refunded\s+amount\s+above\s+\$([\d,]+(?:\.\d{1,2})?)\s+requires?\s+manager\s+approval",
        normalized,
        flags=re.IGNORECASE,
    )
    window_match = re.search(
        r"within\s+(\d+)\s+days?\s+after\s+delivery",
        normalized,
        flags=re.IGNORECASE,
    )

    missing = [
        label
        for label, match in (
            ("allowed role", role_match),
            ("single-refund limit", single_match),
            ("cumulative refund limit", cumulative_match),
            ("manager approval threshold", approval_match),
            ("refund window", window_match),
        )
        if match is None
    ]
    if missing:
        raise BriefParseError(
            "The brief must define: " + ", ".join(missing) + ".",
            code="needs_confirmation",
        )

    assert role_match and single_match and cumulative_match and approval_match and window_match
    role = role_match.group(1).lower()
    if role != "support_agent":
        raise BriefParseError(
            "The MVP only supports support_agent as the initiating role.",
            code="unsupported_rule",
        )

    window_days = int(window_match.group(1))
    if not 1 <= window_days <= 3650:
        raise BriefParseError("The refund window must be between 1 and 3650 days.")

    rules = RefundRules(
        max_single_refund_cents=_dollars_to_cents(single_match.group(1)),
        max_cumulative_refund_cents=_dollars_to_cents(cumulative_match.group(1)),
        approval_threshold_cents=_dollars_to_cents(approval_match.group(1)),
        refund_window_days=window_days,
    )
    if rules.approval_threshold_cents > rules.max_cumulative_refund_cents:
        raise BriefParseError(
            "The manager-approval threshold cannot exceed the cumulative refund limit."
        )

    return PolicySpec(
        currency="USD",
        allowed_roles=[role],
        rules=rules,
    )
