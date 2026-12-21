export interface JarvisConnectionConfig {
  apiUrl: string;
  workspaceId: string;
  bearerToken: string;
  userId?: string;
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

export interface WhatsAppBridgeHealth {
  status?: string;
  bridge_status?: string;
  connected?: boolean;
  qr?: string | null;
  qr_data_url?: string | null;
  qr_ascii?: string | null;
  user?: { id?: string; name?: string } | null;
  lastError?: string | null;
  error?: string;
  code?: number;
  [key: string]: unknown;
}

export interface ProactiveMonitorState {
  running?: boolean;
  interval_seconds?: number;
  seen_email_count?: number;
  last_result?: Record<string, unknown> | null;
  [key: string]: unknown;
}

export interface WhatsAppStatusResponse {
  workspace_id: string;
  policy: WhatsAppPolicy;
  pending_count: number;
  pending: WhatsAppPendingItem[];
  proactive_monitor: ProactiveMonitorState;
  bridge_url: string;
  bridge_health: WhatsAppBridgeHealth | null;
}

export interface ProactiveMonitorStatusResponse {
  workspace_id?: string;
  action?: string;
  running: boolean;
  interval_seconds?: number;
  seen_email_count?: number;
  last_result?: Record<string, unknown> | null;
}

export interface SystemBackupItem {
  filename: string;
  path: string;
  size_bytes: number;
  created_at: number;
  integrity_ok: boolean;
}

export interface SystemBackupsResponse {
  workspace_id: string;
  scheduler: {
    running: boolean;
    interval_seconds?: number;
    last_backup_at?: number | null;
    last_backup_file?: string | null;
    last_error?: string | null;
  };
  backups: SystemBackupItem[];
}

export interface CreateBackupResponse {
  workspace_id: string;
  backup_file: string;
  path: string;
  integrity_ok: boolean;
  scheduler: SystemBackupsResponse["scheduler"];
  backups: SystemBackupItem[];
}

export interface DeepHealthProbe {
  component: string;
  status: string;
  latency_ms: number;
  details?: Record<string, unknown>;
}

export interface DeepHealthResponse {
  workspace_id: string;
  status: string;
  checked_at: number;
  probes: DeepHealthProbe[];
}

export interface WhatsAppBridgeControlResponse {
  status?: string;
  action?: string;
  bridge_status?: string;
  connected?: boolean;
  qr_data_url?: string | null;
  message?: string;
  [key: string]: unknown;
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
  csrf_token?: string;
  user_id?: string;
  username?: string;
  personal_local_mode?: boolean;
}

export interface AuthSessionResponse {
  authenticated: boolean;
  auth_enabled: boolean;
  personal_local_mode?: boolean;
  user_id?: string;
  username?: string;
  role?: string;
  permissions?: string[];
  csrf_token?: string;
}

export interface WsTicketResponse {
  ticket: string;
  expires_in: number;
  workspace_id: string;
  mission_id?: string | null;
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

export interface SessionSummary {
  session_id: string;
  turn_count: number;
  updated_at: number;
  preview: string;
}

export interface SessionTurn {
  role: string;
  content: string;
  timestamp?: number;
}

export interface MemoryEntry {
  memory_id: string;
  workspace_id?: string;
  memory_type?: string;
  content: string;
  lifecycle_state?: string;
  tags?: string[];
  timestamp?: number;
  score?: number;
}

export interface SkillCatalogItem {
  skill_id?: string;
  name: string;
  description: string;
  allowed_tools?: string[];
  requires_confirmation?: boolean;
  instructions?: string;
  source_path?: string | null;
}

export interface SkillsCatalogResponse {
  skills: SkillCatalogItem[];
  mcp_servers?: string[];
  mcp_tools?: string[];
  capabilities?: string[];
}

export interface GoogleStatusResponse {
  configured: boolean;
  auth_source: "oauth_vault" | "env" | "cli" | "none" | string;
  connected_email: string;
  has_client_credentials: boolean;
  gmail_cli_available: boolean;
  gdrive_cli_available: boolean;
  redirect_uri: string;
}

export interface GoogleOAuthStartResponse {
  authorization_url: string;
  state: string;
  redirect_uri: string;
}

export interface GmailMessageItem {
  id?: string;
  message_id?: string;
  threadId?: string;
  subject?: string;
  from?: string;
  sender?: string;
  date?: string;
  snippet?: string;
  body?: string;
  unread?: boolean;
  labels?: string[];
  [key: string]: unknown;
}

export interface GmailMessagesResponse {
  messages: GmailMessageItem[];
  source?: string;
  count?: number;
  error?: string;
}

export interface DriveFileItem {
  id: string;
  name: string;
  mimeType?: string;
  mime_type?: string;
  modifiedTime?: string;
  modified_time?: string;
  size?: string | number;
  webViewLink?: string;
  web_view_link?: string;
  parents?: string[];
  [key: string]: unknown;
}

export interface DriveFilesResponse {
  files: DriveFileItem[];
  source?: string;
  count?: number;
  error?: string;
}

let _cachedCsrfToken = "";

export function setCsrfToken(token: string | null | undefined): void {
  _cachedCsrfToken = (token || "").trim();
}

export function getCsrfToken(): string {
  if (_cachedCsrfToken) return _cachedCsrfToken;
  if (typeof document !== "undefined" && document.cookie) {
    const match = document.cookie
      .split(";")
      .map((c) => c.trim())
      .find((c) => c.startsWith("jarvis_csrf="));
    if (match) {
      return decodeURIComponent(match.slice("jarvis_csrf=".length));
    }
  }
  return "";
}

export function isSafeHttpUrl(raw: string | null | undefined): boolean {
  const value = (raw || "").trim();
  if (!value) return false;
  try {
    const parsed = new URL(value);
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
}

export function getUrlOriginSafe(raw: string | null | undefined): string | null {
  const value = (raw || "").trim();
  if (!value) return null;
  try {
    return new URL(value).origin;
  } catch {
    return null;
  }
}

export class JarvisApiError extends Error {
  readonly status: number;
  readonly url: string;

  constructor(message: string, status: number, url = "") {
    super(message);
    this.name = "JarvisApiError";
    this.status = status;
    this.url = url;
  }
}

export function isAuthHttpError(err: unknown): err is JarvisApiError {
  return err instanceof JarvisApiError && (err.status === 401 || err.status === 403);
}

export interface AuthErrorEvent {
  status: number;
  detail: string;
  url: string;
}

type AuthErrorListener = (event: AuthErrorEvent) => void;
const _authErrorListeners = new Set<AuthErrorListener>();

export function subscribeAuthError(listener: AuthErrorListener): () => void {
  _authErrorListeners.add(listener);
  return () => {
    _authErrorListeners.delete(listener);
  };
}

function notifyAuthError(status: number, detail: string, url: string): void {
  if (status === 401) {
    setCsrfToken("");
  }
  for (const listener of _authErrorListeners) {
    try {
      listener({ status, detail, url });
    } catch {
      // ignore listener errors
    }
  }
}

async function readJsonOrThrow<T>(
  resp: Response,
  options: { notifyAuth?: boolean } = {}
): Promise<T> {
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    const detail = (data as { detail?: unknown; message?: unknown }).detail ?? (data as { message?: unknown }).message;
    const message = typeof detail === "string" && detail.trim() ? detail : `HTTP ${resp.status}`;
    if (options.notifyAuth !== false && (resp.status === 401 || resp.status === 403)) {
      notifyAuthError(resp.status, message, resp.url || "");
    }
    throw new JarvisApiError(message, resp.status, resp.url || "");
  }
  return data as T;
}

function buildHeaders(
  cfg: JarvisConnectionConfig,
  extra?: Record<string, string>,
  includeCsrf = false
): Record<string, string> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    "X-Workspace-ID": cfg.workspaceId.trim(),
    ...extra,
  };
  const uid = cfg.userId?.trim();
  if (uid && !headers["X-User-ID"]) {
    headers["X-User-ID"] = uid;
  }
  const token = cfg.bearerToken.trim();
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  if (includeCsrf && !headers["X-CSRF-Token"]) {
    const csrf = getCsrfToken();
    if (csrf) {
      headers["X-CSRF-Token"] = csrf;
    }
  }
  return headers;
}

