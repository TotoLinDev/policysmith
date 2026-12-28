"""Minimal PolicySmith service entry point.

Step 1 only verifies the FastAPI skeleton. Persistence, OPA, agents, and
policy endpoints are added in later steps.
"""

from fastapi import FastAPI


APP_VERSION = "0.1.0"

app = FastAPI(
    title="PolicySmith",
    version=APP_VERSION,
    description="Executable guardrails for AI agent tool calls.",
)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {
        "status": "ok",
        "service": "policysmith",
        "version": APP_VERSION,
    }

