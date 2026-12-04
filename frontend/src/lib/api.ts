import type { ActionRow, AgentStatus, Alert, ApproveResponse, AssistantRole, ChatResponse, PipelineTopics, Route, RouteAnalytics, SystemMetrics, Trip, VehicleDetail } from "@/types/transit";

export const API_URL = (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000").replace(/\/$/, "");

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

async function get<T>(path: string, params?: Record<string, string | number>): Promise<T> {
  const query = params ? "?" + new URLSearchParams(Object.entries(params).map(([k, v]) => [k, String(v)])).toString() : "";
  let response: Response;
  try {
    response = await fetch(`${API_URL}${path}${query}`, { cache: "no-store" });
  } catch {
    throw new ApiError(0, "Cannot reach the server. Is the API running on " + API_URL + "?");
  }
  if (!response.ok) {
    let detail = response.statusText;
    try {
      detail = (await response.json()).detail ?? detail;
    } catch {
      /* keep the status text */
    }
    throw new ApiError(response.status, typeof detail === "string" ? detail : "Request failed");
  }
  return (await response.json()) as T;
}

async function post<T>(path: string, body: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_URL}${path}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), cache: "no-store" });
  } catch {
    throw new ApiError(0, "Cannot reach the server. Is the API running on " + API_URL + "?");
  }
  if (!response.ok) {
    let detail: unknown = response.statusText;
    try {
      detail = (await response.json()).detail ?? detail;
    } catch {
      /* keep the status text */
    }
    // FastAPI sends a list of problems for an invalid request body; the assistant's own errors are plain sentences.
    throw new ApiError(response.status, typeof detail === "string" ? detail : "The request was not valid. Please check your question and try again.");
  }
  return (await response.json()) as T;
}

export const api = {
  agentStatus: () => get<AgentStatus>("/api/agent/status"),
  agentChat: (threadId: string, message: string, role: AssistantRole) => post<ChatResponse>("/api/agent/chat", { thread_id: threadId, message, role }),
  agentDecide: (threadId: string, decision: "approve" | "reject") => post<ApproveResponse>("/api/agent/approve", { thread_id: threadId, decision }),
  actions: (limit = 20) => get<ActionRow[]>("/api/agent/actions", { limit }),
  routes: () => get<Route[]>("/api/routes"),
  trip: (routeId: string, directionId: number, fromSeq: number, toSeq: number) =>
    get<Trip>("/api/trip", { route_id: routeId, direction_id: directionId, from_seq: fromSeq, to_seq: toSeq }),
  vehicle: (vehicleId: string) => get<VehicleDetail>(`/api/vehicles/${vehicleId}`),
  alerts: (limit = 50) => get<Alert[]>("/api/alerts", { limit }),
  analytics: (routeId: string, windows = 12) => get<RouteAnalytics>(`/api/routes/${routeId}/analytics`, { windows }),
  metrics: () => get<SystemMetrics>("/api/system/metrics"),
  pipelineTopics: () => get<PipelineTopics>("/api/pipeline/topics"),
};

export function liveSocketUrl(apiUrl: string = API_URL): string {
  return apiUrl.replace(/^http/, "ws") + "/ws/live";
}