function apiFetch(
  url: string,
  init: RequestInit = {},
  cfg?: JarvisConnectionConfig,
  extraHeaders?: Record<string, string>
): Promise<Response> {
  const method = (init.method || "GET").toUpperCase();
  const isMutating = method !== "GET" && method !== "HEAD" && method !== "OPTIONS";
  const headers = cfg
    ? buildHeaders(cfg, extraHeaders, isMutating)
    : {
        ...(init.headers as Record<string, string> | undefined),
        ...(isMutating && getCsrfToken() ? { "X-CSRF-Token": getCsrfToken() } : {}),
      };
  return fetch(url, {
    ...init,
    headers,
    credentials: "include",
  });
}

export function normalizeBaseUrl(url: string): string {
  return url.trim().replace(/\/+$/, "");
}

export async function fetchReadiness(apiUrl: string, signal?: AbortSignal): Promise<ReadinessResponse> {
  const resp = await fetch(`${normalizeBaseUrl(apiUrl)}/readyz`, {
    cache: "no-store",
    credentials: "include",
    signal,
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(typeof data.detail === "string" ? data.detail : `HTTP ${resp.status}`);
  }
  return data as ReadinessResponse;
}

export async function fetchAuthSession(
  apiUrl: string,
  bearerToken = "",
  signal?: AbortSignal
): Promise<AuthSessionResponse> {
  const headers: Record<string, string> = {};
  if (bearerToken.trim()) {
    headers["Authorization"] = `Bearer ${bearerToken.trim()}`;
  }
  const resp = await fetch(`${normalizeBaseUrl(apiUrl)}/api/v1/auth/session`, {
    headers,
    cache: "no-store",
    credentials: "include",
    signal,
  });
  if (resp.status === 401 || resp.status === 403) {
    setCsrfToken("");
    return { authenticated: false, auth_enabled: true };
  }
  const body = await readJsonOrThrow<AuthSessionResponse>(resp, { notifyAuth: false });
  if (body.csrf_token) {
    setCsrfToken(body.csrf_token);
  }
  return body;
}

export async function requestWsTicket(
  cfg: JarvisConnectionConfig,
  missionId?: string,
  signal?: AbortSignal
): Promise<WsTicketResponse> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/auth/ws-ticket`,
    {
      method: "POST",
      body: JSON.stringify({
        workspace_id: cfg.workspaceId.trim(),
        mission_id: missionId?.trim() || undefined,
      }),
      signal,
    },
    cfg
  );
  return readJsonOrThrow<WsTicketResponse>(resp);
}

export async function fetchSystemStatus(
  cfg: JarvisConnectionConfig,
  signal?: AbortSignal
): Promise<SystemStatusResponse> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/system/status`,
    { cache: "no-store", signal },
    cfg
  );
  return readJsonOrThrow<SystemStatusResponse>(resp);
}

export async function fetchMissions(
  cfg: JarvisConnectionConfig,
  signal?: AbortSignal
): Promise<MissionSummary[]> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/missions?limit=30`,
    { cache: "no-store", signal },
    cfg
  );
  const body = await readJsonOrThrow<{ missions?: MissionSummary[] }>(resp);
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
    metadata.requested_capability = targetCapability.trim();
  }
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/missions`,
    {
      method: "POST",
      body: JSON.stringify({ intent, metadata }),
    },
    cfg
  );
  return readJsonOrThrow<{ status: string; correlation_id: string }>(resp);
}

export async function confirmMission(
  cfg: JarvisConnectionConfig,
  missionId: string,
  approved: boolean,
  reason?: string
): Promise<{ status: string; mission_id: string; text_output?: string }> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/missions/${encodeURIComponent(missionId)}/confirm`,
    {
      method: "POST",
      body: JSON.stringify({ approved, reason }),
    },
    cfg
  );
  return readJsonOrThrow<{ status: string; mission_id: string; text_output?: string }>(resp);
}

export async function loginWithCredentials(
  apiUrl: string,
  username: string,
  password: string
): Promise<LoginResponse> {
  const resp = await fetch(`${normalizeBaseUrl(apiUrl)}/api/v1/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    credentials: "include",
    body: JSON.stringify({ username: username.trim(), password }),
  });
  const data = await readJsonOrThrow<LoginResponse>(resp, { notifyAuth: false });
  if (data.csrf_token) {
    setCsrfToken(data.csrf_token);
  }
  return data;
}

export async function logoutSession(cfg: JarvisConnectionConfig): Promise<LogoutResponse> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/auth/logout`,
    { method: "POST" },
    cfg
  );
  const res = await readJsonOrThrow<LogoutResponse>(resp, { notifyAuth: false });
  setCsrfToken("");
  return res;
}

export async function fetchWorkspaces(
  cfg: JarvisConnectionConfig,
  signal?: AbortSignal
): Promise<string[]> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/workspaces`,
    { cache: "no-store", signal },
    cfg
  );
  const body = await readJsonOrThrow<{ workspaces?: string[] }>(resp, {
    notifyAuth: resp.status === 401,
  });
  return body.workspaces ?? [];
}

