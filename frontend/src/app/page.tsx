"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ChatThreadView } from "@/components/ChatThreadView";
import { CockpitWorkspaceView } from "@/components/cockpit/CockpitWorkspaceView";
import { KnowledgeSreExplorer } from "@/components/KnowledgeSreExplorer";
import { OmnichannelCenter } from "@/components/OmnichannelCenter";
import { ReactorState, StarkArcReactor } from "@/components/StarkArcReactor";
import { VoiceActivityState, VoiceClapController } from "@/components/VoiceClapController";
import {
  confirmMission,
  deleteSession,
  fetchMissions,
  fetchReadiness,
  fetchSessionHistory,
  fetchSessions,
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
  SessionSummary,
  SessionTurn,
  submitMission,
  SystemStatusResponse,
} from "@/lib/jarvisApi";

const DEFAULT_API_URL = process.env.NEXT_PUBLIC_JARVIS_API_URL || "http://127.0.0.1:8000";

type ConsoleTab = "cockpit" | "chat" | "hud" | "omnichannel" | "explorer" | "auth";
type ThemeMode = "mission" | "hud";

function badgeClass(status: string): string {
  const s = status.toUpperCase();
  if (s === "COMPLETED" || s === "READY" || s === "OK") return "pill ok";
  if (s === "AWAITING_CONFIRMATION" || s === "IN_PROGRESS" || s === "PENDING" || s === "ACCEPTED") {
    return "pill warn";
  }
  return "pill err";
}

