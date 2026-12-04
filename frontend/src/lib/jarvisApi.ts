export interface JarvisConnectionConfig {
  apiUrl: string;
  workspaceId: string;
  bearerToken: string;
}

export interface ReadinessResponse {
  status: string;
  core_state?: string;
  bus_running?: boolean;
}

export interface MissionSummary {
  mission_id: string;
  workspace_id: string;
  status: string;
  intent: string;
  updated_at: number;
  last_event_type: string;
  pending_action?: {
    tool?: string;
    reason?: string;
  } | null;
  last_output?: string | null;
}

export interface SystemStatusResponse {
  status: string;
  workspace_id: string;
  core_state: string;
  bus_running: boolean;
  llm: {
    router_active: boolean;
    providers: Array<{ role: string; name: string; model: string }>;
    workspace_usage: {
      calls?: number;
      prompt_tokens?: number;
      completion_tokens?: number;
      total_tokens?: number;
      failovers?: number;
      estimated_cost_usd?: number;
    };
  };
  skills: string[];
  mcp_servers: string[];
  mcp_tools: string[];
  capabilities?: string[];
  omnichannel?: {
    whatsapp_configured: boolean;
    owner_phone?: string;
    whitelist_count?: number;
    pending_count: number;
    copilot_default: boolean;
  };
}

export interface WhatsAppPolicy {
  owner_phone: string;
  whitelist_phones: string[];
  copilot_default: boolean;
  knowledge_workspace_id: string;
}

export interface WhatsAppPendingItem {
  item_id: string;
  kind: string;
  recipient_phone: string;
  proposed_reply: string;
  reason: string;
  workspace_id: string;
  user_id: string;
  mission_id: string;
  original_message: string;
  sender_name: string;
  created_at: number;
  status: string;
}

export interface WhatsAppStatusResponse {
  workspace_id: string;
  policy: WhatsAppPolicy;
  pending_count: number;
  pending: WhatsAppPendingItem[];
  proactive_monitor: Record<string, unknown>;
  bridge_url: string;
  bridge_health: Record<string, unknown> | null;
}

export interface OmnichannelCheckResponse {
  workspace_id: string;
  checked_at: number;
  unread_emails_count: number;
  urgent_emails_count: number;
  urgent_subjects: string[];
  drive_chunks_synced: number;
  owner_notified: boolean;
  alert_text: string;
  errors: string[];
}

export interface LoginResponse {
  access_token: string;
  token_type: string;
}

export interface LogoutResponse {
  status: string;
}

export interface WorkspaceRegisterResponse {
  workspace_id: string;
  status: string;
}

export interface MissionEventFrame {
  event_id: string;
  event_type: string;
  correlation_id: string;
  timestamp: number;
  workspace_id: string;
  payload: Record<string, unknown>;
}

async function readJsonOrThrow<T>(resp: Response): Promise<T> {
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    const detail = (data as { detail?: unknown }).detail;
    throw new Error(typeof detail === "string" ? detail : `HTTP ${resp.status}`);
  }
  return data as T;
}

function buildHeaders(cfg: JarvisConnectionConfig, extra?: Record<string, string>): Record<string, string> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    "X-Workspace-ID": cfg.workspaceId.trim(),
    ...extra,
  };
  const token = cfg.bearerToken.trim();
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  return headers;
}

export function normalizeBaseUrl(url: string): string {
  return url.trim().replace(/\/+$/, "");
}

export async function fetchReadiness(apiUrl: string): Promise<ReadinessResponse> {
  const resp = await fetch(`${normalizeBaseUrl(apiUrl)}/readyz`, { cache: "no-store" });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(typeof data.detail === "string" ? data.detail : `HTTP ${resp.status}`);
  }
  return data as ReadinessResponse;
}

export async function fetchSystemStatus(cfg: JarvisConnectionConfig): Promise<SystemStatusResponse> {
  const resp = await fetch(`${normalizeBaseUrl(cfg.apiUrl)}/api/v1/system/status`, {
    headers: buildHeaders(cfg),
    cache: "no-store",
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({}));
    throw new Error(typeof err.detail === "string" ? err.detail : `HTTP ${resp.status}`);
  }
  return (await resp.json()) as SystemStatusResponse;
}

export async function fetchMissions(cfg: JarvisConnectionConfig): Promise<MissionSummary[]> {
  const resp = await fetch(`${normalizeBaseUrl(cfg.apiUrl)}/api/v1/missions?limit=30`, {
    headers: buildHeaders(cfg),
    cache: "no-store",
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({}));
    throw new Error(typeof err.detail === "string" ? err.detail : `HTTP ${resp.status}`);
  }
  const body = (await resp.json()) as { missions?: MissionSummary[] };
  return body.missions ?? [];
}

export async function submitMission(
  cfg: JarvisConnectionConfig,
  intent: string,
  sessionId?: string,
  targetCapability?: string
): Promise<{ status: string; correlation_id: string }> {
  const metadata: Record<string, string> = { source: "web_console" };
  if (sessionId && sessionId.trim()) {
    metadata.session_id = sessionId.trim();
  }
  if (targetCapability && targetCapability.trim()) {
    metadata.target = targetCapability.trim();
  }
  const resp = await fetch(`${normalizeBaseUrl(cfg.apiUrl)}/api/v1/missions`, {
    method: "POST",
    headers: buildHeaders(cfg),
    body: JSON.stringify({ intent, metadata }),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({}));
    throw new Error(typeof err.detail === "string" ? err.detail : `HTTP ${resp.status}`);
  }
  return (await resp.json()) as { status: string; correlation_id: string };
}

