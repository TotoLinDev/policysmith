"""Pydantic request/response schemas."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class RefundRules(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_single_refund_cents: int | None = Field(default=None, ge=1, le=100_000_000)
    max_cumulative_refund_cents: int | None = Field(default=None, ge=1, le=100_000_000)
    approval_threshold_cents: int | None = Field(default=None, ge=1, le=100_000_000)
    refund_window_days: int | None = Field(default=None, ge=1, le=3650)


class PolicySpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = "1.0"
    domain: Literal["refund"] = "refund"
    currency: Literal["USD"] = "USD"
    allowed_roles: list[str] = Field(default_factory=lambda: ["support_agent"], min_length=1)
    rules: RefundRules


class Actor(BaseModel):
    id: str = Field(min_length=1, max_length=100)
    role: str = Field(min_length=1, max_length=100)


class RefundArgs(BaseModel):
    order_id: str = Field(min_length=1, max_length=64)
    amount_cents: int = Field(gt=0, le=100_000_000)


class ToolCall(BaseModel):
    tool: Literal["issue_refund"] = "issue_refund"
    args: RefundArgs


class GatewayRequest(BaseModel):
    actor: Actor
    tool: Literal["issue_refund"]
    args: RefundArgs
    idempotency_key: str = Field(min_length=3, max_length=200)

    @field_validator("idempotency_key")
    @classmethod
    def non_blank_key(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("idempotency_key must not be blank")
        return value.strip()


class HardeningRunCreate(BaseModel):
    workspace_id: str = "ws_demo"
    base_version_id: str | None = None
    brief_text: str = Field(min_length=20, max_length=8000)


class ConfirmRequest(BaseModel):
    confirm: bool


class RedTeamCandidate(BaseModel):
    label: str = "Red-team candidate"
    sequence: list[ToolCall] = Field(min_length=1, max_length=5)


class RedTeamEnvelope(BaseModel):
    candidates: list[RedTeamCandidate] = Field(default_factory=list)


class RepairProposal(BaseModel):
    spec: PolicySpec
    explanation: str = ""
