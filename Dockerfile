FROM node:22-bookworm-slim AS frontend

WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim

ARG OPA_VERSION=v1.23.3
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    APP_ENV=production \
    OPA_BIN=/usr/local/bin/opa \
    DATABASE_URL=sqlite:////data/policysmith.db

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*

# Render/Fly default Linux containers are amd64. Pin and verify the binary.
RUN curl -fsSL \
      -o /usr/local/bin/opa \
      "https://github.com/open-policy-agent/opa/releases/download/${OPA_VERSION}/opa_linux_amd64_static" \
    && chmod +x /usr/local/bin/opa \
    && echo "eb9f15fa31dcef64b0becae753dbd3e27ec6fe7641748614d4ea7903af50bd1c  /usr/local/bin/opa" \
       | sha256sum -c - \
    && opa version

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY --from=frontend /build/frontend/dist ./frontend/dist

RUN mkdir -p /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD curl -fsS "http://127.0.0.1:${PORT:-8000}/api/health" || exit 1

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