export async function confirmMission(
  cfg: JarvisConnectionConfig,
  missionId: string,
  approved: boolean,
  reason?: string
): Promise<{ status: string; mission_id: string; text_output?: string }> {
  const resp = await fetch(`${normalizeBaseUrl(cfg.apiUrl)}/api/v1/missions/${encodeURIComponent(missionId)}/confirm`, {
    method: "POST",
    headers: buildHeaders(cfg),
    body: JSON.stringify({ approved, reason }),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({}));
    throw new Error(typeof err.detail === "string" ? err.detail : `HTTP ${resp.status}`);
  }
  return (await resp.json()) as { status: string; mission_id: string; text_output?: string };
}

export async function loginWithCredentials(
  apiUrl: string,
  username: string,
  password: string
): Promise<LoginResponse> {
  const resp = await fetch(`${normalizeBaseUrl(apiUrl)}/api/v1/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username: username.trim(), password }),
  });
  return readJsonOrThrow<LoginResponse>(resp);
}

export async function logoutSession(cfg: JarvisConnectionConfig): Promise<LogoutResponse> {
  const resp = await fetch(`${normalizeBaseUrl(cfg.apiUrl)}/api/v1/auth/logout`, {
    method: "POST",
    headers: buildHeaders(cfg),
  });
  return readJsonOrThrow<LogoutResponse>(resp);
}

export async function fetchWorkspaces(cfg: JarvisConnectionConfig): Promise<string[]> {
  const resp = await fetch(`${normalizeBaseUrl(cfg.apiUrl)}/api/v1/workspaces`, {
    headers: buildHeaders(cfg),
    cache: "no-store",
  });
  const body = await readJsonOrThrow<{ workspaces?: string[] }>(resp);
  return body.workspaces ?? [];
}

export async function registerWorkspace(
  cfg: JarvisConnectionConfig,
  workspaceId: string
): Promise<WorkspaceRegisterResponse> {
  const resp = await fetch(`${normalizeBaseUrl(cfg.apiUrl)}/api/v1/workspaces`, {
    method: "POST",
    headers: buildHeaders(cfg),
    body: JSON.stringify({ workspace_id: workspaceId.trim() }),
  });
  return readJsonOrThrow<WorkspaceRegisterResponse>(resp);
}

export async function fetchWhatsAppStatus(
  cfg: JarvisConnectionConfig,
  probeBridge = false
): Promise<WhatsAppStatusResponse> {
  const query = probeBridge ? "?probe_bridge=true" : "";
  const resp = await fetch(`${normalizeBaseUrl(cfg.apiUrl)}/api/v1/channels/whatsapp/status${query}`, {
    headers: buildHeaders(cfg),
    cache: "no-store",
  });
  return readJsonOrThrow<WhatsAppStatusResponse>(resp);
}

export async function updateWhatsAppPolicy(
  cfg: JarvisConnectionConfig,
  policy: Partial<WhatsAppPolicy>
): Promise<{ workspace_id: string; policy: WhatsAppPolicy }> {
  const resp = await fetch(`${normalizeBaseUrl(cfg.apiUrl)}/api/v1/channels/whatsapp/policy`, {
    method: "POST",
    headers: buildHeaders(cfg),
    body: JSON.stringify(policy),
  });
  return readJsonOrThrow<{ workspace_id: string; policy: WhatsAppPolicy }>(resp);
}

export async function decideWhatsAppPending(
  cfg: JarvisConnectionConfig,
  itemId: string,
  approved: boolean,
  reason = "",
  autoSend = true
): Promise<{ workspace_id: string; decision: Record<string, unknown>; pending: WhatsAppPendingItem[] }> {
  const resp = await fetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/channels/whatsapp/pending/${encodeURIComponent(itemId)}/decision`,
    {
      method: "POST",
      headers: buildHeaders(cfg),
      body: JSON.stringify({ approved, reason, auto_send: autoSend }),
    }
  );
  return readJsonOrThrow<{ workspace_id: string; decision: Record<string, unknown>; pending: WhatsAppPendingItem[] }>(resp);
}

export async function runOmnichannelCheck(
  cfg: JarvisConnectionConfig,
  payload: { drive_folder_id?: string; gmail_query?: string; notify_owner?: boolean; max_emails?: number } = {}
): Promise<OmnichannelCheckResponse> {
  const resp = await fetch(`${normalizeBaseUrl(cfg.apiUrl)}/api/v1/integrations/omnicanal/check`, {
    method: "POST",
    headers: buildHeaders(cfg),
    body: JSON.stringify(payload),
  });
  return readJsonOrThrow<OmnichannelCheckResponse>(resp);
}

export function openMissionWebSocket(
  cfg: JarvisConnectionConfig,
  missionId: string,
  onEvent: (frame: MissionEventFrame) => void,
  onError: (msg: string) => void
): WebSocket {
  const base = normalizeBaseUrl(cfg.apiUrl);
  const wsBase = base.startsWith("https://")
    ? base.replace(/^https:\/\//, "wss://")
    : base.replace(/^http:\/\//, "ws://");
  const params = new URLSearchParams({ workspace_id: cfg.workspaceId.trim() });
  if (cfg.bearerToken.trim()) {
    params.set("token", cfg.bearerToken.trim());
  }
  const socket = new WebSocket(`${wsBase}/api/v1/ws/missions/${encodeURIComponent(missionId)}?${params.toString()}`);
  socket.onmessage = (evt) => {
    try {
      const parsed = JSON.parse(evt.data) as MissionEventFrame;
      onEvent(parsed);
    } catch {
      onError("Evento WebSocket malformado recibido");
    }
  };
  socket.onerror = () => {
    onError("Error de conexión WebSocket con el stream de misión");
  };
  return socket;
}
