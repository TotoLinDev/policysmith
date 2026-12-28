# PolicySmith

> Step 1 skeleton: the service currently exposes only `GET /api/health`.
> Product documentation will be completed in a later step.

## Local development

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Health check:

```bash
curl -sS http://127.0.0.1:8000/api/health
```