export async function registerWorkspace(
  cfg: JarvisConnectionConfig,
  workspaceId: string
): Promise<WorkspaceRegisterResponse> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/workspaces`,
    {
      method: "POST",
      body: JSON.stringify({ workspace_id: workspaceId.trim() }),
    },
    cfg
  );
  return readJsonOrThrow<WorkspaceRegisterResponse>(resp);
}

export async function fetchWhatsAppStatus(
  cfg: JarvisConnectionConfig,
  probeBridge = false
): Promise<WhatsAppStatusResponse> {
  const query = probeBridge ? "?probe_bridge=true" : "";
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/channels/whatsapp/status${query}`,
    { cache: "no-store" },
    cfg
  );
  return readJsonOrThrow<WhatsAppStatusResponse>(resp);
}

export async function controlWhatsAppBridge(
  cfg: JarvisConnectionConfig,
  action: "reconnect" | "logout"
): Promise<WhatsAppBridgeControlResponse> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/channels/whatsapp/bridge/${action}`,
    { method: "POST" },
    cfg
  );
  return readJsonOrThrow<WhatsAppBridgeControlResponse>(resp);
}

export async function updateWhatsAppPolicy(
  cfg: JarvisConnectionConfig,
  policy: Partial<WhatsAppPolicy>
): Promise<{ workspace_id: string; policy: WhatsAppPolicy }> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/channels/whatsapp/policy`,
    { method: "POST", body: JSON.stringify(policy) },
    cfg
  );
  return readJsonOrThrow<{ workspace_id: string; policy: WhatsAppPolicy }>(resp);
}

export async function decideWhatsAppPending(
  cfg: JarvisConnectionConfig,
  itemId: string,
  approved: boolean,
  reason = "",
  autoSend = true
): Promise<{ workspace_id: string; decision: Record<string, unknown>; pending: WhatsAppPendingItem[] }> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/channels/whatsapp/pending/${encodeURIComponent(itemId)}/decision`,
    { method: "POST", body: JSON.stringify({ approved, reason, auto_send: autoSend }) },
    cfg
  );
  return readJsonOrThrow<{ workspace_id: string; decision: Record<string, unknown>; pending: WhatsAppPendingItem[] }>(resp);
}

export async function runOmnichannelCheck(
  cfg: JarvisConnectionConfig,
  payload: { drive_folder_id?: string; gmail_query?: string; notify_owner?: boolean; max_emails?: number } = {}
): Promise<OmnichannelCheckResponse> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/integrations/omnicanal/check`,
    { method: "POST", body: JSON.stringify(payload) },
    cfg
  );
  return readJsonOrThrow<OmnichannelCheckResponse>(resp);
}

export async function controlProactiveMonitor(
  cfg: JarvisConnectionConfig,
  action: "start" | "stop"
): Promise<ProactiveMonitorStatusResponse> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/integrations/omnicanal/monitor/${action}`,
    { method: "POST" },
    cfg
  );
  return readJsonOrThrow<ProactiveMonitorStatusResponse>(resp);
}

export async function fetchSystemBackups(cfg: JarvisConnectionConfig): Promise<SystemBackupsResponse> {
  const resp = await apiFetch(`${normalizeBaseUrl(cfg.apiUrl)}/api/v1/system/backups`, { cache: "no-store" }, cfg);
  return readJsonOrThrow<SystemBackupsResponse>(resp);
}

export async function createSystemBackup(cfg: JarvisConnectionConfig): Promise<CreateBackupResponse> {
  const resp = await apiFetch(`${normalizeBaseUrl(cfg.apiUrl)}/api/v1/system/backups`, { method: "POST" }, cfg);
  return readJsonOrThrow<CreateBackupResponse>(resp);
}

export async function fetchDeepHealth(cfg: JarvisConnectionConfig): Promise<DeepHealthResponse> {
  const resp = await apiFetch(`${normalizeBaseUrl(cfg.apiUrl)}/api/v1/system/health/deep`, { cache: "no-store" }, cfg);
  return readJsonOrThrow<DeepHealthResponse>(resp);
}

export async function fetchSessions(cfg: JarvisConnectionConfig, signal?: AbortSignal): Promise<SessionSummary[]> {
  const resp = await apiFetch(`${normalizeBaseUrl(cfg.apiUrl)}/api/v1/sessions`, { cache: "no-store", signal }, cfg);
  const body = await readJsonOrThrow<{ sessions?: SessionSummary[] } | SessionSummary[]>(resp);
  if (Array.isArray(body)) return body;
  return body.sessions ?? [];
}

export async function fetchSessionHistory(
  cfg: JarvisConnectionConfig,
  sessionId: string,
  signal?: AbortSignal
): Promise<SessionTurn[]> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/sessions/${encodeURIComponent(sessionId)}/history`,
    { cache: "no-store", signal },
    cfg
  );
  const body = await readJsonOrThrow<{
    turns?: SessionTurn[];
    history?: SessionTurn[];
    messages?: SessionTurn[];
  } | SessionTurn[]>(resp);
  if (Array.isArray(body)) return body;
  return body.turns ?? body.history ?? body.messages ?? [];
}

export async function deleteSession(
  cfg: JarvisConnectionConfig,
  sessionId: string
): Promise<{ status?: string; deleted?: boolean; session_id?: string }> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/sessions/${encodeURIComponent(sessionId)}`,
    { method: "DELETE" },
    cfg
  );
  return readJsonOrThrow<{ status?: string; deleted?: boolean; session_id?: string }>(resp);
}

export async function searchMemory(
  cfg: JarvisConnectionConfig,
  query: string,
  limit = 15
): Promise<MemoryEntry[]> {
  const params = new URLSearchParams({
    q: query,
    query,
    limit: String(limit),
  });
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/memory/search?${params.toString()}`,
    { cache: "no-store" },
    cfg
  );
  const body = await readJsonOrThrow<{ items?: MemoryEntry[]; memories?: MemoryEntry[]; results?: MemoryEntry[] } | MemoryEntry[]>(
    resp
  );
  if (Array.isArray(body)) return body;
  return body.items ?? body.memories ?? body.results ?? [];
}

export async function createMemoryNote(
  cfg: JarvisConnectionConfig,
  content: string,
  memoryType = "SEMANTIC"
): Promise<{ status?: string; memory_id?: string; verdict?: string; item?: MemoryEntry }> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/memory`,
    { method: "POST", body: JSON.stringify({ content, memory_type: memoryType }) },
    cfg
  );
  return readJsonOrThrow<{ status?: string; memory_id?: string; verdict?: string; item?: MemoryEntry }>(resp);
}

export async function deleteMemoryItem(
  cfg: JarvisConnectionConfig,
  memoryId: string
): Promise<{ status?: string; memory_id?: string }> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/memory/${encodeURIComponent(memoryId)}`,
    { method: "DELETE" },
    cfg
  );
  return readJsonOrThrow<{ status?: string; memory_id?: string }>(resp);
}

