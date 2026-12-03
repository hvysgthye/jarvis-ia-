"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  confirmMission,
  fetchMissions,
  fetchReadiness,
  fetchSystemStatus,
  fetchWorkspaces,
  JarvisConnectionConfig,
  loginWithCredentials,
  logoutSession,
  MissionEventFrame,
  MissionSummary,
  openMissionWebSocket,
  ReadinessResponse,
  registerWorkspace,
  submitMission,
  SystemStatusResponse,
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
      const res = await submitMission(config, intent.trim(), sessionId);
      setIntent("");
      setSelectedMissionId(res.correlation_id);
      await refreshAll();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Fallo al enviar misión");
    } finally {
      setBusy(false);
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
