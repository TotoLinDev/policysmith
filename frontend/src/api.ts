import type {
  AuditEvent,
  DemoData,
  GatewayResult,
  HardeningRun,
  PolicyVersion,
} from "./types";

class ApiError extends Error {
  code: string;
  status: number;
  details?: unknown;

  constructor(message: string, status: number, code = "API_ERROR", details?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      ...init,
      headers: {
        "Content-Type": "application/json",
        ...(init?.headers ?? {}),
      },
    });
  } catch {
    throw new ApiError("Could not reach the PolicySmith API.", 0, "NETWORK_ERROR");
  }
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = payload?.error;
    throw new ApiError(
      error?.message ?? `Request failed (${response.status})`,
      response.status,
      error?.code ?? `HTTP_${response.status}`,
      error?.details,
    );
  }
  return payload as T;
}

export function describeError(error: unknown): string {
  if (error instanceof ApiError) {
    return error.message;
  }
  if (error instanceof Error) {
    return error.message;
  }
  return "Something went wrong. Please retry.";
}

export function getDemo(): Promise<DemoData> {
  return request("/api/demo");
}

export function getRun(runId: string): Promise<HardeningRun> {
  return request(`/api/hardening-runs/${runId}`);
}

export function createRun(brief: string, baseVersionId: string): Promise<{ run_id: string }> {
  return request("/api/hardening-runs", {
    method: "POST",
    body: JSON.stringify({
      workspace_id: "ws_demo",
      base_version_id: baseVersionId,
      brief_text: brief,
    }),
  });
}

export function publishVersion(versionId: string): Promise<{
  active_version_id: string;
  active_version_label: string;
}> {
  return request(`/api/policies/${versionId}/publish`, {
    method: "POST",
    body: JSON.stringify({ confirm: true }),
  });
}

export function invokeGateway(
  actor: { id: string; role: string },
  orderId: string,
  amountCents: number,
  idempotencyKey: string,
): Promise<GatewayResult> {
  return request("/api/gateway/invoke", {
    method: "POST",
    body: JSON.stringify({
      actor,
      tool: "issue_refund",
      args: { order_id: orderId, amount_cents: amountCents },
      idempotency_key: idempotencyKey,
    }),
  });
}

export function getAudit(): Promise<{ items: AuditEvent[] }> {
  return request("/api/audit-events?limit=200");
}

export function resetDemo(): Promise<{ active_version_label: string }> {
  return request("/api/demo/reset", {
    method: "POST",
    body: JSON.stringify({ confirm: true }),
  });
}

export function resetSandbox(): Promise<{ active_version_id: string }> {
  return request("/api/demo/reset-sandbox", {
    method: "POST",
    body: JSON.stringify({ confirm: true }),
  });
}