export async function fetchSkillsCatalog(cfg: JarvisConnectionConfig): Promise<SkillsCatalogResponse> {
  const resp = await apiFetch(`${normalizeBaseUrl(cfg.apiUrl)}/api/v1/skills/catalog`, { cache: "no-store" }, cfg);
  const body = await readJsonOrThrow<SkillsCatalogResponse>(resp);
  return {
    skills: Array.isArray(body.skills) ? body.skills : [],
    mcp_servers: Array.isArray(body.mcp_servers) ? body.mcp_servers : [],
    mcp_tools: Array.isArray(body.mcp_tools) ? body.mcp_tools : [],
    capabilities: Array.isArray(body.capabilities) ? body.capabilities : [],
  };
}

export async function fetchGoogleStatus(cfg: JarvisConnectionConfig): Promise<GoogleStatusResponse> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/integrations/google/status`,
    { cache: "no-store" },
    cfg
  );
  return readJsonOrThrow<GoogleStatusResponse>(resp);
}

export async function saveGoogleOAuthConfig(
  cfg: JarvisConnectionConfig,
  clientId: string,
  clientSecret: string
): Promise<{ status?: string; has_client_credentials?: boolean; [key: string]: unknown }> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/integrations/google/oauth/config`,
    { method: "POST", body: JSON.stringify({ client_id: clientId.trim(), client_secret: clientSecret.trim() }) },
    cfg
  );
  return readJsonOrThrow<{ status?: string; has_client_credentials?: boolean; [key: string]: unknown }>(resp);
}

export async function startGoogleOAuth(
  cfg: JarvisConnectionConfig,
  redirectUri?: string
): Promise<GoogleOAuthStartResponse> {
  const params = new URLSearchParams();
  if (redirectUri && redirectUri.trim()) {
    params.set("redirect_uri", redirectUri.trim());
  }
  const qs = params.toString();
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/integrations/google/oauth/start${qs ? `?${qs}` : ""}`,
    { cache: "no-store" },
    cfg
  );
  return readJsonOrThrow<GoogleOAuthStartResponse>(resp);
}

export async function disconnectGoogleOAuth(cfg: JarvisConnectionConfig): Promise<{ status?: string; ok?: boolean }> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/integrations/google/oauth/disconnect`,
    { method: "POST" },
    cfg
  );
  return readJsonOrThrow<{ status?: string; ok?: boolean }>(resp);
}

export async function fetchGmailMessages(
  cfg: JarvisConnectionConfig,
  query = "is:unread",
  maxResults = 12
): Promise<GmailMessagesResponse> {
  const params = new URLSearchParams({
    q: query,
    query,
    max_results: String(maxResults),
  });
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/integrations/gmail/messages?${params.toString()}`,
    { cache: "no-store" },
    cfg
  );
  const body = await readJsonOrThrow<GmailMessagesResponse | GmailMessageItem[]>(resp);
  if (Array.isArray(body)) {
    return { messages: body, count: body.length };
  }
  return {
    ...body,
    messages: Array.isArray(body.messages) ? body.messages : [],
  };
}

export async function fetchDriveFiles(
  cfg: JarvisConnectionConfig,
  query = "",
  folderId = "",
  maxResults = 20
): Promise<DriveFilesResponse> {
  const params = new URLSearchParams({
    max_results: String(maxResults),
  });
  if (query.trim()) {
    params.set("q", query.trim());
    params.set("query", query.trim());
  }
  if (folderId.trim()) {
    params.set("folder_id", folderId.trim());
  }
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/integrations/gdrive/files?${params.toString()}`,
    { cache: "no-store" },
    cfg
  );
  const body = await readJsonOrThrow<DriveFilesResponse | DriveFileItem[]>(resp);
  if (Array.isArray(body)) {
    return { files: body, count: body.length };
  }
  return {
    ...body,
    files: Array.isArray(body.files) ? body.files : [],
  };
}

