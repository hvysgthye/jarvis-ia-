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

async function readJsonOrThrow<T>(resp: Response): Promise<T> {
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    const detail = (data as { detail?: unknown; message?: unknown }).detail ?? (data as { message?: unknown }).message;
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
  const uid = cfg.userId?.trim();
  if (uid && !headers["X-User-ID"]) {
    headers["X-User-ID"] = uid;
  }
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
  return readJsonOrThrow<SystemStatusResponse>(resp);
}

export async function fetchMissions(cfg: JarvisConnectionConfig): Promise<MissionSummary[]> {
  const resp = await fetch(`${normalizeBaseUrl(cfg.apiUrl)}/api/v1/missions?limit=30`, {
    headers: buildHeaders(cfg),
    cache: "no-store",
  });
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
    metadata.target = targetCapability.trim();
  }
  const resp = await fetch(`${normalizeBaseUrl(cfg.apiUrl)}/api/v1/missions`, {
    method: "POST",
    headers: buildHeaders(cfg),
    body: JSON.stringify({ intent, metadata }),
  });
  return readJsonOrThrow<{ status: string; correlation_id: string }>(resp);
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

export async function controlWhatsAppBridge(
  cfg: JarvisConnectionConfig,
  action: "reconnect" | "logout"
): Promise<WhatsAppBridgeControlResponse> {
  const resp = await fetch(`${normalizeBaseUrl(cfg.apiUrl)}/api/v1/channels/whatsapp/bridge/${action}`, {
    method: "POST",
    headers: buildHeaders(cfg),
  });
  return readJsonOrThrow<WhatsAppBridgeControlResponse>(resp);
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

export async function controlProactiveMonitor(
  cfg: JarvisConnectionConfig,
  action: "start" | "stop"
): Promise<ProactiveMonitorStatusResponse> {
  const resp = await fetch(`${normalizeBaseUrl(cfg.apiUrl)}/api/v1/integrations/omnicanal/monitor/${action}`, {
    method: "POST",
    headers: buildHeaders(cfg),
  });
  return readJsonOrThrow<ProactiveMonitorStatusResponse>(resp);
}

export async function fetchSystemBackups(cfg: JarvisConnectionConfig): Promise<SystemBackupsResponse> {
  const resp = await fetch(`${normalizeBaseUrl(cfg.apiUrl)}/api/v1/system/backups`, {
    headers: buildHeaders(cfg),
    cache: "no-store",
  });
  return readJsonOrThrow<SystemBackupsResponse>(resp);
}

export async function createSystemBackup(cfg: JarvisConnectionConfig): Promise<CreateBackupResponse> {
  const resp = await fetch(`${normalizeBaseUrl(cfg.apiUrl)}/api/v1/system/backups`, {
    method: "POST",
    headers: buildHeaders(cfg),
  });
  return readJsonOrThrow<CreateBackupResponse>(resp);
}

export async function fetchDeepHealth(cfg: JarvisConnectionConfig): Promise<DeepHealthResponse> {
  const resp = await fetch(`${normalizeBaseUrl(cfg.apiUrl)}/api/v1/system/health/deep`, {
    headers: buildHeaders(cfg),
    cache: "no-store",
  });
  return readJsonOrThrow<DeepHealthResponse>(resp);
}

export async function fetchSessions(cfg: JarvisConnectionConfig): Promise<SessionSummary[]> {
  const resp = await fetch(`${normalizeBaseUrl(cfg.apiUrl)}/api/v1/sessions`, {
    headers: buildHeaders(cfg),
    cache: "no-store",
  });
  const body = await readJsonOrThrow<{ sessions?: SessionSummary[] } | SessionSummary[]>(resp);
  if (Array.isArray(body)) return body;
  return body.sessions ?? [];
}

export async function fetchSessionHistory(cfg: JarvisConnectionConfig, sessionId: string): Promise<SessionTurn[]> {
  const resp = await fetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/sessions/${encodeURIComponent(sessionId)}/history`,
    {
      headers: buildHeaders(cfg),
      cache: "no-store",
    }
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
  const resp = await fetch(`${normalizeBaseUrl(cfg.apiUrl)}/api/v1/sessions/${encodeURIComponent(sessionId)}`, {
    method: "DELETE",
    headers: buildHeaders(cfg),
  });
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
  const resp = await fetch(`${normalizeBaseUrl(cfg.apiUrl)}/api/v1/memory/search?${params.toString()}`, {
    headers: buildHeaders(cfg),
    cache: "no-store",
  });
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
  const resp = await fetch(`${normalizeBaseUrl(cfg.apiUrl)}/api/v1/memory`, {
    method: "POST",
    headers: buildHeaders(cfg),
    body: JSON.stringify({ content, memory_type: memoryType }),
  });
  return readJsonOrThrow<{ status?: string; memory_id?: string; verdict?: string; item?: MemoryEntry }>(resp);
}

export async function deleteMemoryItem(
  cfg: JarvisConnectionConfig,
  memoryId: string
): Promise<{ status?: string; memory_id?: string }> {
  const resp = await fetch(`${normalizeBaseUrl(cfg.apiUrl)}/api/v1/memory/${encodeURIComponent(memoryId)}`, {
    method: "DELETE",
    headers: buildHeaders(cfg),
  });
  return readJsonOrThrow<{ status?: string; memory_id?: string }>(resp);
}

export async function fetchSkillsCatalog(cfg: JarvisConnectionConfig): Promise<SkillsCatalogResponse> {
  const resp = await fetch(`${normalizeBaseUrl(cfg.apiUrl)}/api/v1/skills/catalog`, {
    headers: buildHeaders(cfg),
    cache: "no-store",
  });
  const body = await readJsonOrThrow<SkillsCatalogResponse>(resp);
  return {
    skills: Array.isArray(body.skills) ? body.skills : [],
    mcp_servers: Array.isArray(body.mcp_servers) ? body.mcp_servers : [],
    mcp_tools: Array.isArray(body.mcp_tools) ? body.mcp_tools : [],
    capabilities: Array.isArray(body.capabilities) ? body.capabilities : [],
  };
}

export async function fetchGoogleStatus(cfg: JarvisConnectionConfig): Promise<GoogleStatusResponse> {
  const resp = await fetch(`${normalizeBaseUrl(cfg.apiUrl)}/api/v1/integrations/google/status`, {
    headers: buildHeaders(cfg),
    cache: "no-store",
  });
  return readJsonOrThrow<GoogleStatusResponse>(resp);
}

export async function saveGoogleOAuthConfig(
  cfg: JarvisConnectionConfig,
  clientId: string,
  clientSecret: string
): Promise<{ status?: string; has_client_credentials?: boolean; [key: string]: unknown }> {
  const resp = await fetch(`${normalizeBaseUrl(cfg.apiUrl)}/api/v1/integrations/google/oauth/config`, {
    method: "POST",
    headers: buildHeaders(cfg),
    body: JSON.stringify({ client_id: clientId.trim(), client_secret: clientSecret.trim() }),
  });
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
  const resp = await fetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/api/v1/integrations/google/oauth/start${qs ? `?${qs}` : ""}`,
    {
      headers: buildHeaders(cfg),
      cache: "no-store",
    }
  );
  return readJsonOrThrow<GoogleOAuthStartResponse>(resp);
}

