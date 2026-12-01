"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  confirmMission,
  fetchMissions,
  fetchReadiness,
  fetchSystemStatus,
  JarvisConnectionConfig,
  MissionEventFrame,
  MissionSummary,
  openMissionWebSocket,
  ReadinessResponse,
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

  const activeMission = missions.find((m) => m.mission_id === selectedMissionId) || null;
  const awaitingConfirmation =
    activeMission?.status === "AWAITING_CONFIRMATION" ||
    (events.some((e) => e.event_type === "ConfirmationRequested") &&
      !events.some((e) =>
        ["ConfirmationApproved", "MissionCompleted", "MissionFailed", "MissionRejected"].includes(e.event_type)
      ));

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
              missions.map((m) => (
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
                </button>
              ))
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