export function openMissionWebSocket(
  cfg: JarvisConnectionConfig,
  missionId: string,
  ticket: string,
  onEvent: (frame: MissionEventFrame) => void,
  onError: (msg: string) => void,
  onClose?: (evt: CloseEvent) => void
): WebSocket {
  const base = normalizeBaseUrl(cfg.apiUrl);
  const wsBase = base.startsWith("https://")
    ? base.replace(/^https:\/\//, "wss://")
    : base.replace(/^http:\/\//, "ws://");
  const params = new URLSearchParams({ workspace_id: cfg.workspaceId.trim() });
  if (ticket.trim()) {
    params.set("ticket", ticket.trim());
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
  if (onClose) {
    socket.onclose = onClose;
  }
  return socket;
}

/* ============================================================================
 * Fase 13.3 — Contratos del Cockpit Visual Oscuro (/v1/intelligence/*)
 * ============================================================================ */

export type CognitiveRouteName = "FAST_DIRECT" | "DELIBERATIVE_7_PHASE";

export interface DeliberationPhaseRecord {
  phase_number: number;
  phase_name: string;
  summary: string;
  passed: boolean;
  duration_ms: number;
}

export type EpistemicClaimType = "FACT" | "INFERENCE" | "PROPOSAL" | "CHALLENGE";

export interface EpistemicClaimBlock {
  id: string;
  claim_type: EpistemicClaimType;
  statement: string;
  source_id?: string | null;
  confidence?: number;
  status?: string;
}

export interface IntelligenceStreamRequest {
  messages: Array<{ role: "user" | "assistant" | "system"; content: string }>;
  privacy_scope?: "LOCAL_ONLY" | "PRIVATE" | "WORKSPACE";
  route_name?: CognitiveRouteName;
  model?: string;
  temperature?: number;
  max_tokens?: number;
  offline_mode?: boolean;
  prefer_local?: boolean;
}

export interface IntelligenceStreamEvent {
  event: "meta" | "delta" | "error" | "done";
  data: Record<string, unknown>;
}

export interface BudgetDimension {
  max: number;
  committed: number;
  reserved: number;
  remaining: number;
}

export interface WallTimeDimension {
  max: number;
  elapsed: number;
  remaining: number;
}

export interface IntelligenceBudgetItem {
  mission_id: string;
  tokens: BudgetDimension;
  cost_usd: BudgetDimension;
  steps: BudgetDimension;
  wall_time_s: WallTimeDimension;
  active_reservations: number;
  aborted_branches: string[];
  exhausted: boolean;
  captured_at: number;
}

export interface IntelligenceBudgetResponse {
  workspace_id: string;
  user_id: string;
  budgets: IntelligenceBudgetItem[];
}

export type CockpitApprovalStatus = "PENDING" | "APPROVED" | "REJECTED" | "EXPIRED";

export interface CockpitApprovalItem {
  action_id: string;
  workspace_id: string;
  user_id: string;
  action_type: string;
  description: string;
  step_idempotency_key: string;
  created_at: number;
  expires_at: number;
  status: CockpitApprovalStatus;
}

export interface CockpitApprovalAuditRecord {
  audit_id: string;
  action_id: string;
  workspace_id: string;
  user_id: string;
  approved_by: string;
  decision: CockpitApprovalStatus;
  reason: string;
  idempotency_key: string;
  execution_outcome: string;
  decided_at: number;
  deduplicated?: boolean;
}

export interface IntelligenceApprovalsResponse {
  workspace_id: string;
  user_id: string;
  approvals: CockpitApprovalItem[];
  audit_log: CockpitApprovalAuditRecord[];
}

export interface DeletionAuditReportItem {
  audit_id: string;
  memory_id: string;
  workspace_id: string;
  dek_rotated_or_destroyed: boolean;
  secure_delete_enabled: boolean;
  fts5_purged: boolean;
  wal_checkpoint_truncated: boolean;
  tombstone_emitted: boolean;
  tombstone_epoch: number;
  deleted_at: number;
  verified_clean: boolean;
  recorded_at: number;
}

export interface IntelligenceDeletionsResponse {
  workspace_id: string;
  user_id: string;
  deletions: DeletionAuditReportItem[];
}

export function generateIdempotencyKey(prefix = "cockpit"): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `${prefix}_${crypto.randomUUID()}`;
  }
  return `${prefix}_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 10)}`;
}

export async function streamIntelligenceChat(
  cfg: JarvisConnectionConfig,
  payload: IntelligenceStreamRequest,
  onEvent: (ev: IntelligenceStreamEvent) => void,
  signal?: AbortSignal
): Promise<void> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/v1/intelligence/chat/stream`,
    {
      method: "POST",
      body: JSON.stringify({
        ...payload,
        user_id: cfg.userId?.trim() || undefined,
      }),
      signal,
    },
    cfg,
    { Accept: "text/event-stream" }
  );

  if (!resp.ok) {
    const errBody = await resp.json().catch(() => ({}));
    const detail = (errBody as { detail?: unknown }).detail;
    const msg = typeof detail === "string" ? detail : JSON.stringify(detail ?? `HTTP ${resp.status}`);
    throw new Error(msg);
  }

  const reader = resp.body?.getReader();
  if (!reader) {
    throw new Error("El navegador no expone ReadableStream para SSE.");
  }

  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const blocks = buffer.split("\n\n");
      buffer = blocks.pop() ?? "";
      for (const block of blocks) {
        const lines = block.split("\n");
        let evName: IntelligenceStreamEvent["event"] = "delta";
        let dataRaw = "";
        for (const line of lines) {
          if (line.startsWith("event:")) {
            const parsed = line.slice(6).trim();
            if (parsed === "meta" || parsed === "delta" || parsed === "error" || parsed === "done") {
              evName = parsed;
            }
          } else if (line.startsWith("data:")) {
            dataRaw += line.slice(5).trim();
          }
        }
        if (dataRaw) {
          try {
            const parsedData = JSON.parse(dataRaw) as Record<string, unknown>;
            onEvent({ event: evName, data: parsedData });
          } catch {
            onEvent({
              event: "error",
              data: { reason_code: "SSE_MALFORMED_JSON", detail: "Evento SSE JSON inválido" },
            });
          }
        }
      }
    }
  } finally {
    reader.releaseLock();
  }
}

export async function fetchIntelligenceBudgets(
  cfg: JarvisConnectionConfig,
  missionId?: string
): Promise<IntelligenceBudgetResponse> {
  const qs = missionId?.trim() ? `?mission_id=${encodeURIComponent(missionId.trim())}` : "";
  const resp = await apiFetch(`${normalizeBaseUrl(cfg.apiUrl)}/v1/intelligence/budget${qs}`, { cache: "no-store" }, cfg);
  return readJsonOrThrow<IntelligenceBudgetResponse>(resp);
}

export async function fetchIntelligenceApprovals(
  cfg: JarvisConnectionConfig,
  includeResolved = true
): Promise<IntelligenceApprovalsResponse> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/v1/intelligence/approvals?include_resolved=${includeResolved ? "true" : "false"}`,
    { cache: "no-store" },
    cfg
  );
  return readJsonOrThrow<IntelligenceApprovalsResponse>(resp);
}

export async function resolveIntelligenceApproval(
  cfg: JarvisConnectionConfig,
  actionId: string,
  approved: boolean,
  reason = "",
  idempotencyKey?: string
): Promise<CockpitApprovalAuditRecord> {
  const key = idempotencyKey?.trim() || generateIdempotencyKey("adr002");
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/v1/intelligence/approvals/${encodeURIComponent(actionId)}/resolve`,
    {
      method: "POST",
      body: JSON.stringify({
        approved,
        reason,
        user_id: cfg.userId?.trim() || undefined,
      }),
    },
    cfg,
    { "X-Idempotency-Key": key }
  );
  return readJsonOrThrow<CockpitApprovalAuditRecord>(resp);
}

export async function fetchIntelligenceDeletions(
  cfg: JarvisConnectionConfig
): Promise<IntelligenceDeletionsResponse> {
  const resp = await apiFetch(`${normalizeBaseUrl(cfg.apiUrl)}/v1/intelligence/deletions`, { cache: "no-store" }, cfg);
  return readJsonOrThrow<IntelligenceDeletionsResponse>(resp);
}

/* ============================================================================
 * Fase 14 — Documentos RAG (ADR-029), Trazas de Herramientas (ADR-031) y Voz Local (ADR-028)
 * ============================================================================ */

export interface RAGDocumentIngestRequest {
  relative_path: string;
  content: string;
  doc_format?: "markdown" | "code" | "pdf";
  privacy_classification?: "LOCAL_ONLY" | "PRIVATE" | "WORKSPACE";
}

export interface RAGDocumentIngestResponse {
  document_id: string;
  workspace_id: string;
  user_id: string;
  relative_path: string;
  doc_format: string;
  doc_sha256: string;
  chunker_version: string;
  privacy_classification: string;
  chunk_count: number;
  source_ids: string[];
  injection_alerts: string[];
  created_at: number;
}

export interface RAGSourceResolutionResponse {
  valid: boolean;
  source_id: string;
  workspace_id: string;
  user_id: string;
  document_id: string;
  relative_path: string;
  chunk_sha256: string;
  line_start?: number | null;
  line_end?: number | null;
  page_start?: number | null;
  page_end?: number | null;
  excerpt: string;
  reason?: string;
}

export interface RAGDocumentDeleteResponse {
  audit_id: string;
  document_id: string;
  workspace_id: string;
  verified_clean: boolean;
  tombstone_emitted: boolean;
  tombstone_epoch: number;
  deduplicated?: boolean;
}

export interface ToolExecutionTraceItem {
  tool_call_id: string;
  mission_id: string;
  worker_id: string;
  tool_name: string;
  effect_class: string;
  workspace_id: string;
  user_id: string;
  sanitized_args: Record<string, unknown>;
  args_digest: string;
  sandbox_verdict: string;
  approval_request_id?: string | null;
  exit_status: string;
  duration_ms: number;
  budget_delta_tool_calls: number;
  source_ids: string[];
  recorded_at: number;
}

export interface ToolTracesResponse {
  workspace_id: string;
  user_id: string;
  traces: ToolExecutionTraceItem[];
}

export interface VoiceProviderStatus {
  status: string;
  provider_name: string;
  reason_code: string;
  detail: string;
  binary_found: boolean;
  model_found: boolean;
}

export interface VoiceStatusResponse {
  workspace_id: string;
  user_id: string;
  state: string;
  availability: string;
  stt: VoiceProviderStatus;
  tts: VoiceProviderStatus;
  active_turn_id?: string | null;
  active_turns_count: number;
  local_only_guard_active: boolean;
  volatile_ram_buffer_bytes: number;
  captured_at: number;
}

export interface VoiceBargeInResponse {
  workspace_id: string;
  user_id: string;
  cancelled_turns: number;
  barge_in_stop_ms: number;
  state: string;
}

export async function ingestRagDocument(
  cfg: JarvisConnectionConfig,
  payload: RAGDocumentIngestRequest
): Promise<RAGDocumentIngestResponse> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/v1/intelligence/documents`,
    {
      method: "POST",
      body: JSON.stringify({
        relative_path: payload.relative_path.trim(),
        content: payload.content,
        doc_format: payload.doc_format ?? "markdown",
        privacy_classification: payload.privacy_classification ?? "PRIVATE",
        user_id: cfg.userId?.trim() || undefined,
      }),
    },
    cfg
  );
  return readJsonOrThrow<RAGDocumentIngestResponse>(resp);
}