export default function JarvisConsolePage() {
  const [themeMode, setThemeMode] = useState<ThemeMode>("mission");
  const [activeTab, setActiveTab] = useState<ConsoleTab>("chat");
  const [configOpen, setConfigOpen] = useState<boolean>(true);

  const [config, setConfig] = useState<JarvisConnectionConfig>({
    apiUrl: DEFAULT_API_URL,
    workspaceId: "default_workspace",
    bearerToken: "",
    userId: "hector",
  });
  const [sessionId, setSessionId] = useState<string>("web_session_1");
  const [intent, setIntent] = useState<string>("");
  const [targetCapability, setTargetCapability] = useState<string>("");

  const [readiness, setReadiness] = useState<ReadinessResponse | null>(null);
  const [systemStatus, setSystemStatus] = useState<SystemStatusResponse | null>(null);
  const [missions, setMissions] = useState<MissionSummary[]>([]);
  const [selectedMissionId, setSelectedMissionId] = useState<string | null>(null);
  const [events, setEvents] = useState<MissionEventFrame[]>([]);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState<boolean>(false);
  const [confirmReason, setConfirmReason] = useState<string>("");

  // Multi-turn SQLite sessions
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [sessionHistory, setSessionHistory] = useState<SessionTurn[]>([]);
  const [sessionsBusy, setSessionsBusy] = useState<boolean>(false);

  // Voice & HUD reactive telemetry
  const [voiceState, setVoiceState] = useState<VoiceActivityState>("IDLE");
  const [audioLevel, setAudioLevel] = useState<number>(0);

  // Auth & Workspaces
  const [authUsername, setAuthUsername] = useState<string>("");
  const [authPassword, setAuthPassword] = useState<string>("");
  const [authBusy, setAuthBusy] = useState<boolean>(false);
  const [workspaces, setWorkspaces] = useState<string[]>([]);
  const [newWorkspaceId, setNewWorkspaceId] = useState<string>("");
  const [adminNotice, setAdminNotice] = useState<string | null>(null);

  const wsRef = useRef<WebSocket | null>(null);

  useEffect(() => {
    if (typeof document !== "undefined") {
      document.documentElement.setAttribute("data-theme", themeMode);
    }
  }, [themeMode]);

  const refreshSessions = useCallback(async () => {
    setSessionsBusy(true);
    try {
      const [list, history] = await Promise.all([
        fetchSessions(config).catch(() => [] as SessionSummary[]),
        sessionId.trim()
          ? fetchSessionHistory(config, sessionId.trim()).catch(() => [] as SessionTurn[])
          : Promise.resolve([] as SessionTurn[]),
      ]);
      setSessions(list);
      setSessionHistory(history);
    } finally {
      setSessionsBusy(false);
    }
  }, [config, sessionId]);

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

    await refreshSessions();
  }, [config, refreshSessions]);

  useEffect(() => {
    void refreshAll();
    const timer = window.setInterval(() => {
      void refreshAll();
    }, 10000);
    return () => window.clearInterval(timer);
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

  const dispatchMissionText = useCallback(
    async (missionText: string, capabilityOverride?: string) => {
      const clean = missionText.trim();
      if (!clean) return;
      setBusy(true);
      setErrorMsg(null);
      try {
        const cap = capabilityOverride !== undefined ? capabilityOverride : targetCapability;
        const res = await submitMission(config, clean, sessionId, cap || undefined);
        setIntent("");
        setSelectedMissionId(res.correlation_id);
        await refreshAll();
      } catch (err) {
        setErrorMsg(err instanceof Error ? err.message : "Fallo al enviar misión");
      } finally {
        setBusy(false);
      }
    },
    [config, sessionId, targetCapability, refreshAll]
  );

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    await dispatchMissionText(intent);
  }

  async function handleConfirm(missionId: string, approved: boolean) {
    setBusy(true);
    setErrorMsg(null);
    try {
      await confirmMission(
        config,
        missionId,
        approved,
        confirmReason || (approved ? "Aprobado por operador" : "Rechazado por operador")
      );
      setConfirmReason("");
      await refreshAll();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Error enviando confirmación ADR-002");
    } finally {
      setBusy(false);
    }
  }

  function handleSelectSession(nextId: string) {
    setSessionId(nextId);
    setSelectedMissionId(null);
    setEvents([]);
  }

  function handleNewSession() {
    const nextId = `web_session_${Date.now().toString(36)}`;
    setSessionId(nextId);
    setSessionHistory([]);
    setSelectedMissionId(null);
    setEvents([]);
  }

  async function handleDeleteSession(targetId: string) {
    try {
      await deleteSession(config, targetId);
      setSessions((prev) => prev.filter((s) => s.session_id !== targetId));
      if (targetId === sessionId) {
        setSessionHistory([]);
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Error eliminando sesión");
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

  const latestResponseKey = `${selectedMissionId || "none"}:${latestAssistantOutput.slice(0, 48)}:${latestAssistantOutput.length}`;

  const reactorState: ReactorState = useMemo(() => {
    if (voiceState === "SPEAKING") return "SPEAKING";
    if (voiceState === "LISTENING") return "LISTENING";
    if (awaitingConfirmation) return "AWAITING_CONFIRMATION";
    if (busy || activeMission?.status === "IN_PROGRESS" || activeMission?.status === "PENDING") {
      return "RUNNING";
    }
    return "IDLE";
  }, [voiceState, awaitingConfirmation, busy, activeMission?.status]);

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
    .filter((c) => c.includes("GMAIL") || c.includes("GDRIVE") || c.includes("WHATSAPP"))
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

  const handleVoiceTranscript = useCallback(
    (text: string, autoSubmit: boolean) => {
      if (autoSubmit) {
        void dispatchMissionText(text);
      } else {
        setIntent((prev) => (prev ? `${prev} ${text}` : text));
      }
    },
    [dispatchMissionText]
  );

  const handleDoubleClap = useCallback(() => {
    setThemeMode("hud");
    setActiveTab("hud");
  }, []);

  const handleUrlModeDetected = useCallback((mode: "hud" | "mission") => {
    setThemeMode(mode);
    if (mode === "hud") {
      setActiveTab("hud");
    }
  }, []);

  function activateThemeMode(mode: ThemeMode) {
    setThemeMode(mode);
    if (mode === "hud" && activeTab === "chat") {
      setActiveTab("hud");
    } else if (mode === "mission" && activeTab === "hud") {
      setActiveTab("chat");
    }
  }

  return (
    <main className="shell" data-theme={themeMode}>
      <div className="shell-inner">
        <header className="topbar">
          <div className="brand">
            <StarkArcReactor
              state={reactorState}
              size="compact"
              audioLevel={audioLevel}
              onClick={() => setActiveTab("hud")}
            />
            <div className="brand-titles">
              <h1>{themeMode === "hud" ? "JARVIS IA // STARK HUD" : "JARVIS IA // Mission Control"}</h1>
              <span>Consola Unificada Dual-Mode · Multi-Tenant · Voz &amp; Omnicanal</span>
            </div>
          </div>

          <div className="row">
            <div className="mode-switch" role="group" aria-label="Modo de Consola">
              <button
                type="button"
                className={themeMode === "mission" ? "active" : ""}
                onClick={() => activateThemeMode("mission")}
              >
                Mission Control
              </button>
              <button
                type="button"
                className={themeMode === "hud" ? "active" : ""}
                onClick={() => activateThemeMode("hud")}
              >
                Stark HUD
              </button>
            </div>

            <span className={badgeClass(readiness?.status ?? "error")}>
              Gateway: {readiness?.status?.toUpperCase() ?? "OFFLINE"}
            </span>
            {systemStatus?.llm?.providers?.map((p) => (
              <span key={`${p.role}-${p.name}`} className="pill ok">
                {p.role}: {p.name} ({p.model || "default"})
              </span>
            ))}
            <button type="button" className="btn-secondary btn-sm" onClick={() => setConfigOpen((v) => !v)}>
              {configOpen ? "Ocultar Conexión" : "Conexión"}
            </button>
            <button type="button" className="btn-secondary btn-sm" onClick={() => void refreshAll()}>
              Sincronizar
            </button>
          </div>
        </header>

        {configOpen && (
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
              <label htmlFor="user-id">X-User-ID</label>
              <input
                id="user-id"
                value={config.userId ?? ""}
                onChange={(e) => setConfig((c) => ({ ...c, userId: e.target.value }))}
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
        )}

        <nav className="nav-tabs" aria-label="Navegación principal">
          <button
            type="button"
            className={`nav-tab ${activeTab === "cockpit" ? "active" : ""}`}
            onClick={() => setActiveTab("cockpit")}
          >
            Cockpit Cognitivo
          </button>
          <button
            type="button"
            className={`nav-tab ${activeTab === "chat" ? "active" : ""}`}
            onClick={() => setActiveTab("chat")}
          >
            Chat &amp; Misiones
          </button>
          <button
            type="button"
            className={`nav-tab ${activeTab === "hud" ? "active" : ""}`}
            onClick={() => {
              setThemeMode("hud");
              setActiveTab("hud");
            }}
          >
            Stark HUD
          </button>
          <button
            type="button"
            className={`nav-tab ${activeTab === "omnichannel" ? "active" : ""}`}
            onClick={() => setActiveTab("omnichannel")}
          >
            Centro Omnicanal ({systemStatus?.omnichannel?.pending_count ?? 0})
          </button>
          <button
            type="button"
            className={`nav-tab ${activeTab === "explorer" ? "active" : ""}`}
            onClick={() => setActiveTab("explorer")}
          >
            Memoria, Skills &amp; SRE
          </button>
          <button
            type="button"
            className={`nav-tab ${activeTab === "auth" ? "active" : ""}`}
            onClick={() => setActiveTab("auth")}
          >
            Auth &amp; Workspaces
          </button>
        </nav>

        {errorMsg && (
          <div className="adr002-banner" role="alert">
            <strong>Aviso operacional:</strong> {errorMsg}
          </div>
        )}

        {/* Persistent Voice/Clap controller so STT/TTS/Clap stays live across Chat & HUD switches */}
        <div style={{ display: activeTab === "chat" || activeTab === "hud" ? "block" : "none" }}>
          <VoiceClapController
            latestAssistantText={latestAssistantOutput}
            latestResponseKey={latestResponseKey}
            onTranscript={handleVoiceTranscript}
            onDoubleClap={handleDoubleClap}
            onUrlModeDetected={handleUrlModeDetected}
            onVoiceStateChange={setVoiceState}
            onAudioLevel={setAudioLevel}
            compact={activeTab === "chat"}
          />
        </div>

        {activeTab === "cockpit" && <CockpitWorkspaceView config={config} />}

        {activeTab === "chat" && (
          <ChatThreadView
            workspaceId={config.workspaceId}
            sessionId={sessionId}
            onSelectSession={handleSelectSession}
            onNewSession={handleNewSession}
            onDeleteSession={handleDeleteSession}
            sessions={sessions}
            sessionHistory={sessionHistory}
            sessionsBusy={sessionsBusy}
            missions={missions}
            selectedMissionId={selectedMissionId}
            onSelectMission={setSelectedMissionId}
            activeMission={activeMission}
            events={events}
            awaitingConfirmation={awaitingConfirmation}
            confirmReason={confirmReason}
            onConfirmReasonChange={setConfirmReason}
            onConfirmMission={handleConfirm}
            latestAssistantOutput={latestAssistantOutput}
            intent={intent}
            onIntentChange={setIntent}
            targetCapability={targetCapability}
            onTargetCapabilityChange={setTargetCapability}
            skillOptions={skillOptions}
            mcpOptions={mcpOptions}
            omnichannelOptions={omnichannelOptions}
            coreOptions={coreOptions}
            busy={busy}
            onSubmitMission={handleSubmit}
          />
        )}

        {activeTab === "hud" && (
          <div className="hud-stage">
            <section className="card hud-hero-card" aria-label="Stark HUD Arc Reactor">
              <div className="mission-meta" style={{ width: "100%" }}>
                <h2>Núcleo Holográfico // {config.workspaceId}</h2>
                <span className="pill ok">60 FPS TELEMETRY</span>
              </div>

              <StarkArcReactor
                state={reactorState}
                size="hero"
                audioLevel={audioLevel}
              />

              <form onSubmit={(e) => void handleSubmit(e)} className="field" style={{ width: "100%" }}>
                <label htmlFor="hud-command-input">Comando Directo al HUD</label>
                <div className="row">
                  <input
                    id="hud-command-input"
                    placeholder="Dicta o escribe una orden para JARVIS..."
                    value={intent}
                    onChange={(e) => setIntent(e.target.value)}
                    style={{ flex: 1, minWidth: "220px" }}
                  />
                  <button type="submit" className="btn-primary" disabled={busy || !intent.trim()}>
                    {busy ? "Procesando..." : "Despachar"}
                  </button>
                </div>
              </form>

              {selectedMissionId && awaitingConfirmation && (
                <div className="adr002-banner" style={{ width: "100%", textAlign: "left" }}>
                  <strong>ADR-002 // Confirmación Requerida</strong>
                  <span>{activeMission?.pending_action?.reason || "Acción sensible pendiente."}</span>
                  <div className="row">
                    <button
                      type="button"
                      className="btn-approve"
                      disabled={busy}
                      onClick={() => void handleConfirm(selectedMissionId, true)}
                    >
                      Aprobar
                    </button>
                    <button
                      type="button"
                      className="btn-reject"
                      disabled={busy}
                      onClick={() => void handleConfirm(selectedMissionId, false)}
                    >
                      Rechazar
                    </button>
                  </div>
                </div>
              )}

              {latestAssistantOutput && (
                <div
                  className="event-card jarvis-response-card"
                  role="region"
                  aria-label="Respuesta de JARVIS"
                  style={{ width: "100%", textAlign: "left" }}
                >
                  <div className="mission-meta">
                    <strong>Respuesta de JARVIS</strong>
                    {activeMission?.status && (
                      <span className={badgeClass(activeMission.status)}>{activeMission.status}</span>
                    )}
                  </div>
                  <div style={{ whiteSpace: "pre-wrap", lineHeight: 1.55, marginTop: "0.45rem" }}>
                    {latestAssistantOutput}
                  </div>
                </div>
              )}
            </section>

            <section className="card hud-telemetry-panel" aria-label="Telemetría HUD en Vivo">
              <h2>Telemetría de Sistemas</h2>
              <div className="telemetry-grid">
                <div className="metric-box">
                  <div className="label">Core Engine</div>
                  <div className="value">{systemStatus?.core_state ?? "OFFLINE"}</div>
                </div>
                <div className="metric-box">
                  <div className="label">Tokens Workspace</div>
                  <div className="value">{systemStatus?.llm?.workspace_usage?.total_tokens ?? 0}</div>
                </div>
                <div className="metric-box">
                  <div className="label">Skills Activas</div>
                  <div className="value">{systemStatus?.skills?.length ?? 0}</div>
                </div>
                <div className="metric-box">
                  <div className="label">Copiloto Pendientes</div>
                  <div className="value">{systemStatus?.omnichannel?.pending_count ?? 0}</div>
                </div>
              </div>

              <h2>Últimas Misiones</h2>
              <div className="mission-list">
                {missions.slice(0, 8).map((m) => (
                  <button
                    key={m.mission_id}
                    type="button"
                    className={`mission-item ${selectedMissionId === m.mission_id ? "active" : ""}`}
                    onClick={() => setSelectedMissionId(m.mission_id)}
                  >
                    <div className="mission-meta">
                      <span className="mono">{m.mission_id.slice(0, 16)}</span>
                      <span className={badgeClass(m.status)}>{m.status}</span>
                    </div>
                    <div>{m.intent || "(sin intención)"}</div>
                  </button>
                ))}
              </div>
            </section>
          </div>
        )}

        {activeTab === "omnichannel" && (
          <OmnichannelCenter
            config={config}
            onDispatchCapabilityMission={async (cap, prompt) => {
              setTargetCapability(cap);
              setActiveTab("chat");
              await dispatchMissionText(prompt, cap);
            }}
            onRefreshSystemStatus={refreshAll}
          />
        )}

        {activeTab === "explorer" && (
          <KnowledgeSreExplorer
            config={config}
            systemStatus={systemStatus}
            onUseCapabilityInChat={(capVal, suggestedPrompt) => {
              setTargetCapability(capVal);
              if (suggestedPrompt) {
                setIntent(suggestedPrompt);
              }
              setActiveTab("chat");
            }}
          />
        )}

        {activeTab === "auth" && (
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
              <form onSubmit={(e) => void handleLogin(e)} className="field">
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

              <form onSubmit={(e) => void handleRegisterWorkspace(e)} className="field">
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
      </div>
    </main>
  );
}