export async function disconnectGoogleOAuth(cfg: JarvisConnectionConfig): Promise<{ status?: string; ok?: boolean }> {
  const resp = await fetch(`${normalizeBaseUrl(cfg.apiUrl)}/api/v1/integrations/google/oauth/disconnect`, {
    method: "POST",
    headers: buildHeaders(cfg),
  });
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
  const resp = await fetch(`${normalizeBaseUrl(cfg.apiUrl)}/api/v1/integrations/gmail/messages?${params.toString()}`, {
    headers: buildHeaders(cfg),
    cache: "no-store",
  });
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
  const resp = await fetch(`${normalizeBaseUrl(cfg.apiUrl)}/api/v1/integrations/gdrive/files?${params.toString()}`, {
    headers: buildHeaders(cfg),
    cache: "no-store",
  });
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
  const resp = await fetch(`${normalizeBaseUrl(cfg.apiUrl)}/v1/intelligence/chat/stream`, {
    method: "POST",
    headers: buildHeaders(cfg, { Accept: "text/event-stream" }),
    body: JSON.stringify({
      ...payload,
      user_id: cfg.userId?.trim() || undefined,
    }),
    signal,
  });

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
  const resp = await fetch(`${normalizeBaseUrl(cfg.apiUrl)}/v1/intelligence/budget${qs}`, {
    headers: buildHeaders(cfg),
    cache: "no-store",
  });
  return readJsonOrThrow<IntelligenceBudgetResponse>(resp);
}

export async function fetchIntelligenceApprovals(
  cfg: JarvisConnectionConfig,
  includeResolved = true
): Promise<IntelligenceApprovalsResponse> {
  const resp = await fetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/v1/intelligence/approvals?include_resolved=${includeResolved ? "true" : "false"}`,
    {
      headers: buildHeaders(cfg),
      cache: "no-store",
    }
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
  const resp = await fetch(
    `${normalizeBaseUrl(cfg.apiUrl)}/v1/intelligence/approvals/${encodeURIComponent(actionId)}/resolve`,
    {
      method: "POST",
      headers: buildHeaders(cfg, { "X-Idempotency-Key": key }),
      body: JSON.stringify({
        approved,
        reason,
        user_id: cfg.userId?.trim() || undefined,
      }),
    }
  );
  return readJsonOrThrow<CockpitApprovalAuditRecord>(resp);
}

export async function fetchIntelligenceDeletions(
  cfg: JarvisConnectionConfig
): Promise<IntelligenceDeletionsResponse> {
  const resp = await fetch(`${normalizeBaseUrl(cfg.apiUrl)}/v1/intelligence/deletions`, {
    headers: buildHeaders(cfg),
    cache: "no-store",
  });
  return readJsonOrThrow<IntelligenceDeletionsResponse>(resp);
}