export async function resolveRagSource(
  cfg: JarvisConnectionConfig,
  sourceId: string
): Promise<RAGSourceResolutionResponse> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/v1/intelligence/sources/${encodeURIComponent(sourceId.trim())}`,
    { cache: "no-store" },
    cfg
  );
  return readJsonOrThrow<RAGSourceResolutionResponse>(resp);
}

export async function deleteRagDocument(
  cfg: JarvisConnectionConfig,
  documentId: string,
  idempotencyKey?: string
): Promise<RAGDocumentDeleteResponse> {
  const key = idempotencyKey?.trim() || generateIdempotencyKey("rag_del");
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/v1/intelligence/documents/${encodeURIComponent(documentId.trim())}`,
    { method: "DELETE" },
    cfg,
    { "X-Idempotency-Key": key }
  );
  return readJsonOrThrow<RAGDocumentDeleteResponse>(resp);
}

export async function fetchToolTraces(
  cfg: JarvisConnectionConfig,
  missionId?: string,
  limit = 50
): Promise<ToolTracesResponse> {
  const params = new URLSearchParams({ limit: String(limit) });
  if (missionId?.trim()) {
    params.set("mission_id", missionId.trim());
  }
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/v1/intelligence/tools/traces?${params.toString()}`,
    { cache: "no-store" },
    cfg
  );
  return readJsonOrThrow<ToolTracesResponse>(resp);
}

export async function fetchVoiceStatus(cfg: JarvisConnectionConfig): Promise<VoiceStatusResponse> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/v1/intelligence/voice/status`,
    { cache: "no-store" },
    cfg
  );
  return readJsonOrThrow<VoiceStatusResponse>(resp);
}

export async function triggerVoiceBargeIn(
  cfg: JarvisConnectionConfig,
  turnId?: string
): Promise<VoiceBargeInResponse> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/v1/intelligence/voice/barge-in`,
    {
      method: "POST",
      body: JSON.stringify({
        turn_id: turnId?.trim() || undefined,
        user_id: cfg.userId?.trim() || undefined,
      }),
    },
    cfg
  );
  return readJsonOrThrow<VoiceBargeInResponse>(resp);
}

/* ============================================================================
 * Fase 5 — Start Hub Unificado (/api/v1/hub/*) y Preferencias Locales
 * ============================================================================ */

export function resolveDefaultApiUrl(): string {
  const envUrl = (process.env.NEXT_PUBLIC_JARVIS_API_URL || "").trim();
  if (typeof window !== "undefined" && window.location?.hostname) {
    const host = window.location.hostname;
    if (host === "localhost" || host === "127.0.0.1") {
      return `http://${host}:8000`;
    }
    if (envUrl) return normalizeBaseUrl(envUrl);
    return `http://${host}:8000`;
  }
  return normalizeBaseUrl(envUrl || "http://127.0.0.1:8000");
}

export interface HubUserPreferences {
  theme: "mission" | "hud";
  voiceMode: "browser" | "offline_pc";
  autoSpeak: boolean;
  modoTecnico: boolean;
}

const HUB_PREFS_STORAGE_KEY = "jarvis_start_hub_prefs_v1";
const HUB_WORKSPACE_STORAGE_KEY = "jarvis_active_workspace_v1";

export function loadActiveWorkspace(): string {
  if (typeof window === "undefined" || !window.localStorage) {
    return "";
  }
  try {
    return (window.localStorage.getItem(HUB_WORKSPACE_STORAGE_KEY) || "").trim();
  } catch {
    return "";
  }
}

export function saveActiveWorkspace(workspaceId: string): void {
  if (typeof window === "undefined" || !window.localStorage) return;
  try {
    const clean = workspaceId.trim();
    if (clean) {
      window.localStorage.setItem(HUB_WORKSPACE_STORAGE_KEY, clean);
    } else {
      window.localStorage.removeItem(HUB_WORKSPACE_STORAGE_KEY);
    }
  } catch {
    // ignore storage errors
  }
}

export function loadHubPreferences(): HubUserPreferences {
  const fallback: HubUserPreferences = {
    theme: "mission",
    voiceMode: "browser",
    autoSpeak: false,
    modoTecnico: false,
  };
  if (typeof window === "undefined" || !window.localStorage) {
    return fallback;
  }
  try {
    const raw = window.localStorage.getItem(HUB_PREFS_STORAGE_KEY);
    if (!raw) return fallback;
    const parsed = JSON.parse(raw) as Partial<HubUserPreferences>;
    return {
      theme: parsed.theme === "hud" ? "hud" : "mission",
      voiceMode: parsed.voiceMode === "offline_pc" ? "offline_pc" : "browser",
      autoSpeak: Boolean(parsed.autoSpeak),
      modoTecnico: Boolean(parsed.modoTecnico),
    };
  } catch {
    return fallback;
  }
}

