"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  confirmMission,
  decideWhatsAppPending,
  fetchMissions,
  fetchReadiness,
  fetchSystemStatus,
  fetchWhatsAppStatus,
  fetchWorkspaces,
  JarvisConnectionConfig,
  loginWithCredentials,
  logoutSession,
  MissionEventFrame,
  MissionSummary,
  OmnichannelCheckResponse,
  openMissionWebSocket,
  ReadinessResponse,
  registerWorkspace,
  runOmnichannelCheck,
  submitMission,
  SystemStatusResponse,
  updateWhatsAppPolicy,
  WhatsAppStatusResponse,
} from "@/lib/jarvisApi";

const DEFAULT_API_URL = process.env.NEXT_PUBLIC_JARVIS_API_URL || "http://127.0.0.1:8000";

function badgeClass(status: string): string {
  const s = status.toUpperCase();
  if (s === "COMPLETED" || s === "READY" || s === "OK") return "pill ok";
  if (s === "AWAITING_CONFIRMATION" || s === "IN_PROGRESS" || s === "PENDING" || s === "ACCEPTED") return "pill warn";
  return "pill err";
}

export default function JarvisConsolePage() {
  const [config, setConfig] = useState<JarvisConnectionConfig>({
    apiUrl: DEFAULT_API_URL,
    workspaceId: "default_workspace",
    bearerToken: "",
  });
  const [sessionId, setSessionId] = useState<string>("web_session_1");
  const [intent, setIntent] = useState<string>("");
  const [readiness, setReadiness] = useState<ReadinessResponse | null>(null);
  const [systemStatus, setSystemStatus] = useState<SystemStatusResponse | null>(null);
  const [missions, setMissions] = useState<MissionSummary[]>([]);
  const [selectedMissionId, setSelectedMissionId] = useState<string | null>(null);
  const [events, setEvents] = useState<MissionEventFrame[]>([]);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState<boolean>(false);
  const [confirmReason, setConfirmReason] = useState<string>("");
  const [adminOpen, setAdminOpen] = useState<boolean>(true);
  const [targetCapability, setTargetCapability] = useState<string>("");
  const [omnichannelOpen, setOmnichannelOpen] = useState<boolean>(false);
  const [waStatus, setWaStatus] = useState<WhatsAppStatusResponse | null>(null);
  const [waOwnerInput, setWaOwnerInput] = useState<string>("");
  const [waWhitelistInput, setWaWhitelistInput] = useState<string>("");
  const [waCopilotDefault, setWaCopilotDefault] = useState<boolean>(true);
  const [waDriveFolderInput, setWaDriveFolderInput] = useState<string>("");
  const [omnichannelCheckResult, setOmnichannelCheckResult] = useState<OmnichannelCheckResponse | null>(null);
  const [omnichannelBusy, setOmnichannelBusy] = useState<boolean>(false);
  const [omnichannelNotice, setOmnichannelNotice] = useState<string | null>(null);
  const [authUsername, setAuthUsername] = useState<string>("");
  const [authPassword, setAuthPassword] = useState<string>("");
  const [authBusy, setAuthBusy] = useState<boolean>(false);
  const [workspaces, setWorkspaces] = useState<string[]>([]);
  const [newWorkspaceId, setNewWorkspaceId] = useState<string>("");
  const [adminNotice, setAdminNotice] = useState<string | null>(null);

  const wsRef = useRef<WebSocket | null>(null);

  const refreshAll = useCallback(async () => {
    try {
      const ready = await fetchReadiness(config.apiUrl);
      setReadiness(ready);
      setErrorMsg(null);
    } catch (err) {
      setReadiness({ status: "unavailable" });
      setErrorMsg(err instanceof Error ? err.message : "Error de conexión");
    }

    try {
      const [statusData, missionList] = await Promise.all([
        fetchSystemStatus(config),
        fetchMissions(config),
      ]);
      setSystemStatus(statusData);
      setMissions(missionList);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "No autenticado o workspace inválido");
    }
  }, [config]);

  useEffect(() => {
    void refreshAll();
    const timer = setInterval(() => {
      void refreshAll();
    }, 10000);
    return () => clearInterval(timer);
  }, [refreshAll]);

  useEffect(() => {
    if (!selectedMissionId) return;
    if (wsRef.current) {
      wsRef.current.close();
      wsRef.current = null;
    }
    setEvents([]);

    const socket = openMissionWebSocket(
      config,
      selectedMissionId,
      (frame) => {
        setEvents((prev) => {
          if (prev.some((e) => e.event_id === frame.event_id)) return prev;
          return [...prev, frame];
        });
        if (
          frame.event_type === "ConfirmationRequested" ||
          frame.event_type === "MissionCompleted" ||
          frame.event_type === "MissionFailed" ||
          frame.event_type === "MissionRejected"
        ) {
          void refreshAll();
        }
      },
      (wsErr) => setErrorMsg(wsErr)
    );
    wsRef.current = socket;

    return () => {
      socket.close();
    };
  }, [selectedMissionId, config, refreshAll]);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!intent.trim()) return;
    setBusy(true);
    setErrorMsg(null);
    try {
      const res = await submitMission(
        config,
        intent.trim(),
        sessionId,
        targetCapability || undefined
      );
      setIntent("");
      setSelectedMissionId(res.correlation_id);
      await refreshAll();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Fallo al enviar misión");
    } finally {
      setBusy(false);
    }
  }

  async function handleLoadOmnichannel(probeBridge = false) {
    setOmnichannelBusy(true);
    setOmnichannelNotice(null);
    try {
      const status = await fetchWhatsAppStatus(config, probeBridge);
      setWaStatus(status);
      setWaOwnerInput(status.policy.owner_phone || "");
      setWaWhitelistInput((status.policy.whitelist_phones || []).join(", "));
      setWaCopilotDefault(Boolean(status.policy.copilot_default));
    } catch (err) {
      setOmnichannelNotice(err instanceof Error ? err.message : "Error cargando estado omnicanal");
    } finally {
      setOmnichannelBusy(false);
    }
  }

  async function handleSaveWhatsAppPolicy(e: React.FormEvent) {
    e.preventDefault();
    setOmnichannelBusy(true);
    setOmnichannelNotice(null);
    try {
      const whitelist = waWhitelistInput
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const res = await updateWhatsAppPolicy(config, {
        owner_phone: waOwnerInput.trim(),
        whitelist_phones: whitelist,
        copilot_default: waCopilotDefault,
        knowledge_workspace_id: config.workspaceId.trim() || "default_workspace",
      });
      setWaStatus((prev) => (prev ? { ...prev, policy: res.policy } : prev));
      setOmnichannelNotice("Política de WhatsApp actualizada.");
      await refreshAll();
    } catch (err) {
      setOmnichannelNotice(err instanceof Error ? err.message : "Error actualizando política WhatsApp");
    } finally {
      setOmnichannelBusy(false);
    }
  }

  async function handleDecideWaPending(itemId: string, approved: boolean) {
    setOmnichannelBusy(true);
    setOmnichannelNotice(null);
    try {
      const res = await decideWhatsAppPending(
        config,
        itemId,
        approved,
        approved ? "Aprobado desde consola" : "Rechazado desde consola",
        true
      );
      setWaStatus((prev) =>
        prev ? { ...prev, pending: res.pending, pending_count: res.pending.length } : prev
      );
      setOmnichannelNotice(
        approved ? `Ticket ${itemId} aprobado.` : `Ticket ${itemId} rechazado.`
      );
      await refreshAll();
    } catch (err) {
      setOmnichannelNotice(err instanceof Error ? err.message : "Error procesando ticket Copiloto");
    } finally {
      setOmnichannelBusy(false);
    }
  }

  async function handleRunOmnichannelCheck() {
    setOmnichannelBusy(true);
    setOmnichannelNotice(null);
    try {
      const result = await runOmnichannelCheck(config, {
        drive_folder_id: waDriveFolderInput.trim() || undefined,
        gmail_query: "is:unread",
        notify_owner: true,
        max_emails: 10,
      });
      setOmnichannelCheckResult(result);
      setOmnichannelNotice(
        `Ciclo ejecutado: ${result.unread_emails_count} correos, ${result.drive_chunks_synced} chunks Drive.`
      );
      await handleLoadOmnichannel(false);
    } catch (err) {
      setOmnichannelNotice(err instanceof Error ? err.message : "Error en monitor proactivo");
    } finally {
      setOmnichannelBusy(false);
    }
  }

  async function handleConfirm(missionId: string, approved: boolean) {
    setBusy(true);
    setErrorMsg(null);
    try {
      await confirmMission(config, missionId, approved, confirmReason || (approved ? "Aprobado por operador" : "Rechazado por operador"));
      setConfirmReason("");
      await refreshAll();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Error enviando confirmación ADR-002");
    } finally {
      setBusy(false);
    }
  }

  function switchWorkspace(nextWorkspaceId: string) {
    const target = nextWorkspaceId.trim();
    if (!target) return;
    setConfig((c) => ({ ...c, workspaceId: target }));
    setSelectedMissionId(null);
    setEvents([]);
    setAdminNotice(`Workspace activo: ${target}`);
  }

  async function handleLogin(e: React.FormEvent) {
    e.preventDefault();
    if (!authUsername.trim() || !authPassword) return;
    setAuthBusy(true);
    setErrorMsg(null);
    setAdminNotice(null);
    try {
      const res = await loginWithCredentials(config.apiUrl, authUsername, authPassword);
      setConfig((c) => ({ ...c, bearerToken: res.access_token }));
      setAuthPassword("");
      setAdminNotice(`Sesión iniciada (${res.token_type}).`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Error de autenticación");
    } finally {
      setAuthBusy(false);
    }
  }

  async function handleLogout() {
    setAuthBusy(true);
    setErrorMsg(null);
    setAdminNotice(null);
    try {
      const res = await logoutSession(config);
      setAdminNotice(`Sesión cerrada (${res.status}).`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Error al cerrar sesión");
    } finally {
      setConfig((c) => ({ ...c, bearerToken: "" }));
      setWorkspaces([]);
      setAuthBusy(false);
    }
  }

  async function handleFetchWorkspaces() {
    if (!config.bearerToken.trim()) return;
    setAuthBusy(true);
    setErrorMsg(null);
    setAdminNotice(null);
    try {
      const list = await fetchWorkspaces(config);
      setWorkspaces(list);
      setAdminNotice(`Workspaces autorizados: ${list.length}`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "No autorizado para listar workspaces");
    } finally {
      setAuthBusy(false);
    }
  }

  async function handleRegisterWorkspace(e: React.FormEvent) {
    e.preventDefault();
    const wsId = newWorkspaceId.trim();
    if (!wsId || !config.bearerToken.trim()) return;
    setAuthBusy(true);
    setErrorMsg(null);
    setAdminNotice(null);
    try {
      const res = await registerWorkspace(config, wsId);
      setWorkspaces((prev) => (prev.includes(res.workspace_id) ? prev : [...prev, res.workspace_id]));
      switchWorkspace(res.workspace_id);
      setNewWorkspaceId("");
      setAdminNotice(`Workspace "${res.workspace_id}" (${res.status}).`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "No se pudo registrar el workspace");
    } finally {
      setAuthBusy(false);
    }
  }

  const hasToken = config.bearerToken.trim().length > 0;

  const activeMission = missions.find((m) => m.mission_id === selectedMissionId) || null;
  const awaitingConfirmation =
    activeMission?.status === "AWAITING_CONFIRMATION" ||
    (events.some((e) => e.event_type === "ConfirmationRequested") &&
      !events.some((e) =>
        ["ConfirmationApproved", "MissionCompleted", "MissionFailed", "MissionRejected"].includes(e.event_type)
      ));

  const latestCompletedEvent = [...events]
    .reverse()
    .find(
      (e) =>
        e.event_type === "MissionCompleted" &&
        typeof e.payload?.text_output === "string" &&
        e.payload.text_output.trim().length > 0
    );
  const latestFailedEvent = [...events]
    .reverse()
    .find(
      (e) =>
        e.event_type === "MissionFailed" &&
        typeof e.payload?.message === "string" &&
        e.payload.message.trim().length > 0
    );
  const latestAssistantOutput =
    (typeof latestCompletedEvent?.payload?.text_output === "string"
      ? latestCompletedEvent.payload.text_output.trim()
      : "") ||
    (activeMission?.last_output?.trim() || "") ||
    (typeof latestFailedEvent?.payload?.message === "string"
      ? latestFailedEvent.payload.message.trim()
      : "");

  const skillOptions = Array.from(
    new Set([
      ...(systemStatus?.skills ?? []).map((s) => `skill:${s}`),
      ...(systemStatus?.capabilities ?? []).filter((c) => c.startsWith("skill:")),
    ])
  ).sort();
  const mcpOptions = Array.from(
    new Set([
      ...(systemStatus?.mcp_tools ?? []).map((t) => `mcp:${t}`),
      ...(systemStatus?.capabilities ?? []).filter((c) => c.startsWith("mcp:")),
    ])
  ).sort();
  const omnichannelOptions = (systemStatus?.capabilities ?? [])
    .filter(
      (c) =>
        c.includes("GMAIL") ||
        c.includes("GDRIVE") ||
        c.includes("WHATSAPP")
    )
    .sort();
  const coreOptions = (systemStatus?.capabilities ?? [])
    .filter(
      (c) =>
        !c.startsWith("skill:") &&
        !c.startsWith("mcp:") &&
        !c.includes("GMAIL") &&
        !c.includes("GDRIVE") &&
        !c.includes("WHATSAPP")
    )
    .sort();

  return (
    <main className="shell">
      <header className="topbar">
        <div className="brand">
          <h1>JARVIS IA // Mission Control</h1>
          <span>Consola React/Next.js · Multi-Tenant · Tiempo Real</span>
        </div>
        <div className="row">
          <span className={badgeClass(readiness?.status ?? "error")}>
            Gateway: {readiness?.status?.toUpperCase() ?? "OFFLINE"}
          </span>
          {systemStatus?.llm?.providers?.map((p) => (
            <span key={`${p.role}-${p.name}`} className="pill ok">
              {p.role}: {p.name} ({p.model || "default"})
            </span>
          ))}
          <button type="button" className="btn-secondary" onClick={() => setAdminOpen((v) => !v)}>
            {adminOpen ? "Ocultar Auth / Workspaces" : "Auth & Workspaces"}
          </button>
          <button
            type="button"
            className="btn-secondary"
            onClick={() => {
              const next = !omnichannelOpen;
              setOmnichannelOpen(next);
              if (next) void handleLoadOmnichannel(true);
            }}
          >
            {omnichannelOpen
              ? "Ocultar Omnicanal"
              : `Omnicanal & Copiloto (${systemStatus?.omnichannel?.pending_count ?? 0})`}
          </button>
          <button type="button" className="btn-secondary" onClick={() => void refreshAll()}>
            Sincronizar
          </button>
        </div>
      </header>

      <section className="config-bar" aria-label="Configuración de conexión">
        <div className="field">
          <label htmlFor="api-url">API Gateway URL</label>
          <input
            id="api-url"
            value={config.apiUrl}
            onChange={(e) => setConfig((c) => ({ ...c, apiUrl: e.target.value }))}
          />
        </div>
        <div className="field">
          <label htmlFor="workspace-id">X-Workspace-ID</label>
          <input
            id="workspace-id"
            value={config.workspaceId}
            onChange={(e) => setConfig((c) => ({ ...c, workspaceId: e.target.value }))}
          />
        </div>
        <div className="field">
          <label htmlFor="session-id">Session ID (Multi-Turno)</label>
          <input
            id="session-id"
            value={sessionId}
            onChange={(e) => setSessionId(e.target.value)}
          />
        </div>
        <div className="field">
          <label htmlFor="bearer-token">Bearer Token (RBAC)</label>
          <input
            id="bearer-token"
            type="password"
            placeholder="Opcional si AUTH=false"
            value={config.bearerToken}
            onChange={(e) => setConfig((c) => ({ ...c, bearerToken: e.target.value }))}
          />
        </div>
      </section>

      {adminOpen && (
        <section className="card" aria-label="Administración de autenticación y workspaces">
          <div className="mission-meta">
            <h2>Operador Auth &amp; Workspaces</h2>
            <div className="row">
              <span className={hasToken ? "pill ok" : "pill warn"}>
                {hasToken ? "Sesión Bearer Activa" : "Sin Token Activo"}
              </span>
              {adminNotice && <span className="mono">{adminNotice}</span>}
            </div>
          </div>

          <div className="config-bar">
            <form onSubmit={handleLogin} className="field">
              <label htmlFor="auth-username">Autenticación Operador</label>
              <div className="row">
                <input
                  id="auth-username"
                  placeholder="Usuario"
                  value={authUsername}
                  onChange={(e) => setAuthUsername(e.target.value)}
                />
                <input
                  id="auth-password"
                  type="password"
                  placeholder="Contraseña"
                  value={authPassword}
                  onChange={(e) => setAuthPassword(e.target.value)}
                />
                <button
                  type="submit"
                  className="btn-primary"
                  disabled={authBusy || !authUsername.trim() || !authPassword}
                >
                  {authBusy ? "Procesando..." : "Iniciar sesión"}
                </button>
                {hasToken && (
                  <button
                    type="button"
                    className="btn-secondary"
                    disabled={authBusy}
                    onClick={() => void handleLogout()}
                  >
                    Cerrar sesión
                  </button>
                )}
              </div>
            </form>

            <form onSubmit={handleRegisterWorkspace} className="field">
              <label htmlFor="new-workspace-id">Administración Workspaces (Admin)</label>
              <div className="row">
                <input
                  id="new-workspace-id"
                  placeholder="nuevo_workspace_id"
                  value={newWorkspaceId}
                  onChange={(e) => setNewWorkspaceId(e.target.value)}
                />
                <button
                  type="submit"
                  className="btn-primary"
                  disabled={authBusy || !hasToken || !newWorkspaceId.trim()}
                >
                  Registrar Workspace
                </button>
                <button
                  type="button"
                  className="btn-secondary"
                  disabled={authBusy || !hasToken}
                  onClick={() => void handleFetchWorkspaces()}
                >
                  Listar Workspaces
                </button>
              </div>
            </form>
          </div>

          {workspaces.length > 0 && (
            <div className="row" aria-label="Workspaces autorizados">
              <span className="mono">Workspaces:</span>
              {workspaces.map((ws) => (
                <button
                  key={ws}
                  type="button"
                  className={ws === config.workspaceId ? "btn-primary" : "btn-secondary"}
                  onClick={() => switchWorkspace(ws)}
                >
                  {ws}
                </button>
              ))}
            </div>
          )}
        </section>
      )}

      {omnichannelOpen && (
        <section className="card" aria-label="Omnicanal y Copiloto">
          <div className="mission-meta">
            <h2>Omnicanal &amp; Copiloto (WhatsApp · Gmail · Drive)</h2>
            <div className="row">
              <span className={waStatus?.policy?.owner_phone ? "pill ok" : "pill warn"}>
                Owner WA: {waStatus?.policy?.owner_phone || "Sin configurar"}
              </span>
              <span className="pill ok">
                Copiloto: {waStatus?.policy?.copilot_default ? "Activo" : "Directo"}
              </span>
              {waStatus?.bridge_health && (
                <span className={waStatus.bridge_health.status === "ok" ? "pill ok" : "pill warn"}>
                  Puente WA: {String(waStatus.bridge_health.status ?? "desconocido")}
                </span>
              )}
              {omnichannelNotice && <span className="mono">{omnichannelNotice}</span>}
            </div>
          </div>

          <div className="config-bar">
            <form onSubmit={handleSaveWhatsAppPolicy} className="field">
              <label htmlFor="wa-owner-phone">Política WhatsApp (Owner / Whitelist)</label>
              <div className="row">
                <input
                  id="wa-owner-phone"
                  placeholder="Owner (ej. 5215512345678)"
                  value={waOwnerInput}
                  onChange={(e) => setWaOwnerInput(e.target.value)}
                />
                <input
                  id="wa-whitelist"
                  placeholder="Whitelist (sep. por coma)"
                  value={waWhitelistInput}
                  onChange={(e) => setWaWhitelistInput(e.target.value)}
                />
                <label className="row" style={{ gap: "0.35rem", fontSize: "0.85rem" }}>
                  <input
                    type="checkbox"
                    checked={waCopilotDefault}
                    onChange={(e) => setWaCopilotDefault(e.target.checked)}
                  />
                  Copiloto
                </label>
                <button type="submit" className="btn-primary" disabled={omnichannelBusy}>
                  Guardar Política
                </button>
                <button
                  type="button"
                  className="btn-secondary"
                  disabled={omnichannelBusy}
                  onClick={() => void handleLoadOmnichannel(true)}
                >
                  Sondear Puente WA
                </button>
              </div>
            </form>

            <div className="field">
              <label htmlFor="wa-drive-folder">Monitor Proactivo (Gmail + Drive → WhatsApp)</label>
              <div className="row">
                <input
                  id="wa-drive-folder"
                  placeholder="Drive Folder ID (opcional)"
                  value={waDriveFolderInput}
                  onChange={(e) => setWaDriveFolderInput(e.target.value)}
                />
                <button
                  type="button"
                  className="btn-primary"
                  disabled={omnichannelBusy}
                  onClick={() => void handleRunOmnichannelCheck()}
                >
                  {omnichannelBusy ? "Ejecutando..." : "Ejecutar Monitor Proactivo"}
                </button>
              </div>
              {omnichannelCheckResult && (
                <div className="mono" style={{ fontSize: "0.78rem", marginTop: "0.35rem" }}>
                  No leídos: {omnichannelCheckResult.unread_emails_count} · Urgentes:{" "}
                  {omnichannelCheckResult.urgent_emails_count} · Chunks Drive:{" "}
                  {omnichannelCheckResult.drive_chunks_synced} · Notificado:{" "}
                  {omnichannelCheckResult.owner_notified ? "Sí" : "No"}
                </div>
              )}
            </div>
          </div>

          <div style={{ marginTop: "0.75rem" }}>
            <h3 style={{ fontSize: "0.95rem", marginBottom: "0.4rem" }}>
              Bandeja Copiloto / Confirmaciones Pendientes ({waStatus?.pending?.length ?? 0})
            </h3>
            {!waStatus || waStatus.pending.length === 0 ? (
              <p className="mono">No hay borradores ni confirmaciones WhatsApp pendientes.</p>
            ) : (
              <div className="mission-list">
                {waStatus.pending.map((item) => (
                  <div key={item.item_id} className="event-card">
                    <div className="mission-meta">
                      <strong>
                        [{item.kind}] {item.sender_name || item.recipient_phone}
                      </strong>
                      <span className="mono">{item.item_id}</span>
                    </div>
                    {item.original_message && (
                      <div className="mono" style={{ fontSize: "0.8rem", marginTop: "0.25rem" }}>
                        Mensaje: {item.original_message}
                      </div>
                    )}
                    {item.proposed_reply && (
                      <div style={{ marginTop: "0.35rem" }}>
                        <strong>Propuesta:</strong> {item.proposed_reply}
                      </div>
                    )}
                    <div className="row" style={{ marginTop: "0.5rem" }}>
                      <button
                        type="button"
                        className="btn-approve"
                        disabled={omnichannelBusy}
                        onClick={() => void handleDecideWaPending(item.item_id, true)}
                      >
                        Aprobar y Enviar
                      </button>
                      <button
                        type="button"
                        className="btn-reject"
                        disabled={omnichannelBusy}
                        onClick={() => void handleDecideWaPending(item.item_id, false)}
                      >
                        Rechazar
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </section>
      )}

      {errorMsg && (
        <div className="adr002-banner" role="alert">
          <strong>Aviso operacional:</strong> {errorMsg}
        </div>
      )}

      <div className="grid">
        <aside className="card">
          <h2>Telemetría &amp; Capacidades</h2>
          <div className="telemetry-grid">
            <div className="metric-box">
              <div className="label">Tokens Workspace</div>
              <div className="value">{systemStatus?.llm?.workspace_usage?.total_tokens ?? 0}</div>
            </div>
            <div className="metric-box">
              <div className="label">Coste Estimado (USD)</div>
              <div className="value">${(systemStatus?.llm?.workspace_usage?.estimated_cost_usd ?? 0).toFixed(4)}</div>
            </div>
            <div className="metric-box">
              <div className="label">Skills Activas</div>
              <div className="value">{systemStatus?.skills?.length ?? 0}</div>
            </div>
            <div className="metric-box">
              <div className="label">Servidores MCP</div>
              <div className="value">{systemStatus?.mcp_servers?.length ?? 0}</div>
            </div>
          </div>

          <h2>Historial de Misiones ({missions.length})</h2>
          <div className="mission-list">
            {missions.length === 0 ? (
              <p className="mono">Sin misiones registradas en {config.workspaceId}.</p>
            ) : (
              missions.map((m) => {
                const outputPreview = m.last_output?.trim();
                return (
                  <button
                    key={m.mission_id}
                    type="button"
                    onClick={() => setSelectedMissionId(m.mission_id)}
                    className={`mission-item ${selectedMissionId === m.mission_id ? "active" : ""}`}
                  >
                    <div className="mission-meta">
                      <span className="mono">{m.mission_id.slice(0, 18)}</span>
                      <span className={badgeClass(m.status)}>{m.status}</span>
                    </div>
                    <div>{m.intent || "(sin intención textual)"}</div>
                    {outputPreview && (
                      <div className="mono" style={{ color: "var(--muted)", fontSize: "0.75rem" }}>
                        {outputPreview.length > 100 ? `${outputPreview.slice(0, 100)}...` : outputPreview}
                      </div>
                    )}
                  </button>
                );
              })
            )}
          </div>
        </aside>

        <section className="card">
          <h2>Despachar Nueva Misión / Conversación</h2>
          <form onSubmit={handleSubmit} className="field">
            <div className="row">
              <label htmlFor="target-capability" className="mono" style={{ fontSize: "0.8rem" }}>
                Capacidad / Skill / MCP:
              </label>
              <select
                id="target-capability"
                value={targetCapability}
                onChange={(e) => setTargetCapability(e.target.value)}
                style={{ minWidth: "260px" }}
              >
                <option value="">Automático (IA)</option>
                {skillOptions.length > 0 && (
                  <optgroup label="Skills Declarativas">
                    {skillOptions.map((opt) => (
                      <option key={opt} value={opt}>
                        {opt}
                      </option>
                    ))}
                  </optgroup>
                )}
                {mcpOptions.length > 0 && (
                  <optgroup label="Herramientas MCP">
                    {mcpOptions.map((opt) => (
                      <option key={opt} value={opt}>
                        {opt}
                      </option>
                    ))}
                  </optgroup>
                )}
                {omnichannelOptions.length > 0 && (
                  <optgroup label="Omnicanal (Gmail · Drive · WhatsApp)">
                    {omnichannelOptions.map((opt) => (
                      <option key={opt} value={opt}>
                        {opt}
                      </option>
                    ))}
                  </optgroup>
                )}
                {coreOptions.length > 0 && (
                  <optgroup label="Capacidades Core">
                    {coreOptions.map((opt) => (
                      <option key={opt} value={opt}>
                        {opt}
                      </option>
                    ))}
                  </optgroup>
                )}
              </select>
            </div>
            <textarea
              rows={3}
              placeholder="Describe el objetivo para JARVIS (ej. Analiza logs recientes, resume arquitectura o ejecuta herramienta autorizada)..."
              value={intent}
              onChange={(e) => setIntent(e.target.value)}
            />
            <div className="row">
              <button type="submit" className="btn-primary" disabled={busy || !intent.trim()}>
                {busy ? "Enviando..." : "Ejecutar Misión"}
              </button>
              {selectedMissionId && (
                <span className="mono">Stream activo: {selectedMissionId}</span>
              )}
            </div>
          </form>

          {selectedMissionId && awaitingConfirmation && (
            <div className="adr002-banner" role="region" aria-label="Confirmación ADR-002 requerida">
              <strong>ADR-002 // Confirmación Humana Requerida</strong>
              <span>
                Esta misión solicitó aprobación explícita antes de ejecutar una acción sensible
                {activeMission?.pending_action?.reason ? `: ${activeMission.pending_action.reason}` : "."}
              </span>
              <input
                placeholder="Motivo de decisión (opcional)"
                value={confirmReason}
                onChange={(e) => setConfirmReason(e.target.value)}
              />
              <div className="row">
                <button
                  type="button"
                  className="btn-approve"
                  disabled={busy}
                  onClick={() => void handleConfirm(selectedMissionId, true)}
                >
                  Aprobar Ejecución
                </button>
                <button
                  type="button"
                  className="btn-reject"
                  disabled={busy}
                  onClick={() => void handleConfirm(selectedMissionId, false)}
                >
                  Rechazar Misión
                </button>
              </div>
            </div>
          )}

          {selectedMissionId && latestAssistantOutput && (
            <div
              className="event-card"
              role="region"
              aria-label="Respuesta de JARVIS"
              style={{ marginBottom: "1rem", borderColor: "var(--accent, #38bdf8)" }}
            >
              <div className="mission-meta">
                <strong>Respuesta de JARVIS</strong>
                {activeMission?.status && (
                  <span className={badgeClass(activeMission.status)}>{activeMission.status}</span>
                )}
              </div>
              <div style={{ whiteSpace: "pre-wrap", lineHeight: 1.55, marginTop: "0.5rem" }}>
                {latestAssistantOutput}
              </div>
            </div>
          )}

          <h2>Timeline WebSocket en Vivo ({events.length})</h2>
          <div className="timeline">
            {events.length === 0 ? (
              <p className="mono">
                Selecciona o lanza una misión para inspeccionar su stream en `/api/v1/ws/missions/&#123;id&#125;`.
              </p>
            ) : (
              events.map((evt) => (
                <article key={evt.event_id} className="event-card">
                  <div className="mission-meta">
                    <strong>{evt.event_type}</strong>
                    <span className="mono">{new Date(evt.timestamp * 1000).toLocaleTimeString()}</span>
                  </div>
                  <pre>{JSON.stringify(evt.payload, null, 2)}</pre>
                </article>
              ))
            )}
          </div>
        </section>
      </div>
    </main>
  );
}
