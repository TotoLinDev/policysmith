# PolicySmith

**Executable guardrails for AI agent tool calls.**  
PolicySmith turns a written refund policy into deterministic code, finds a bypass with bounded red-team agents, and enforces only the human-approved version at the tool boundary.

**The principle: LLM proposes. OPA decides.**

[Live demo](https://policysmith-sm6d.onrender.com/) · [Demo video (2:45)]({{DEMO_VIDEO_URL}}) · [Devpost submission]({{DEVPOST_URL}}) · [Source](https://github.com/TotoLinDev/policysmith)

> Built for the Zyrelyx Global AI Hackathon. The demo uses synthetic orders and mock refunds only. No real payments, customers, or production systems are connected.

## The gap this fixes

A prompt can describe a refund policy. It cannot enforce one.

The demo starts with a realistic legacy guard: a support agent may issue at most **$500 per refund**. That sounds reasonable—until someone issues **two $450 refunds on the same order**. The legacy rule allows both. No model hallucination is needed; the **cumulative rule is missing**.

PolicySmith makes that gap visible, keeps the counterexample, and turns the repair into a policy version the tool gateway can enforce.

## What it does

- **Compile intent.** A Refund Guard brief becomes a structured `PolicySpec` and then deterministic OPA/Rego through a fixed-template compiler.
- **Find real gaps.** Three bounded LLM roles—**Brief Interpreter**, **Red Team**, and **Repair**—work with a deterministic system. Candidate call sequences run against both the Current and Target policies; a finding exists only when the actual OPA decisions differ.
- **Repair behind a human gate.** The system proposes a version with a cumulative cap, an approval threshold, and a refund window. A person must click **Publish**. The model cannot silently activate or deploy policy.
- **Enforce at the gateway.** Before `issue_refund` runs, the active policy is evaluated. The safe path allows the first $450 refund and denies the second with `CUMULATIVE_LIMIT_EXCEEDED`. A cumulative total over $600 within the $800 cap returns `REQUIRE_APPROVAL` and does not execute.
- **Leave evidence.** Policy versions, counterexamples, test results, gateway decisions, and audit IDs are inspectable.

## Demo story

| Step | What happens |
|---|---|
| 1 | Open **Refund Guard**. The full brief is visible beside Legacy v1. |
| 2 | **Run Hardening.** The pipeline compiles Target, runs baseline tests and Red Team candidates, generates findings, prepares Proposed v2, then verifies it. |
| 3 | Inspect **Cumulative refund limit missing**. Legacy allows both $450 calls; Target denies the second because $900 would exceed the $800 cap. |
| 4 | Review the v2 diff and publish it. A human confirmation is required. |
| 5 | In **Enforcement Sandbox**, rerun the two-$450 sequence under v2: first call **ALLOW**, second **DENY** with `CUMULATIVE_LIMIT_EXCEEDED`. |
| 6 | Run **two $350** refunds: the second reaches **REQUIRE_APPROVAL** (`APPROVAL_REQUIRED`) and does not write a refund. |
| 7 | Run the **45-day-old** order: **DENY** with `REFUND_WINDOW_EXPIRED`. |
| 8 | Open **Audit** and inspect the actor, request, reason, policy version, and audit ID for every gateway call. |

Use **Reset Sandbox** to clear mock runtime refunds/audit events while keeping the active version. Use **Reset Demo** to restore Legacy v1 and the full seed.

## Screenshots

![PolicySmith hardening report](docs/screenshots/hardening.png)

![PolicySmith enforcement sandbox](docs/screenshots/enforcement.png)

![PolicySmith audit trail](docs/screenshots/audit.png)

## Core features

- **Editable policy brief** for the supported Refund Guard rule schema.
- **PolicySpec** with amounts stored as integer cents and explicit rule fields.
- **Deterministic PolicySpec → Rego compiler**. The LLM never authors arbitrary Rego.
- **Current vs. Target evaluation**: each finding is backed by executable differences, not a model opinion.
- **Red Team Agent** for multi-step `issue_refund` sequences.
- **Repair Agent** for a proposed spec and human-readable diff; deterministic fallback is always available.
- **Human publication gate** with explicit confirmation; versions are immutable.
- **Runtime tool gateway** with server-side state, idempotency, reason codes, and fail-closed OPA behavior.
- **Audit and trace view** for all runtime decisions.
- **Deterministic fallback**: when no model is configured or the model output fails validation, the run is marked `degraded` and never silently claims LLM participation.

## Architecture and setup summary

```mermaid
flowchart LR
  U[Browser<br/>React + TypeScript] -->|HTTPS JSON / polling| API[FastAPI API]
  API --> DB[(SQLite<br/>versions / runs / audit)]
  API --> ORCH[Hardening Orchestrator]
  ORCH --> BRIEF[Brief Interpreter<br/>LLM]
  ORCH --> RED[Red Team Agent<br/>LLM]
  ORCH --> REPAIR[Repair Agent<br/>LLM]
  ORCH --> COMPILER[Deterministic<br/>PolicySpec → Rego]
  COMPILER --> OPA[OPA Runner]
  OPA --> CURRENT[Current Rego]
  OPA --> TARGET[Target Rego]
  API --> GW[Tool Gateway]
  GW --> OPA
  GW --> LEDGER[Mock Refund Ledger]
  GW --> AUDIT[(Decision Log)]
```

### Decision boundary

There is one authority for access decisions: **OPA/Rego**.

- The LLM roles have narrow JSON contracts and cannot return a final allow/deny verdict.
- LLM candidates are validated against the bounded schema; LLM output is never executed as Reg code.
- Policy versions cannot become active without an explicit human publish.
- The gateway reads order state, delivery time, and prior refunds from the server. Request bodies cannot spoof them.
- If OPA is unavailable, the gateway returns `DENY` and writes nothing.

### Hardening run

1. `POST /api/hardening-runs` creates a run and returns `run_id`; the browser polls `GET /api/hardening-runs/{run_id}`.
2. Brief Interpreter creates a TargetSpec. The deterministic compiler emits Target Rego.
3. Baseline tests and optional LLM-generated Red Team candidates run in isolated scenario snapshots.
4. Current and Target Rego are evaluated by OPA. Findings are the cases where they disagree.
5. Repair Agent proposes v2, preserving the Target rules; the compiler validates the resulting Rego.
6. The proposed version must pass deterministic verification before a person can publish it.
7. The gateway evaluates only the active version on each `issue_refund` request.

### Built stack

| Layer | Technology |
|---|---|
| Front end | React 19.3.1, TypeScript 5.9.3, Vite 6.4.6, Tailwind CSS 4.3.5, lucide-react 0.468.0 |
| Backend | Python 3.13 (3.12+ supported), FastAPI 0.169.1, Pydantic 2.14.4 |
| Data | SQLite, SQLAlchemy 2.1.10 |
| Policy engine | Open Policy Agent / Rego v1.23.3 |
| Agent orchestration | Bounded Python state machine; JSON-schema OpenAI-compatible chat completions |
| HTTP client | httpx 0.29.0 |
| Deployment | Single Docker container; FastAPI serves the built front end |
| Tests | pytest; API integration + deterministic LLM contract tests |

Exact dependency pins live in [`requirements.txt`](requirements.txt) and [`frontend/package-lock.json`](frontend/package-lock.json).

## Run locally

### Prerequisites

- Python **3.13** (3.12+ supported)
- Node.js **20+**
- OPA **v1.23.3**; download the pinned binary with the helper script
- Docker only if you want to test the production image

### Quick start

```bash
cd policysmith

# 1. Local OPA binary (pinned and checksum-verified by the script)
bash scripts/install_opa.sh

# 2. Python environment
uv venv --python 3.13 .venv
source .venv/bin/activate
uv pip install -r requirements.txt

# 3. Build the frontend
cd frontend
npm ci
npm run build
cd ..

# 4. Start the single origin API + UI
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open <http://127.0.0.1:8000>. API docs are at `/docs`. The app creates the SQLite database and seeds Legacy v1 on first boot.

If you do not have `uv`, the equivalent standard commands are:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### Local LLM mode

Without a model key, the app still works: it uses the deterministic Brief parser, baseline tests as the Red Team fallback, and the canonical repair. Affected runs show **deterministic fallback** and a `degraded=true` flag.

To enable the live model roles, create `.env` from `.env.example`:

```dotenv
LLM_BASE_URL=https://<provider>/v1
LLM_API_KEY=...
LLM_MODEL=<verified structured-output model>
LLM_TIMEOUT_SECONDS=20
RUN_TIMEOUT_SECONDS=90
```

The provider must expose an OpenAI-compatible `/chat/completions` endpoint and accept a `response_format: {"type":"json_object"}` request. Model output is always schema-validated; invalid or weaker output triggers the fallback rather than use in enforcement.

The local demo was exercised with **DeepSeek `deepseek-flash`** through its OpenAI-compatible API. No provider credential is committed; the provider remains environment-configurable for the hosted demo.

### Frontend-only development

```bash
# terminal 1: API
uvicorn app.main:app --host 127.0.0.1 --port 8000

# terminal 2: Vite dev server with /api proxy
cd frontend
npm run dev
```

Open <http://127.0.0.1:5173>.

### Tests

```bash
source .venv/bin/activate
pytest -q
```

The test suite covers the seeded demo, the full run → publish → gateway path, the three decision outcomes, idempotent replays, OPA fail-closed behavior, invalid input shape, unknown orders, reset-sandbox, and LLM contract fallbacks.

## Environment variables

Copy `.env.example` to `.env`. Never commit a real `.env`.

| Variable | Required | Purpose |
|---|---|---|
| `APP_ENV` | No | `development` or `production`; log/error detail policy. |
| `OPA_BIN` | No | OPA executable; default is this repo's `bin/opa` if present, else `opa` on `PATH`. |
| `LLM_BASE_URL` | No | OpenAI-compatible base URL including `/v1`; empty disables live model roles. |
| `LLM_API_KEY` | No | Server-side API key. Never sent to the browser or written to logs. |
| `LLM_MODEL` | No | Verified model ID with JSON output support. |
| `LLM_TIMEOUT_SECONDS` | No | Per-request model timeout; default 20. |
| `RUN_TIMEOUT_SECONDS` | No | Intended end-to-end hardening budget; default 90. |
| `MAX_RUNS_PER_10MIN_PER_IP` | No | Cost guard for live-LLM deployments; default 8. |
| `MAX_RUNS_PER_HOUR` | No | Global cost guard for live-LLM deployments; default 30. |
| `DATABASE_URL` | No | SQLAlchemy SQLite URL. Default: `sqlite:///<repo>/data/policysmith.db`. Docker: `sqlite:////data/policysmith.db`. |
| `POLICYSMITH_DATA_DIR` | No | Default local data directory when `DATABASE_URL` is unset. |
| `PORT` | No | Container port injected by the deployment platform; default 8000. |

## API at a glance

| Endpoint | Purpose |
|---|---|
| `GET /api/health` | Health; includes database status, OPA version/readiness, and whether live LLM is configured. Returns 503 when OPA is unavailable. |
| `GET /api/demo` | Workspace, active version, all versions, synthetic orders, scenarios, latest run. |
| `POST /api/hardening-runs` | Starts an async hardening run. Returns 202 and a `run_id`. One active run per workspace. |
| `GET /api/hardening-runs/{run_id}` | Polls status and retrieves findings, tests, proposed version, and explainability. |
| `POST /api/policies/{version_id}/publish` | Publishes a validated draft after `{ "confirm": true }`. Rejects stale runs and versions without a completed verification. |
| `POST /api/gateway/invoke` | Evaluates an `issue_refund` request before execution. Requires an idempotency key. |
| `GET /api/audit-events` | Returns gateway decisions newest-first. |
| `POST /api/demo/reset` | Restores all seed data, Legacy v1, and clears runtime logs. |
| `POST /api/demo/reset-sandbox` | Clears only runtime refunds and decision logs; keeps the active policy. |

### Tool request example

```bash
curl -sS -X POST http://127.0.0.1:8000/api/gateway/invoke \
  -H 'content-type: application/json' \
  -d '{
    "actor": {"id":"agent_demo","role":"support_agent"},
    "tool":"issue_refund",
    "args":{"order_id":"ORD-1001","amount_cents":45000},
    "idempotency_key":"demo-001"
  }'
```

With v2 active, the first call allows $450. Repeating the same order and amount with a new idempotency key returns `DENY` with `CUMULATIVE_LIMIT_EXCEEDED`.

## Seed data

All data is synthetic and relative to boot time.

| Order | Scenario |
|---|---|
| `ORD-1001` | Recent order, no prior refunds. The two-$450 sequence is the primary counterexample. |
| `ORD-1002` | Delivered 45 days ago; outside the 30-day refund window. |
| `ORD-1003` | Starts with a prior `$500` refund; a new `$400` request would exceed the cumulative cap. |
| `ORD-1004` | Fresh order for the two-$350 approval sequence. |
| `ORD-1005` | Fresh order for the inclusive `$500` boundary. |

## Docker and deployment

The `Dockerfile` builds the frontend in a Node stage, installs the pinned Linux OPA binary with checksum verification, installs Python dependencies, and serves the built UI from FastAPI.

```bash
docker build -t policysmith .
docker run --rm -p 8000:8000 \
  --env-file .env \
  policysmith
```

`render.yaml` describes a single Render web service using the Docker runtime. Add LLM environment variables in the Render dashboard; do not commit them. Without a persistent disk, SQLite resets on container replacement and the deterministic seed is recreated. That is acceptable for this single-session demo; a real deployment should use a managed database.

`GET /api/health` returns 503 if OPA is unavailable, so the platform health check fails closed.

## Known limitations and honest scope

- **One vertical:** refunds, USD, one initiating role (`support_agent`), and a bounded rule schema. Not a general IAM or policy language.
- **No real approval execution:** `REQUIRE_APPROVAL` stops execution. A manager approval token flow is intentionally not in this MVP.
- **No real payments:** all refunds are synthetic and written to a local mock ledger.
- **No formal proof:** the system enforces a bounded, tested rule subset; it does not claim “formally verified” or “100% secure.”
- **LLM mode needs a provider:** no provider is bundled. Without a key the product runs in clearly labeled deterministic fallback. A small local model may be too weak for strict JSON contracts; the fallback is designed for that case.
- **Scale:** SQLite and in-process background runs target a single-instance demo. A production build would add PostgreSQL, a durable job queue, and multi-instance-safe scheduling.
- **No PII:** only synthetic customers, orders, and refunds are present.
- **Out-of-scope capabilities:** arbitrary Rego editing, other databases/connectors, multi-tenant SSO/RBAC, and native mobile apps are not included.

See [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) for component versions, licenses, model-provider placeholders, and the original-work statement.

## Team and roles

| Person | Role |
|---|---|
| **LIN Wanzhou** | Solo builder — product definition, architecture, backend, frontend, QA, demo recording, documentation, submission. |

## Links

- **Live demo:** https://policysmith-sm6d.onrender.com/
- **Demo video (2:45):** {{DEMO_VIDEO_URL}}
- **Devpost:** {{DEVPOST_URL}}
- **Architecture and setup:** this README

## What's next

1. Complete manager approval with scoped, replay-resistant approval tokens.
2. Add more agent tools and policy templates while preserving one deterministic decision layer.
3. Add shareable evidence reports, policy import/export, and audit search.
4. Add PostgreSQL, durable run workers, SSO/RBAC, and retention controls for real enterprise deployments.