export function saveHubPreferences(prefs: HubUserPreferences): void {
  if (typeof window === "undefined" || !window.localStorage) return;
  try {
    window.localStorage.setItem(HUB_PREFS_STORAGE_KEY, JSON.stringify(prefs));
  } catch {
    // ignore quota/private-mode storage errors
  }
}

export interface HubImageAttachment {
  mime_type: string;
  data_base64: string;
}

export interface HubStreamEvent {
  event: "status" | "tool_start" | "tool_result" | "approval_required" | "token" | "done" | "error";
  data: Record<string, unknown>;
}

export interface HubSessionItem {
  session_id: string;
  title: string;
  turn_count: number;
  updated_at: number;
  preview: string;
}

export interface HubSessionDetailResponse {
  workspace_id: string;
  session_id: string;
  title: string;
  messages: Array<{ role: string; content: string; timestamp?: number }>;
}

export interface HubApprovalItem {
  id: string;
  workspace_id: string;
  session_id: string;
  source: string;
  tool_name: string;
  summary_es: string;
  args_preview: string;
  risk_level: string;
  status: string;
  created_at: number;
  resolved_at?: number | null;
  resolution_note?: string | null;
  execution_output?: string | null;
}

export interface HubApprovalResolveResponse {
  approval: HubApprovalItem;
  executed: boolean;
  execution_success?: boolean | null;
  execution_output?: string | null;
  error?: string | null;
}

export interface HubConnectionsSnapshot {
  workspace_id: string;
  brain: {
    mode: "router" | "ollama" | string;
    gemini_configured: boolean;
    gemini_key_masked: string;
    gemini_model: string;
    ollama_model: string;
    ollama_models_suggested: string[];
  };
  folders: {
    allowed_folders: string[];
  };
  desktop: {
    apps_ready: boolean;
    chrome_ready: boolean;
    chrome_cdp_url: string;
    tools_count: number;
  };
  whatsapp: {
    bridge_url: string;
    connected: boolean;
    bridge_status: string;
    copilot_default: boolean;
    pending_count: number;
    owner_phone: string;
  };
  google: {
    connected: boolean;
    connected_email: string;
    has_client_credentials: boolean;
    redirect_uri: string;
  };
  obsidian: {
    vault_path: string;
    exists: boolean;
  };
  voice_proactivity: {
    stt_provider: string;
    stt_ready: boolean;
    tts_provider: string;
    tts_ready: boolean;
    proactive_running: boolean;
    proactive_enabled: boolean;
  };
}

export interface HubConnectionsUpdateInput {
  brain_mode?: "router" | "ollama";
  gemini_api_key?: string;
  ollama_model?: string;
  allowed_folders?: string[];
  obsidian_vault_path?: string;
  proactive_enabled?: boolean;
  whatsapp_copilot?: boolean;
}

export interface HubWhatsAppQrResponse {
  workspace_id: string;
  bridge_url: string;
  status: string;
  bridge_status: string;
  connected: boolean;
  qr_data_url?: string | null;
  user?: { id?: string; name?: string } | null;
  last_error?: string | null;
}

export interface HubUploadResponse {
  kind: "image" | "document";
  filename: string;
  mime_type?: string;
  image_base64?: string;
  size_bytes?: number;
  document_id?: string;
  doc_format?: string;
  chunk_count?: number;
  summary?: string;
}

export interface HubVoiceTurnResponse {
  session_id: string;
  workspace_id: string;
  transcript: string;
  reply: string;
  tool_events: Array<Record<string, unknown>>;
  audio_wav_base64: string;
  tts_engine: string;
}

export interface HubNotificationItem {
  id: string;
  workspace_id: string;
  category: string;
  title: string;
  message: string;
  source: string;
  created_at: number;
  acknowledged: boolean;
  acked_at?: number | null;
}

export interface HubDocumentItem {
  document_id: string;
  filename: string;
  doc_format: string;
  chunk_count: number;
  created_at: number;
  updated_at: number;
}

export interface HubMemoryItem {
  id: string;
  content: string;
  tags: string[];
  created_at: number;
}

export async function streamHubChat(
  cfg: JarvisConnectionConfig,
  payload: {
    message: string;
    session_id: string;
    images?: HubImageAttachment[];
    use_rag?: boolean;
    max_steps?: number;
  },
  onEvent: (ev: HubStreamEvent) => void,
  signal?: AbortSignal
): Promise<void> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/hub/chat/stream`,
    {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    },
    cfg,
    { Accept: "text/event-stream" }
  );

  if (!resp.ok) {
    const errBody = await resp.json().catch(() => ({}));
    const detail = (errBody as { detail?: unknown }).detail;
    const message = typeof detail === "string" && detail.trim() ? detail : `HTTP ${resp.status}`;
    if (resp.status === 401 || resp.status === 403) {
      notifyAuthError(resp.status, message, resp.url || "");
    }
    throw new JarvisApiError(message, resp.status, resp.url || "");
  }

  const reader = resp.body?.getReader();
  if (!reader) {
    throw new Error("El navegador no expone streaming SSE.");
  }

  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const blocks = buffer.split("\n\n");
      buffer = blocks.pop() ?? "";
      for (const block of blocks) {
        const lines = block.split("\n");
        let evName: HubStreamEvent["event"] = "token";
        let dataRaw = "";
        for (const line of lines) {
          if (line.startsWith("event:")) {
            const parsed = line.slice(6).trim();
            if (
              parsed === "status" ||
              parsed === "tool_start" ||
              parsed === "tool_result" ||
              parsed === "approval_required" ||
              parsed === "token" ||
              parsed === "done" ||
              parsed === "error"
            ) {
              evName = parsed;
            }
          } else if (line.startsWith("data:")) {
            dataRaw += line.slice(5).trim();
          }
        }
        if (dataRaw) {
          try {
            const parsedData = JSON.parse(dataRaw) as Record<string, unknown>;
            onEvent({ event: evName, data: parsedData });
          } catch {
            onEvent({ event: "error", data: { error: "Evento SSE inválido recibido." } });
          }
        }
      }
    }
  } finally {
    reader.releaseLock();
  }
}

export async function fetchHubSessions(
  cfg: JarvisConnectionConfig,
  signal?: AbortSignal
): Promise<HubSessionItem[]> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/hub/sessions`,
    { cache: "no-store", signal },
    cfg
  );
  const body = await readJsonOrThrow<{ sessions?: HubSessionItem[] }>(resp);
  return body.sessions ?? [];
}

