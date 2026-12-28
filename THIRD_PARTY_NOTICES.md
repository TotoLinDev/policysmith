# Third-Party Notices and Origin

PolicySmith is an original hackathon build. The core application code, agent/orchestration logic, prompt templates, policy compiler, tool-gateway implementation, and UI assets were authored during the December 1–31, 2026 submission window. No pre-existing commercial product is submitted as a new build.

The project uses the following third-party components. Exact Python versions are pinned in [`requirements.txt`](requirements.txt); exact frontend versions are pinned in [`frontend/package-lock.json`](frontend/package-lock.json).

## Runtime components

| Component | Use | Version / source | License |
|---|---|---|---|
| Open Policy Agent (OPA) | Deterministic Rego policy evaluation | v1.23.3, official release binary | Apache-2.0 |
| FastAPI | HTTP API | 0.169.1 | MIT |
| Uvicorn | ASGI server | 0.58.0 | BSD-3-Clause |
| Pydantic / pydantic-core | Schema validation | 2.14.4 / 2.50.5 | MIT |
| SQLAlchemy | SQLite persistence layer | 2.1.10 | MIT |
| SQLite | Embedded database | Python stdlib / official format | Public domain |
| httpx | Server-side model API client | 0.29.0 | BSD-3-Clause |
| React / React DOM | Browser UI | 19.3.1 | MIT |
| Vite | Frontend build tooling | 6.4.6 | MIT |
| Tailwind CSS | UI styling | 4.3.5 | MIT |
| lucide-react | Interface icons | 0.468.0 | ISC |
| TypeScript | Type checking | 5.9.3 | Apache-2.0 |

Development-only dependencies (for example pytest, @vitejs/plugin-react, and @tailwindcss/vite) are included in the lockfiles and are not required to understand the demo behavior.

## Model API

When configured through the environment, the app calls an OpenAI-compatible Chat Completions endpoint for three bounded roles:

1. Brief Interpreter: structured `PolicySpec` extraction.
2. Red Team: candidate `issue_refund` call sequences.
3. Repair Agent: a proposed spec that must preserve the validated Target rules, plus a human-readable explanation.

Local development validation used **DeepSeek `deepseek-flash`** through its OpenAI-compatible Chat Completions API. No provider credential is committed; configure `LLM_BASE_URL`, `LLM_API_KEY`, and `LLM_MODEL` in the deployment environment. With no model key, the app marks affected runs as deterministic fallback. No model provider is bundled with this repository.

## Data and hosted services

- Orders, users, refunds, and briefs are synthetic fixtures created in `app/seed.py`.
- No real payment processor, CRM, IAM, or customer data is connected.
- The demonstration never sends a real refund instruction.

## Check before submission

- [ ] Replace the model provider placeholder with the actual provider/model used.
- [ ] Verify every version in `requirements.txt` and `frontend/package-lock.json`.
- [ ] Keep OPA at the checksum pinned in `Dockerfile`.
- [ ] Confirm the deployed build uses the same code and policies demonstrated in the video.
- [ ] Confirm no API keys or private data are present in the repository, logs, browser storage, or screenshots.
