"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ChatThreadView } from "@/components/ChatThreadView";
import { CockpitWorkspaceView } from "@/components/cockpit/CockpitWorkspaceView";
import { KnowledgeSreExplorer } from "@/components/KnowledgeSreExplorer";
import { OmnichannelCenter } from "@/components/OmnichannelCenter";
import { ReactorState, StarkArcReactor } from "@/components/StarkArcReactor";
import { VoiceActivityState, VoiceClapController } from "@/components/VoiceClapController";
import {
  AuthSessionResponse,
  confirmMission,
  deleteSession,
  fetchAuthSession,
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
  requestWsTicket,
  SessionSummary,
  SessionTurn,
  submitMission,
  SystemStatusResponse,
} from "@/lib/jarvisApi";

const DEFAULT_API_URL = process.env.NEXT_PUBLIC_JARVIS_API_URL || "http://127.0.0.1:8000";
const WS_BACKOFF_MS = [1000, 2000, 5000, 15000];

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
  const [configOpen, setConfigOpen] = useState<boolean>(false);

  const initialConfig: JarvisConnectionConfig = {
    apiUrl: DEFAULT_API_URL,
    workspaceId: "default_workspace",
    bearerToken: "",
    userId: "hector",
  };
  const [draftConfig, setDraftConfig] = useState<JarvisConnectionConfig>(initialConfig);
  const [appliedConfig, setAppliedConfig] = useState<JarvisConnectionConfig>(initialConfig);

  const [sessionId, setSessionId] = useState<string>("web_session_1");
  const [intent, setIntent] = useState<string>("");
  const [targetCapability, setTargetCapability] = useState<string>("");

  const [readiness, setReadiness] = useState<ReadinessResponse | null>(null);
  const [authSession, setAuthSession] = useState<AuthSessionResponse | null>(null);
  const [authenticated, setAuthenticated] = useState<boolean>(false);
  const [pageHidden, setPageHidden] = useState<boolean>(() =>
    typeof document !== "undefined" ? document.hidden : false
  );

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

  // Voice & HUD reactive telemetry + explicit global microphone visibility
  const [voiceState, setVoiceState] = useState<VoiceActivityState>("IDLE");
  const [audioLevel, setAudioLevel] = useState<number>(0);
  const [micActive, setMicActive] = useState<boolean>(false);
  const [voiceMountKey, setVoiceMountKey] = useState<number>(0);

  // Auth & Workspaces
  const [authUsername, setAuthUsername] = useState<string>("");
  const [authPassword, setAuthPassword] = useState<string>("");
  const [authBusy, setAuthBusy] = useState<boolean>(false);
  const [workspaces, setWorkspaces] = useState<string[]>([]);
  const [newWorkspaceId, setNewWorkspaceId] = useState<string>("");
  const [adminNotice, setAdminNotice] = useState<string | null>(null);

  const wsRef = useRef<WebSocket | null>(null);
  const pollAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    if (typeof document !== "undefined") {
      document.documentElement.setAttribute("data-theme", themeMode);
    }
  }, [themeMode]);

  // Track tab visibility so background polling pauses when document.hidden === true
  useEffect(() => {
    if (typeof document === "undefined") return;
    const onVisibilityChange = () => {
      setPageHidden(document.hidden);
    };
    document.addEventListener("visibilitychange", onVisibilityChange);
    return () => document.removeEventListener("visibilitychange", onVisibilityChange);
  }, []);

  // Debounce draftConfig -> appliedConfig (600ms) to avoid request storms on every keystroke
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setAppliedConfig((prev) => {
        if (
          prev.apiUrl === draftConfig.apiUrl &&
          prev.workspaceId === draftConfig.workspaceId &&
          prev.bearerToken === draftConfig.bearerToken &&
          prev.userId === draftConfig.userId
        ) {
          return prev;
        }
        return draftConfig;
      });
    }, 600);
    return () => window.clearTimeout(timer);
  }, [draftConfig]);

  const applyDraftNow = useCallback(() => {
    setAppliedConfig(draftConfig);
  }, [draftConfig]);

  const syncAuthenticatedUserId = useCallback((serverUserId?: string) => {
    const cleanUid = (serverUserId || "").trim();
    if (!cleanUid) return;
    setDraftConfig((prev) => (prev.userId === cleanUid ? prev : { ...prev, userId: cleanUid }));
    setAppliedConfig((prev) => (prev.userId === cleanUid ? prev : { ...prev, userId: cleanUid }));
  }, []);

  // Restore web session on F5 / initial mount via HttpOnly cookie (GET /api/v1/auth/session)
  const checkAuthSession = useCallback(
    async (signal?: AbortSignal): Promise<boolean> => {
      try {
        const sess = await fetchAuthSession(appliedConfig.apiUrl, appliedConfig.bearerToken, signal);
        setAuthSession(sess);
        const isAuthed = Boolean(sess.authenticated || !sess.auth_enabled);
        setAuthenticated(isAuthed);
        if (sess.authenticated && sess.auth_enabled !== false && sess.user_id?.trim()) {
          syncAuthenticatedUserId(sess.user_id);
        }
        return isAuthed;
      } catch (err) {
        if ((err as Error).name === "AbortError") {
          return authenticated;
        }
        setAuthenticated(false);
        return false;
      }
    },
    [appliedConfig.apiUrl, appliedConfig.bearerToken, authenticated, syncAuthenticatedUserId]
  );

  const refreshSessions = useCallback(
    async (signal?: AbortSignal) => {
      setSessionsBusy(true);
      try {
        const [list, history] = await Promise.all([
          fetchSessions(appliedConfig, signal).catch(() => [] as SessionSummary[]),
          sessionId.trim()
            ? fetchSessionHistory(appliedConfig, sessionId.trim(), signal).catch(() => [] as SessionTurn[])
            : Promise.resolve([] as SessionTurn[]),
        ]);
        if (!signal?.aborted) {
          setSessions(list);
          setSessionHistory(history);
        }
      } finally {
        if (!signal?.aborted) {
          setSessionsBusy(false);
        }
      }
    },
    [appliedConfig, sessionId]
  );

  const refreshAll = useCallback(async () => {
    if (pollAbortRef.current) {
      pollAbortRef.current.abort();
    }
    const ctrl = new AbortController();
    pollAbortRef.current = ctrl;

    try {
      const ready = await fetchReadiness(appliedConfig.apiUrl, ctrl.signal);
      if (ctrl.signal.aborted) return;
      setReadiness(ready);
      setErrorMsg(null);
    } catch (err) {
      if ((err as Error).name === "AbortError") return;
      setReadiness({ status: "unavailable" });
      setErrorMsg(err instanceof Error ? err.message : "Error de conexión");
      return;
    }

    const isAuthed = await checkAuthSession(ctrl.signal);
    if (ctrl.signal.aborted) return;
    if (!isAuthed) {
      setSystemStatus(null);
      setMissions([]);
      return;
    }

    try {
      const [statusData, missionList] = await Promise.all([
        fetchSystemStatus(appliedConfig, ctrl.signal),
        fetchMissions(appliedConfig, ctrl.signal),
      ]);
      if (ctrl.signal.aborted) return;
      setSystemStatus(statusData);
      setMissions(missionList);
    } catch (err) {
      if ((err as Error).name === "AbortError") return;
      setErrorMsg(err instanceof Error ? err.message : "No autenticado o workspace inválido");
    }

    await refreshSessions(ctrl.signal);
  }, [appliedConfig, checkAuthSession, refreshSessions]);

  // Initial sync on appliedConfig change
  useEffect(() => {
    const t = window.setTimeout(() => {
      void refreshAll();
    }, 0);
    return () => {
      window.clearTimeout(t);
      pollAbortRef.current?.abort();
    };
  }, [refreshAll]);

  // Periodic polling paused automatically when !authenticated or document.hidden === true
  useEffect(() => {
    if (!authenticated || pageHidden) return;
    const timer = window.setInterval(() => {
      if (typeof document !== "undefined" && document.hidden) return;
      void refreshAll();
    }, 10000);
    return () => window.clearInterval(timer);
  }, [authenticated, pageHidden, refreshAll]);

  // Mission WebSocket using single-use ephemeral ticket (/api/v1/auth/ws-ticket) + exponential backoff
  useEffect(() => {
    if (!selectedMissionId || !authenticated) return;

    let cancelled = false;
    let attempt = 0;
    let reconnectTimer: number | null = null;
    let activeSocket: WebSocket | null = null;
    const ticketAbort = new AbortController();

    const connectWithTicket = async (resetEvents: boolean) => {
      if (cancelled) return;
      if (resetEvents) {
        await Promise.resolve();
        if (cancelled) return;
        setEvents([]);
      }
      try {
        const ticketResp = await requestWsTicket(appliedConfig, selectedMissionId, ticketAbort.signal);
        if (cancelled) return;

        const socket = openMissionWebSocket(
          appliedConfig,
          selectedMissionId,
          ticketResp.ticket,
          (frame) => {
            attempt = 0;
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
          (wsErr) => {
            if (!cancelled) setErrorMsg(wsErr);
          },
          (closeEvt) => {
            if (cancelled) return;
            // Do not reconnect on explicit policy/auth rejection (1008) or clean close (1000)
            if (closeEvt.code === 1000 || closeEvt.code === 1008) return;
            const delay = WS_BACKOFF_MS[Math.min(attempt, WS_BACKOFF_MS.length - 1)];
            attempt += 1;
            reconnectTimer = window.setTimeout(() => {
              void connectWithTicket(false);
            }, delay);
          }
        );
        activeSocket = socket;
        wsRef.current = socket;
      } catch (err) {
        if (cancelled || (err as Error).name === "AbortError") return;
        const delay = WS_BACKOFF_MS[Math.min(attempt, WS_BACKOFF_MS.length - 1)];
        attempt += 1;
        setErrorMsg(err instanceof Error ? err.message : "Error solicitando ticket WebSocket");
        reconnectTimer = window.setTimeout(() => {
          void connectWithTicket(false);
        }, delay);
      }
    };

    void connectWithTicket(true);

    return () => {
      cancelled = true;
      ticketAbort.abort();
      if (reconnectTimer !== null) {
        window.clearTimeout(reconnectTimer);
      }
      if (activeSocket) {
        activeSocket.close(1000, "component_cleanup");
      }
      if (wsRef.current === activeSocket) {
        wsRef.current = null;
      }
    };
  }, [selectedMissionId, appliedConfig, authenticated, refreshAll]);

  const dispatchMissionText = useCallback(
    async (missionText: string, capabilityOverride?: string) => {
      const clean = missionText.trim();
      if (!clean) return;
      setBusy(true);
      setErrorMsg(null);
      try {
        const cap = capabilityOverride !== undefined ? capabilityOverride : targetCapability;
        const res = await submitMission(appliedConfig, clean, sessionId, cap || undefined);
        setIntent("");
        setSelectedMissionId(res.correlation_id);
        await refreshAll();
      } catch (err) {
        setErrorMsg(err instanceof Error ? err.message : "Fallo al enviar misión");
      } finally {
        setBusy(false);
      }
    },
    [appliedConfig, sessionId, targetCapability, refreshAll]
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
        appliedConfig,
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
      await deleteSession(appliedConfig, targetId);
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
    setDraftConfig((c) => ({ ...c, workspaceId: target }));
    setAppliedConfig((c) => ({ ...c, workspaceId: target }));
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
      const res = await loginWithCredentials(appliedConfig.apiUrl, authUsername, authPassword);
      setAuthPassword("");
      setAuthenticated(true);
      if (res.user_id?.trim()) {
        syncAuthenticatedUserId(res.user_id);
      }
      await checkAuthSession();
      setAdminNotice(`Sesión web HttpOnly iniciada (${res.token_type}).`);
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
      const res = await logoutSession(appliedConfig);
      setAdminNotice(`Sesión cerrada (${res.status}).`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Error al cerrar sesión");
    } finally {
      setDraftConfig((c) => ({ ...c, bearerToken: "" }));
      setAppliedConfig((c) => ({ ...c, bearerToken: "" }));
      setAuthenticated(false);
      setAuthSession(null);
      setWorkspaces([]);
      setAuthBusy(false);
    }
  }

  async function handleFetchWorkspaces() {
    if (!authenticated) return;
    setAuthBusy(true);
    setErrorMsg(null);
    setAdminNotice(null);
    try {
      const list = await fetchWorkspaces(appliedConfig);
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
    if (!wsId || !authenticated) return;
    setAuthBusy(true);
    setErrorMsg(null);
    setAdminNotice(null);
    try {
      const res = await registerWorkspace(appliedConfig, wsId);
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

  const isSessionActive = authenticated || appliedConfig.bearerToken.trim().length > 0;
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

  // Mount VoiceClapController only on Chat/HUD OR while microphone listening is explicitly active
  const shouldMountVoice = activeTab === "chat" || activeTab === "hud" || micActive;
  const draftDirty =
    draftConfig.apiUrl !== appliedConfig.apiUrl ||
    draftConfig.workspaceId !== appliedConfig.workspaceId ||
    draftConfig.userId !== appliedConfig.userId ||
    draftConfig.bearerToken !== appliedConfig.bearerToken;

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
              <span>Consola PWA Unificada · Cookies HttpOnly · Voz &amp; Omnicanal</span>
            </div>
          </div>

          <div className="row">
            {micActive && (
              <button
                type="button"
                className="pill err"
                aria-label="Micrófono activo; pulsar para desactivar escucha"
                onClick={() => {
                  setMicActive(false);
                  setVoiceState("IDLE");
                  setVoiceMountKey((k) => k + 1);
                }}
              >
                🎙️ MIC ACTIVO (Apagar)
              </button>
            )}

            <div className="mode-switch" role="group" aria-label="Modo de Consola">
              <button
                type="button"
                aria-pressed={themeMode === "mission"}
                className={themeMode === "mission" ? "active" : ""}
                onClick={() => activateThemeMode("mission")}
              >
                Mission Control
              </button>
              <button
                type="button"
                aria-pressed={themeMode === "hud"}
                className={themeMode === "hud" ? "active" : ""}
                onClick={() => activateThemeMode("hud")}
              >
                Stark HUD
              </button>
            </div>

            <span className={badgeClass(readiness?.status ?? "error")}>
              Gateway: {readiness?.status?.toUpperCase() ?? "OFFLINE"}
            </span>
            <span className={isSessionActive ? "pill ok" : "pill warn"}>
              {authSession?.username ? `Sesión: ${authSession.username}` : isSessionActive ? "Sesión Activa" : "Sin Sesión"}
            </span>
            {systemStatus?.llm?.providers?.map((p) => (
              <span key={`${p.role}-${p.name}`} className="pill ok">
                {p.role}: {p.name} ({p.model || "default"})
              </span>
            ))}
            <button
              type="button"
              className="btn-secondary btn-sm"
              aria-expanded={configOpen}
              onClick={() => setConfigOpen((v) => !v)}
            >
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
                value={draftConfig.apiUrl}
                onChange={(e) => setDraftConfig((c) => ({ ...c, apiUrl: e.target.value }))}
              />
            </div>
            <div className="field">
              <label htmlFor="workspace-id">X-Workspace-ID</label>
              <input
                id="workspace-id"
                value={draftConfig.workspaceId}
                onChange={(e) => setDraftConfig((c) => ({ ...c, workspaceId: e.target.value }))}
              />
            </div>
            <div className="field">
              <label htmlFor="user-id">X-User-ID</label>
              <input
                id="user-id"
                value={draftConfig.userId ?? ""}
                onChange={(e) => setDraftConfig((c) => ({ ...c, userId: e.target.value }))}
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
              <label htmlFor="bearer-token">Bearer Token (Opcional si usas Cookie HttpOnly)</label>
              <input
                id="bearer-token"
                type="password"
                placeholder="Solo override manual"
                value={draftConfig.bearerToken}
                onChange={(e) => setDraftConfig((c) => ({ ...c, bearerToken: e.target.value }))}
              />
            </div>
            <div className="field" style={{ justifyContent: "flex-end" }}>
              <button
                type="button"
                className={draftDirty ? "btn-primary btn-sm" : "btn-secondary btn-sm"}
                onClick={applyDraftNow}
              >
                {draftDirty ? "Aplicar Conexión" : "Conectado"}
              </button>
            </div>
          </section>
        )}

        <nav className="nav-tabs" role="tablist" aria-label="Navegación principal">
          <button
            type="button"
            role="tab"
            id="tab-cockpit"
            aria-selected={activeTab === "cockpit"}
            className={`nav-tab ${activeTab === "cockpit" ? "active" : ""}`}
            onClick={() => setActiveTab("cockpit")}
          >
            Cockpit Cognitivo
          </button>
          <button
            type="button"
            role="tab"
            id="tab-chat"
            aria-selected={activeTab === "chat"}
            className={`nav-tab ${activeTab === "chat" ? "active" : ""}`}
            onClick={() => setActiveTab("chat")}
          >
            Chat &amp; Misiones
          </button>
          <button
            type="button"
            role="tab"
            id="tab-hud"
            aria-selected={activeTab === "hud"}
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
            role="tab"
            id="tab-omnichannel"
            aria-selected={activeTab === "omnichannel"}
            className={`nav-tab ${activeTab === "omnichannel" ? "active" : ""}`}
            onClick={() => setActiveTab("omnichannel")}
          >
            Centro Omnicanal ({systemStatus?.omnichannel?.pending_count ?? 0})
          </button>
          <button
            type="button"
            role="tab"
            id="tab-explorer"
            aria-selected={activeTab === "explorer"}
            className={`nav-tab ${activeTab === "explorer" ? "active" : ""}`}
            onClick={() => setActiveTab("explorer")}
          >
            Memoria, Skills &amp; SRE
          </button>
          <button
            type="button"
            role="tab"
            id="tab-auth"
            aria-selected={activeTab === "auth"}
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

        {shouldMountVoice && (
          <div style={{ display: activeTab === "chat" || activeTab === "hud" ? "block" : "none" }}>
            <VoiceClapController
              key={voiceMountKey}
              latestAssistantText={latestAssistantOutput}
              latestResponseKey={latestResponseKey}
              onTranscript={handleVoiceTranscript}
              onDoubleClap={handleDoubleClap}
              onUrlModeDetected={handleUrlModeDetected}
              onVoiceStateChange={setVoiceState}
              onAudioLevel={setAudioLevel}
              onMicActiveChange={setMicActive}
              compact={activeTab === "chat"}
            />
          </div>
        )}

        {activeTab === "cockpit" && <CockpitWorkspaceView config={appliedConfig} />}

        {activeTab === "chat" && (
          <ChatThreadView
            workspaceId={appliedConfig.workspaceId}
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
                <h2>Núcleo Holográfico // {appliedConfig.workspaceId}</h2>
                <span className="pill ok">60 FPS TELEMETRY</span>
              </div>

              <StarkArcReactor state={reactorState} size="hero" audioLevel={audioLevel} />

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
            config={appliedConfig}
            onDispatchCapabilityMission={async (cap, promptText) => {
              setTargetCapability(cap);
              setActiveTab("chat");
              await dispatchMissionText(promptText, cap);
            }}
            onRefreshSystemStatus={refreshAll}
          />
        )}

        {activeTab === "explorer" && (
          <KnowledgeSreExplorer
            config={appliedConfig}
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
                <span className={isSessionActive ? "pill ok" : "pill warn"}>
                  {isSessionActive
                    ? `Sesión HttpOnly Activa (${authSession?.role || "OPERATOR"})`
                    : "Sin Sesión Activa"}
                </span>
                {adminNotice && <span className="mono">{adminNotice}</span>}
              </div>
            </div>

            <div className="config-bar">
              <form onSubmit={(e) => void handleLogin(e)} className="field">
                <label htmlFor="auth-username">Autenticación Operador (Cookie HttpOnly + CSRF)</label>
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
                  {isSessionActive && (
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
                    disabled={authBusy || !isSessionActive || !newWorkspaceId.trim()}
                  >
                    Registrar Workspace
                  </button>
                  <button
                    type="button"
                    className="btn-secondary"
                    disabled={authBusy || !isSessionActive}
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
                    className={ws === appliedConfig.workspaceId ? "btn-primary" : "btn-secondary"}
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