export async function fetchHubSession(
  cfg: JarvisConnectionConfig,
  sessionId: string,
  signal?: AbortSignal
): Promise<HubSessionDetailResponse> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/hub/sessions/${encodeURIComponent(sessionId)}`,
    { cache: "no-store", signal },
    cfg
  );
  return readJsonOrThrow<HubSessionDetailResponse>(resp);
}

export async function deleteHubSession(
  cfg: JarvisConnectionConfig,
  sessionId: string
): Promise<{ deleted: boolean }> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/hub/sessions/${encodeURIComponent(sessionId)}`,
    { method: "DELETE" },
    cfg
  );
  return readJsonOrThrow<{ deleted: boolean }>(resp);
}

export async function fetchHubApprovals(
  cfg: JarvisConnectionConfig,
  statusFilter = "PENDING",
  signal?: AbortSignal
): Promise<HubApprovalItem[]> {
  const qs = statusFilter ? `?status=${encodeURIComponent(statusFilter)}` : "";
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/hub/approvals${qs}`,
    { cache: "no-store", signal },
    cfg
  );
  const body = await readJsonOrThrow<{ approvals?: HubApprovalItem[] }>(resp);
  return body.approvals ?? [];
}

export async function resolveHubApproval(
  cfg: JarvisConnectionConfig,
  approvalId: string,
  decision: "approve" | "reject",
  note = ""
): Promise<HubApprovalResolveResponse> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/hub/approvals/${encodeURIComponent(approvalId)}/resolve`,
    { method: "POST", body: JSON.stringify({ decision, note }) },
    cfg
  );
  return readJsonOrThrow<HubApprovalResolveResponse>(resp);
}

export async function fetchHubConnections(
  cfg: JarvisConnectionConfig,
  signal?: AbortSignal
): Promise<HubConnectionsSnapshot> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/hub/connections`,
    { cache: "no-store", signal },
    cfg
  );
  return readJsonOrThrow<HubConnectionsSnapshot>(resp);
}

export async function updateHubConnections(
  cfg: JarvisConnectionConfig,
  payload: HubConnectionsUpdateInput
): Promise<HubConnectionsSnapshot> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/hub/connections`,
    { method: "POST", body: JSON.stringify(payload) },
    cfg
  );
  return readJsonOrThrow<HubConnectionsSnapshot>(resp);
}

export async function fetchHubWhatsAppQr(cfg: JarvisConnectionConfig): Promise<HubWhatsAppQrResponse> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/hub/connections/whatsapp/qr`,
    { cache: "no-store" },
    cfg
  );
  return readJsonOrThrow<HubWhatsAppQrResponse>(resp);
}

export async function launchHubChrome(
  cfg: JarvisConnectionConfig
): Promise<{ ok: boolean; output: string; error?: string | null }> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/hub/connections/chrome/launch`,
    { method: "POST", body: "{}" },
    cfg
  );
  return readJsonOrThrow<{ ok: boolean; output: string; error?: string | null }>(resp);
}

function arrayBufferToBase64(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer);
  const chunkSize = 0x8000;
  let binary = "";
  for (let i = 0; i < bytes.length; i += chunkSize) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunkSize));
  }
  return btoa(binary);
}

export async function uploadHubFile(cfg: JarvisConnectionConfig, file: File): Promise<HubUploadResponse> {
  const buf = await file.arrayBuffer();
  const base64 = arrayBufferToBase64(buf);
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/hub/upload`,
    {
      method: "POST",
      body: JSON.stringify({
        filename: file.name,
        mime_type: file.type || "application/octet-stream",
        content_base64: base64,
      }),
    },
    cfg
  );
  return readJsonOrThrow<HubUploadResponse>(resp);
}

export async function submitHubVoiceTurn(
  cfg: JarvisConnectionConfig,
  payload: {
    audio_base64?: string;
    mime_type?: string;
    sample_rate_hz?: number;
    transcript_hint?: string;
    session_id?: string;
    language?: string;
  }
): Promise<HubVoiceTurnResponse> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/hub/voice/turn`,
    { method: "POST", body: JSON.stringify(payload) },
    cfg
  );
  return readJsonOrThrow<HubVoiceTurnResponse>(resp);
}

export async function fetchHubNotifications(
  cfg: JarvisConnectionConfig,
  includeAcked = false,
  signal?: AbortSignal
): Promise<HubNotificationItem[]> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/hub/notifications?include_acked=${includeAcked ? "true" : "false"}`,
    { cache: "no-store", signal },
    cfg
  );
  const body = await readJsonOrThrow<{ notifications?: HubNotificationItem[] }>(resp);
  return body.notifications ?? [];
}

export async function ackHubNotification(
  cfg: JarvisConnectionConfig,
  notificationId: string
): Promise<{ notification: HubNotificationItem }> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/hub/notifications/${encodeURIComponent(notificationId)}/ack`,
    { method: "POST", body: "{}" },
    cfg
  );
  return readJsonOrThrow<{ notification: HubNotificationItem }>(resp);
}

export async function fetchHubDocuments(
  cfg: JarvisConnectionConfig,
  signal?: AbortSignal
): Promise<HubDocumentItem[]> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/hub/documents`,
    { cache: "no-store", signal },
    cfg
  );
  const body = await readJsonOrThrow<{ documents?: HubDocumentItem[] }>(resp);
  return body.documents ?? [];
}

export async function deleteHubDocument(
  cfg: JarvisConnectionConfig,
  documentId: string
): Promise<{ deleted: boolean }> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/hub/documents/${encodeURIComponent(documentId)}`,
    { method: "DELETE" },
    cfg
  );
  return readJsonOrThrow<{ deleted: boolean }>(resp);
}

export async function fetchHubMemories(
  cfg: JarvisConnectionConfig,
  query = "",
  signal?: AbortSignal
): Promise<HubMemoryItem[]> {
  const qs = query.trim() ? `?q=${encodeURIComponent(query.trim())}` : "";
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/hub/memories${qs}`,
    { cache: "no-store", signal },
    cfg
  );
  const body = await readJsonOrThrow<{ memories?: HubMemoryItem[] }>(resp);
  return body.memories ?? [];
}

export async function createHubMemory(
  cfg: JarvisConnectionConfig,
  content: string,
  tags: string[] = []
): Promise<{ memory: HubMemoryItem }> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/hub/memories`,
    { method: "POST", body: JSON.stringify({ content, tags }) },
    cfg
  );
  return readJsonOrThrow<{ memory: HubMemoryItem }>(resp);
}

export async function deleteHubMemory(
  cfg: JarvisConnectionConfig,
  memoryId: string
): Promise<{ deleted: boolean }> {
  const resp = await apiFetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/hub/memories/${encodeURIComponent(memoryId)}`,
    { method: "DELETE" },
    cfg
  );
  return readJsonOrThrow<{ deleted: boolean }>(resp);
}
