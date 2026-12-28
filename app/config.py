"""Runtime configuration resolved from environment variables."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv


BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env", override=False)


def data_dir() -> Path:
    path = Path(os.getenv("POLICYSMITH_DATA_DIR", BASE_DIR / "data"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def database_url() -> str:
    return os.getenv("DATABASE_URL", f"sqlite:///{data_dir() / 'policysmith.db'}")


def opa_bin() -> str:
    configured = os.getenv("OPA_BIN")
    if configured:
        return configured
    local_binary = BASE_DIR / "bin" / "opa"
    if local_binary.exists():
        return str(local_binary)
    return "opa"


def llm_config() -> dict[str, str | float]:
    return {
        "base_url": os.getenv("LLM_BASE_URL", "").rstrip("/"),
        "api_key": os.getenv("LLM_API_KEY", ""),
        "model": os.getenv("LLM_MODEL", ""),
        "timeout": float(os.getenv("LLM_TIMEOUT_SECONDS", "20")),
    }


def llm_configured() -> bool:
    cfg = llm_config()
    return bool(cfg["base_url"] and cfg["api_key"] and cfg["model"])


def run_timeout_seconds() -> float:
    return float(os.getenv("RUN_TIMEOUT_SECONDS", "90"))
