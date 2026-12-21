"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { CockpitWorkspaceView } from "@/components/cockpit/CockpitWorkspaceView";
import { ConnectionsHubView } from "@/components/hub/ConnectionsHubView";
import { MemoryFilesView } from "@/components/hub/MemoryFilesView";
import { StartHubView } from "@/components/hub/StartHubView";
import { KnowledgeSreExplorer } from "@/components/KnowledgeSreExplorer";
import { ReactorState, StarkArcReactor } from "@/components/StarkArcReactor";
import {
  ackHubNotification,
  AuthSessionResponse,
  fetchAuthSession,
  fetchHubApprovals,
  fetchHubConnections,
  fetchHubNotifications,
  fetchReadiness,
  fetchSystemStatus,
  fetchWorkspaces,
  HubApprovalItem,
  HubConnectionsSnapshot,
  HubNotificationItem,
  HubUserPreferences,
  isAuthHttpError,
  JarvisConnectionConfig,
  loadActiveWorkspace,
  loadHubPreferences,
  loginWithCredentials,
  logoutSession,
  registerWorkspace,
  resolveDefaultApiUrl,
  resolveHubApproval,
  saveActiveWorkspace,
  saveHubPreferences,
  subscribeAuthError,
  SystemStatusResponse,
} from "@/lib/jarvisApi";

type HubTab = "inicio" | "conexiones" | "memoria" | "diagnostico";
type TechSubTab = "cockpit" | "sre";
type AuthStatus = "checking" | "authenticated" | "unauthenticated";

export default function JarvisStartHubPage() {
  const [prefs, setPrefs] = useState<HubUserPreferences>(() => loadHubPreferences());
  const [activeTab, setActiveTab] = useState<HubTab>("inicio");
  const [techSubTab, setTechSubTab] = useState<TechSubTab>("cockpit");

  const [config, setConfig] = useState<JarvisConnectionConfig>(() => ({
    apiUrl: resolveDefaultApiUrl(),
    workspaceId: "",
    bearerToken: "",
    userId: "",
  }));

  const [apiReachable, setApiReachable] = useState<boolean>(false);
  const [networkError, setNetworkError] = useState<string | null>(null);
  const [hubSyncError, setHubSyncError] = useState<string | null>(null);
  const [authStatus, setAuthStatus] = useState<AuthStatus>("checking");
  const [sessionInfo, setSessionInfo] = useState<AuthSessionResponse | null>(null);
  const [authError, setAuthError] = useState<string | null>(null);
  const [loginModalOpen, setLoginModalOpen] = useState<boolean>(false);
  const [loginUsername, setLoginUsername] = useState<string>("");
  const [loginPassword, setLoginPassword] = useState<string>("");
  const [loginBusy, setLoginBusy] = useState<boolean>(false);
  const [logoutBusy, setLogoutBusy] = useState<boolean>(false);

  const [workspaces, setWorkspaces] = useState<string[]>([]);
  const [canManageWorkspaces, setCanManageWorkspaces] = useState<boolean>(false);
  const [workspacePopoverOpen, setWorkspacePopoverOpen] = useState<boolean>(false);
  const [newWorkspaceId, setNewWorkspaceId] = useState<string>("");
  const [workspaceBusy, setWorkspaceBusy] = useState<boolean>(false);
  const [workspaceError, setWorkspaceError] = useState<string | null>(null);

  const [connSnapshot, setConnSnapshot] = useState<HubConnectionsSnapshot | null>(null);
  const [approvals, setApprovals] = useState<HubApprovalItem[]>([]);
  const [notifications, setNotifications] = useState<HubNotificationItem[]>([]);
  const [alertsOpen, setAlertsOpen] = useState<boolean>(false);
  const [settingsOpen, setSettingsOpen] = useState<boolean>(false);
  const [voiceBarOpen, setVoiceBarOpen] = useState<boolean>(false);
  const [alertBusyId, setAlertBusyId] = useState<string | null>(null);

  const [reactorState, setReactorState] = useState<ReactorState>("IDLE");
  const [audioLevel, setAudioLevel] = useState<number>(0);
  const [systemStatus, setSystemStatus] = useState<SystemStatusResponse | null>(null);

  const configRef = useRef<JarvisConnectionConfig>(config);
  useEffect(() => {
    configRef.current = config;
  }, [config]);

  useEffect(() => {
    const resolvedUrl = resolveDefaultApiUrl();
    const savedWorkspace = loadActiveWorkspace();
    const t = window.setTimeout(() => {
      setConfig((prev) => ({
        ...prev,
        apiUrl: resolvedUrl,
        workspaceId: prev.workspaceId || savedWorkspace,
      }));
    }, 0);
    return () => window.clearTimeout(t);
  }, []);

  useEffect(() => {
    if (typeof document !== "undefined") {
      document.documentElement.setAttribute("data-theme", prefs.theme);
    }
    saveHubPreferences(prefs);
  }, [prefs]);

  useEffect(() => {
    return subscribeAuthError(({ status, detail }) => {
      setAuthStatus("unauthenticated");
      setSessionInfo(null);
      setConnSnapshot(null);
      setApprovals([]);
      setNotifications([]);
      setSystemStatus(null);
      setHubSyncError(null);
      setConfig((prev) => (prev.bearerToken ? { ...prev, bearerToken: "" } : prev));
      setAuthError(
        status === 401
          ? `Sesión requerida o expirada (${detail}). Inicia sesión para continuar.`
          : `Acceso denegado (${detail}, HTTP 403). Inicia sesión con una cuenta autorizada.`
      );
      setLoginModalOpen(true);
    });
  }, []);

  const updatePrefs = useCallback((patch: Partial<HubUserPreferences>) => {
    setPrefs((prev) => ({ ...prev, ...patch }));
  }, []);

  const refreshHubState = useCallback(
    async (signal?: AbortSignal, overrideConfig?: JarvisConnectionConfig) => {
      const currentCfg = overrideConfig ?? configRef.current;

      // 1. Verificar conectividad real del Gateway (/readyz)
      try {
        const ready = await fetchReadiness(currentCfg.apiUrl, signal);
        if (signal?.aborted) return;
        const ok = ready.status === "ready" || ready.status === "ok";
        setApiReachable(ok);
        setNetworkError(ok ? null : `Gateway no disponible (${ready.status || "degraded"})`);
        if (!ok) {
          setConnSnapshot(null);
          return;
        }
      } catch (err) {
        if (signal?.aborted || (err as Error).name === "AbortError") return;
        setApiReachable(false);
        setConnSnapshot(null);
        setNetworkError(err instanceof Error ? err.message : "No se pudo conectar con la API");
        return;
      }

      // 2. Verificar sesión autenticada (/api/v1/auth/session)
      let session: AuthSessionResponse;
      try {
        session = await fetchAuthSession(currentCfg.apiUrl, currentCfg.bearerToken, signal);
        if (signal?.aborted) return;
      } catch (err) {
        if (signal?.aborted || (err as Error).name === "AbortError") return;
        setAuthStatus("unauthenticated");
        setSessionInfo(null);
        setConnSnapshot(null);
        setApprovals([]);
        setNotifications([]);
        setSystemStatus(null);
        setAuthError(err instanceof Error ? err.message : "No se pudo validar la sesión");
        setLoginModalOpen(true);
        return;
      }

      setSessionInfo(session);

      if (!session.authenticated) {
        setAuthStatus("unauthenticated");
        setConnSnapshot(null);
        setApprovals([]);
        setNotifications([]);
        setSystemStatus(null);
        setHubSyncError(null);
        setLoginModalOpen(true);
        return;
      }

      setAuthStatus("authenticated");
      setAuthError(null);
      setLoginModalOpen(false);

      const resolvedUserId =
        session.user_id?.trim() || session.username?.trim() || currentCfg.userId?.trim() || "";

      // 3. Cargar workspaces autorizados desde el backend
      let resolvedWorkspace = currentCfg.workspaceId.trim() || loadActiveWorkspace();
      let loadedWorkspaces: string[] = [];
      const isAdminSession =
        !session.auth_enabled ||
        session.role === "ADMIN" ||
        Boolean(session.permissions?.includes("admin") || session.permissions?.includes("*"));

      try {
        loadedWorkspaces = await fetchWorkspaces(
          { ...currentCfg, workspaceId: resolvedWorkspace || "default_workspace", userId: resolvedUserId },
          signal
        );
        if (signal?.aborted) return;
        setCanManageWorkspaces(true);
        if (loadedWorkspaces.length > 0) {
          if (!resolvedWorkspace || !loadedWorkspaces.includes(resolvedWorkspace)) {
            resolvedWorkspace = loadedWorkspaces.includes("default_workspace")
              ? "default_workspace"
              : loadedWorkspaces[0];
          }
          setWorkspaces(loadedWorkspaces);
        } else {
          if (!resolvedWorkspace) resolvedWorkspace = "default_workspace";
          setWorkspaces([resolvedWorkspace]);
        }
      } catch (err) {
        if (signal?.aborted || (err as Error).name === "AbortError") return;
        if (isAuthHttpError(err) && err.status === 401) {
          setAuthStatus("unauthenticated");
          setConnSnapshot(null);
          setApprovals([]);
          setNotifications([]);
          setAuthError(`Sesión expirada (${err.message}).`);
          setLoginModalOpen(true);
          return;
        }
        // Si es 403 en /api/v1/workspaces (usuario autenticado sin rol ADMIN), continuar con workspace activo
        setCanManageWorkspaces(isAdminSession);
        if (!resolvedWorkspace) resolvedWorkspace = "default_workspace";
        setWorkspaces((prev) => (prev.includes(resolvedWorkspace) ? prev : [resolvedWorkspace, ...prev]));
      }

      saveActiveWorkspace(resolvedWorkspace);

      const activeCfg: JarvisConnectionConfig = {
        ...currentCfg,
        workspaceId: resolvedWorkspace,
        userId: resolvedUserId,
      };
      configRef.current = activeCfg;

      setConfig((prev) => {
        if (prev.workspaceId === activeCfg.workspaceId && prev.userId === activeCfg.userId) {
          return prev;
        }
        return {
          ...prev,
          workspaceId: activeCfg.workspaceId,
          userId: activeCfg.userId,
        };
      });

      // 4. Cargar estado autenticado del Hub sin silenciar errores HTTP/Auth
      try {
        const [snap, pendingAprs, notifs] = await Promise.all([
          fetchHubConnections(activeCfg, signal),
          fetchHubApprovals(activeCfg, "PENDING", signal),
          fetchHubNotifications(activeCfg, false, signal),
        ]);
        if (signal?.aborted) return;
        setConnSnapshot(snap);
        setApprovals(pendingAprs);
        setNotifications(notifs);
        setHubSyncError(null);
      } catch (err) {
        if (signal?.aborted || (err as Error).name === "AbortError") return;
        if (isAuthHttpError(err)) {
          setAuthStatus("unauthenticated");
          setConnSnapshot(null);
          setApprovals([]);
          setNotifications([]);
          setSystemStatus(null);
          setAuthError(`Autenticación requerida (${err.message}, HTTP ${err.status}).`);
          setLoginModalOpen(true);
          return;
        }
        setConnSnapshot(null);
        setHubSyncError(err instanceof Error ? err.message : "Error cargando datos del Hub");
      }

      if (prefs.modoTecnico) {
        try {
          const st = await fetchSystemStatus(activeCfg, signal);
          if (!signal?.aborted) setSystemStatus(st);
        } catch (err) {
          if (signal?.aborted || (err as Error).name === "AbortError") return;
          if (!isAuthHttpError(err)) {
            setSystemStatus(null);
          }
        }
      }
    },
    [prefs.modoTecnico]
  );

  useEffect(() => {
    const ctrl = new AbortController();
    const t = window.setTimeout(() => {
      void refreshHubState(ctrl.signal);
    }, 0);
    const timer = window.setInterval(() => {
      if (typeof document !== "undefined" && document.hidden) return;
      void refreshHubState();
    }, 15000);
    return () => {
      window.clearTimeout(t);
      window.clearInterval(timer);
      ctrl.abort();
    };
  }, [config.apiUrl, config.workspaceId, config.bearerToken, refreshHubState]);

  const handleLoginSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const user = loginUsername.trim();
    if (!user || !loginPassword) {
      setAuthError("Ingresa usuario y contraseña.");
      return;
    }
    setLoginBusy(true);
    setAuthError(null);
    try {
      const res = await loginWithCredentials(configRef.current.apiUrl, user, loginPassword);
      const nextCfg: JarvisConnectionConfig = {
        ...configRef.current,
        bearerToken: res.access_token || "",
        userId: res.user_id?.trim() || res.username?.trim() || user,
      };
      configRef.current = nextCfg;
      setConfig(nextCfg);
      setLoginPassword("");
      setLoginModalOpen(false);
      setAuthStatus("checking");
      await refreshHubState(undefined, nextCfg);
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : "Credenciales inválidas");
    } finally {
      setLoginBusy(false);
    }
  };

  const handleLogout = async () => {
    setLogoutBusy(true);
    setAlertsOpen(false);
    setSettingsOpen(false);
    setWorkspacePopoverOpen(false);
    try {
      await logoutSession(configRef.current);
    } catch {
      // Limpiar siempre estado local aunque la sesión ya haya expirado en servidor
    } finally {
      const clearedCfg: JarvisConnectionConfig = {
        ...configRef.current,
        bearerToken: "",
        userId: "",
      };
      configRef.current = clearedCfg;
      setConfig(clearedCfg);
      setSessionInfo(null);
      setConnSnapshot(null);
      setApprovals([]);
      setNotifications([]);
      setSystemStatus(null);
      setHubSyncError(null);
      setAuthStatus("unauthenticated");
      setAuthError("Sesión cerrada. Inicia sesión para continuar.");
      setLoginModalOpen(true);
      setLogoutBusy(false);
    }
  };

  const handleWorkspaceChange = (nextWorkspaceId: string) => {
    const clean = nextWorkspaceId.trim();
    if (!clean || clean === configRef.current.workspaceId) return;
    saveActiveWorkspace(clean);
    setConnSnapshot(null);
    setApprovals([]);
    setNotifications([]);
    setSystemStatus(null);
    setHubSyncError(null);
    const nextCfg: JarvisConnectionConfig = {
      ...configRef.current,
      workspaceId: clean,
    };
    configRef.current = nextCfg;
    setConfig(nextCfg);
  };

  const handleRegisterWorkspace = async (e: React.FormEvent) => {
    e.preventDefault();
    const clean = newWorkspaceId.trim();
    if (!clean) {
      setWorkspaceError("Indica un identificador de workspace.");
      return;
    }
    setWorkspaceBusy(true);
    setWorkspaceError(null);
    try {
      const res = await registerWorkspace(configRef.current, clean);
      const createdId = res.workspace_id || clean;
      setWorkspaces((prev) => (prev.includes(createdId) ? prev : [...prev, createdId]));
      setNewWorkspaceId("");
      setWorkspacePopoverOpen(false);
      handleWorkspaceChange(createdId);
    } catch (err) {
      setWorkspaceError(err instanceof Error ? err.message : "No se pudo registrar el workspace");
    } finally {
      setWorkspaceBusy(false);
    }
  };

  const handleResolveAlertApproval = async (approvalId: string, decision: "approve" | "reject") => {
    setAlertBusyId(approvalId);
    try {
      await resolveHubApproval(config, approvalId, decision);
      setApprovals((prev) => prev.filter((a) => a.id !== approvalId));
    } catch (err) {
      if (!isAuthHttpError(err)) {
        setHubSyncError(err instanceof Error ? err.message : "Error resolviendo aprobación");
      }
    } finally {
      setAlertBusyId(null);
    }
  };

  const handleAckNotification = async (notificationId: string) => {
    setAlertBusyId(notificationId);
    try {
      await ackHubNotification(config, notificationId);
      setNotifications((prev) => prev.filter((n) => n.id !== notificationId));
    } catch (err) {
      if (!isAuthHttpError(err)) {
        setHubSyncError(err instanceof Error ? err.message : "Error marcando notificación");
      }
    } finally {
      setAlertBusyId(null);
    }
  };

  const statusIndicator = useMemo<{ dotClass: "ok" | "warn" | "err"; label: string }>(() => {
    if (!apiReachable) {
      return {
        dotClass: "err",
        label: networkError ? `Sin conexión — ${networkError}` : "Sin conexión con Gateway",
      };
    }
    if (authStatus === "checking") {
      return { dotClass: "warn", label: "Verificando sesión..." };
    }
    if (authStatus === "unauthenticated") {
      return { dotClass: "warn", label: "Sesión requerida" };
    }
    if (hubSyncError) {
      return { dotClass: "warn", label: `Error de API — ${hubSyncError}` };
    }
    if (!connSnapshot) {
      return { dotClass: "warn", label: "Sincronizando estado..." };
    }
    if (connSnapshot.brain.mode === "ollama") {
      return { dotClass: "ok", label: `En línea — Ollama (${connSnapshot.brain.ollama_model})` };
    }
    return {
      dotClass: "ok",
      label: connSnapshot.brain.gemini_configured
        ? "En línea — Gemini / Ollama"
        : "En línea — Ollama Local",
    };
  }, [apiReachable, networkError, authStatus, hubSyncError, connSnapshot]);

  const workspaceOptions = useMemo(() => {
    const list = [...workspaces];
    if (config.workspaceId && !list.includes(config.workspaceId)) {
      list.unshift(config.workspaceId);
    }
    return list;
  }, [workspaces, config.workspaceId]);

  const alertCount = approvals.length + notifications.length;
  const activeUserLabel = sessionInfo?.username || config.userId || "usuario";
  const isAuthenticated = authStatus === "authenticated" && Boolean(config.workspaceId);

  return (
    <main className="shell" data-theme={prefs.theme}>
      <div className="shell-inner">
        <header className="topbar">
          <div className="brand">
            <StarkArcReactor
              state={reactorState}
              size="compact"
              audioLevel={audioLevel}
              onClick={() => updatePrefs({ theme: prefs.theme === "hud" ? "mission" : "hud" })}
            />
            <div className="brand-titles">
              <h1>JARVIS</h1>
              <span className="row" style={{ gap: "0.45rem" }}>
                <span className={`hub-dot ${statusIndicator.dotClass}`} />
                {statusIndicator.label}
              </span>
            </div>
          </div>

          <nav className="nav-tabs" role="tablist" aria-label="Vistas de JARVIS">
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "inicio"}
              className={`nav-tab ${activeTab === "inicio" ? "active" : ""}`}
              onClick={() => setActiveTab("inicio")}
              disabled={!isAuthenticated}
            >
              Inicio
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "conexiones"}
              className={`nav-tab ${activeTab === "conexiones" ? "active" : ""}`}
              onClick={() => setActiveTab("conexiones")}
              disabled={!isAuthenticated}
            >
              Conexiones
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "memoria"}
              className={`nav-tab ${activeTab === "memoria" ? "active" : ""}`}
              onClick={() => setActiveTab("memoria")}
              disabled={!isAuthenticated}
            >
              Memoria &amp; Archivos
            </button>
            {prefs.modoTecnico && (
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === "diagnostico"}
                className={`nav-tab ${activeTab === "diagnostico" ? "active" : ""}`}
                onClick={() => setActiveTab("diagnostico")}
                disabled={!isAuthenticated}
              >
                Diagnóstico
              </button>
            )}
          </nav>

          <div className="row hub-topbar-actions">
            {isAuthenticated && (
              <div className="hub-popover-anchor hub-workspace-control">
                <select
                  id="hub-workspace-select"
                  className="hub-workspace-select"
                  aria-label="Workspace activo"
                  value={config.workspaceId}
                  onChange={(e) => handleWorkspaceChange(e.target.value)}
                >
                  {workspaceOptions.map((ws) => (
                    <option key={ws} value={ws}>
                      WS: {ws}
                    </option>
                  ))}
                </select>
                {canManageWorkspaces && (
                  <button
                    type="button"
                    className="btn-secondary btn-sm"
                    aria-label="Registrar nuevo workspace"
                    aria-expanded={workspacePopoverOpen}
                    title="Registrar nuevo workspace"
                    onClick={() => {
                      setWorkspacePopoverOpen((v) => !v);
                      setAlertsOpen(false);
                      setSettingsOpen(false);
                      setWorkspaceError(null);
                    }}
                  >
                    + WS
                  </button>
                )}

                {workspacePopoverOpen && canManageWorkspaces && (
                  <div className="card hub-popover" role="dialog" aria-label="Registrar workspace">
                    <div className="mission-meta">
                      <strong>Registrar Workspace</strong>
                      <button
                        type="button"
                        className="btn-ghost-sm"
                        onClick={() => setWorkspacePopoverOpen(false)}
                      >
                        Cerrar
                      </button>
                    </div>
                    <form className="hub-auth-form" onSubmit={(e) => void handleRegisterWorkspace(e)}>
                      <div className="field">
                        <label htmlFor="hub-new-workspace-input">ID del nuevo workspace</label>
                        <input
                          id="hub-new-workspace-input"
                          type="text"
                          placeholder="ej. equipo_ops"
                          value={newWorkspaceId}
                          onChange={(e) => setNewWorkspaceId(e.target.value)}
                          disabled={workspaceBusy}
                        />
                      </div>
                      {workspaceError && <div className="hub-auth-error">{workspaceError}</div>}
                      <button type="submit" className="btn-primary btn-sm" disabled={workspaceBusy}>
                        {workspaceBusy ? "Registrando..." : "Crear y seleccionar"}
                      </button>
                    </form>
                  </div>
                )}
              </div>
            )}

            {isAuthenticated && (
              <div className="hub-popover-anchor">
                <button
                  type="button"
                  className={alertCount > 0 ? "btn-primary btn-sm" : "btn-secondary btn-sm"}
                  aria-expanded={alertsOpen}
                  onClick={() => {
                    setAlertsOpen((v) => !v);
                    setSettingsOpen(false);
                    setWorkspacePopoverOpen(false);
                  }}
                >
                  🔔 Alertas{alertCount > 0 ? ` (${alertCount})` : ""}
                </button>

                {alertsOpen && (
                  <div className="card hub-popover" role="dialog" aria-label="Alertas y Aprobaciones">
                    <div className="mission-meta">
                      <strong>Alertas y Aprobaciones</strong>
                      <button type="button" className="btn-ghost-sm" onClick={() => setAlertsOpen(false)}>
                        Cerrar
                      </button>
                    </div>
                    {alertCount === 0 ? (
                      <p className="hub-muted-note">No tienes aprobaciones ni alertas pendientes.</p>
                    ) : (
                      <div className="hub-alerts-list">
                        {approvals.map((apr) => (
                          <div key={apr.id} className="adr002-banner">
                            <strong>Confirmación pendiente</strong>
                            <span>{apr.summary_es}</span>
                            <div className="row">
                              <button
                                type="button"
                                className="btn-approve btn-sm"
                                disabled={alertBusyId === apr.id}
                                onClick={() => void handleResolveAlertApproval(apr.id, "approve")}
                              >
                                Aprobar
                              </button>
                              <button
                                type="button"
                                className="btn-reject btn-sm"
                                disabled={alertBusyId === apr.id}
                                onClick={() => void handleResolveAlertApproval(apr.id, "reject")}
                              >
                                Rechazar
                              </button>
                            </div>
                          </div>
                        ))}
                        {notifications.map((ntf) => (
                          <div key={ntf.id} className="event-card">
                            <div className="mission-meta">
                              <strong>{ntf.title}</strong>
                              <button
                                type="button"
                                className="btn-ghost-sm"
                                disabled={alertBusyId === ntf.id}
                                onClick={() => void handleAckNotification(ntf.id)}
                              >
                                Marcar leída
                              </button>
                            </div>
                            <p className="hub-muted-note" style={{ marginTop: "4px" }}>
                              {ntf.message}
                            </p>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}

            {isAuthenticated && (
              <button
                type="button"
                className={voiceBarOpen ? "btn-primary btn-sm" : "btn-secondary btn-sm"}
                onClick={() => {
                  setActiveTab("inicio");
                  setVoiceBarOpen((v) => !v);
                }}
              >
                🎙️ Voz
              </button>
            )}

            <div className="hub-popover-anchor">
              <button
                type="button"
                className="btn-secondary btn-sm"
                aria-expanded={settingsOpen}
                onClick={() => {
                  setSettingsOpen((v) => !v);
                  setAlertsOpen(false);
                  setWorkspacePopoverOpen(false);
                }}
              >
                ⚙️ Ajustes
              </button>

              {settingsOpen && (
                <div className="card hub-popover" role="dialog" aria-label="Ajustes de interfaz">
                  <div className="mission-meta">
                    <strong>Ajustes rápidos</strong>
                    <button type="button" className="btn-ghost-sm" onClick={() => setSettingsOpen(false)}>
                      Cerrar
                    </button>
                  </div>

                  <div className="field">
                    <label htmlFor="hub-theme-select">Estilo visual</label>
                    <select
                      id="hub-theme-select"
                      value={prefs.theme}
                      onChange={(e) =>
                        updatePrefs({ theme: e.target.value === "hud" ? "hud" : "mission" })
                      }
                    >
                      <option value="mission">Limpio (Estándar)</option>
                      <option value="hud">Stark HUD</option>
                    </select>
                  </div>

                  <div className="field">
                    <label htmlFor="hub-voice-mode-select">Modo de voz por defecto</label>
                    <select
                      id="hub-voice-mode-select"
                      value={prefs.voiceMode}
                      onChange={(e) =>
                        updatePrefs({
                          voiceMode: e.target.value === "offline_pc" ? "offline_pc" : "browser",
                        })
                      }
                    >
                      <option value="browser">Voz Rápida (Navegador)</option>
                      <option value="offline_pc">Voz Offline PC (Privada)</option>
                    </select>
                  </div>

                  <label className="row" style={{ gap: "0.5rem" }}>
                    <input
                      type="checkbox"
                      checked={prefs.modoTecnico}
                      onChange={(e) => {
                        const enabled = e.target.checked;
                        updatePrefs({ modoTecnico: enabled });
                        if (!enabled && activeTab === "diagnostico") {
                          setActiveTab("inicio");
                        }
                      }}
                    />
                    <span>Modo Técnico / Diagnóstico</span>
                  </label>
                </div>
              )}
            </div>

            {isAuthenticated ? (
              <button
                type="button"
                className="btn-secondary btn-sm"
                disabled={logoutBusy}
                title={`Cerrar sesión de ${activeUserLabel}`}
                onClick={() => void handleLogout()}
              >
                {logoutBusy ? "Saliendo..." : `Salir (${activeUserLabel})`}
              </button>
            ) : (
              <button
                type="button"
                className="btn-primary btn-sm"
                onClick={() => setLoginModalOpen(true)}
              >
                Iniciar sesión
              </button>
            )}
          </div>
        </header>

        {isAuthenticated && hubSyncError && (
          <div className="hub-status-banner" role="alert">
            <span>Error sincronizando con el Gateway: {hubSyncError}</span>
            <button type="button" className="btn-secondary btn-sm" onClick={() => void refreshHubState()}>
              Reintentar
            </button>
          </div>
        )}

        {!apiReachable && networkError && (
          <section className="card hub-gate-card" role="alert">
            <h2>No se puede conectar con JARVIS Gateway</h2>
            <p className="hub-muted-note">
              Endpoint: <code>{config.apiUrl}</code> — {networkError}
            </p>
            <button type="button" className="btn-primary btn-sm" onClick={() => void refreshHubState()}>
              Reintentar conexión
            </button>
          </section>
        )}

        {apiReachable && authStatus === "checking" && (
          <section className="card hub-gate-card">
            <h2>Verificando sesión...</h2>
            <p className="hub-muted-note">Consultando estado de autenticación en el Gateway.</p>
          </section>
        )}

        {apiReachable && authStatus === "unauthenticated" && !loginModalOpen && (
          <section className="card hub-gate-card">
            <h2>Sesión requerida</h2>
            <p className="hub-muted-note">
              {authError || "Inicia sesión para acceder a conversaciones, conexiones y memoria de JARVIS."}
            </p>
            <button type="button" className="btn-primary btn-sm" onClick={() => setLoginModalOpen(true)}>
              Abrir inicio de sesión
            </button>
          </section>
        )}

        {isAuthenticated && activeTab === "inicio" && (
          <StartHubView
            key={`inicio-${config.workspaceId}`}
            config={config}
            voiceMode={prefs.voiceMode}
            voiceBarOpen={voiceBarOpen}
            onVoiceModeChange={(voiceMode) => updatePrefs({ voiceMode })}
            onReactorStateChange={setReactorState}
            onAudioLevelChange={setAudioLevel}
            onDoubleClap={() => {
              updatePrefs({ theme: "hud" });
              setVoiceBarOpen(true);
            }}
            onApprovalsChanged={() => void refreshHubState()}
          />
        )}

        {isAuthenticated && activeTab === "conexiones" && (
          <ConnectionsHubView
            key={`conexiones-${config.workspaceId}`}
            config={config}
            onRefreshGlobalStatus={() => void refreshHubState()}
          />
        )}

        {isAuthenticated && activeTab === "memoria" && (
          <MemoryFilesView key={`memoria-${config.workspaceId}`} config={config} />
        )}

        {isAuthenticated && activeTab === "diagnostico" && prefs.modoTecnico && (
          <div className="explorer-stack" key={`diagnostico-${config.workspaceId}`}>
            <div className="subtab-strip">
              <button
                type="button"
                className={`subtab-btn ${techSubTab === "cockpit" ? "active" : ""}`}
                onClick={() => setTechSubTab("cockpit")}
              >
                Cockpit Cognitivo
              </button>
              <button
                type="button"
                className={`subtab-btn ${techSubTab === "sre" ? "active" : ""}`}
                onClick={() => setTechSubTab("sre")}
              >
                Conocimiento &amp; SRE
              </button>
            </div>
            {techSubTab === "cockpit" ? (
              <CockpitWorkspaceView config={config} />
            ) : (
              <KnowledgeSreExplorer
                config={config}
                systemStatus={systemStatus}
                onUseCapabilityInChat={() => setActiveTab("inicio")}
              />
            )}
          </div>
        )}
      </div>

      {authStatus === "unauthenticated" && loginModalOpen && (
        <div className="hub-auth-backdrop" role="dialog" aria-modal="true" aria-label="Iniciar sesión en JARVIS">
          <div className="card hub-auth-modal">
            <div className="hub-auth-header">
              <StarkArcReactor state="IDLE" size="compact" audioLevel={0} />
              <div>
                <h2>Iniciar sesión en JARVIS</h2>
                <p className="hub-muted-note">
                  Gateway: <code>{config.apiUrl}</code>
                </p>
              </div>
            </div>

            {authError && (
              <div className="hub-auth-error" role="alert">
                {authError}
              </div>
            )}

            <form className="hub-auth-form" onSubmit={(e) => void handleLoginSubmit(e)}>
              <div className="field">
                <label htmlFor="jarvis-login-username">Usuario</label>
                <input
                  id="jarvis-login-username"
                  type="text"
                  autoComplete="username"
                  required
                  value={loginUsername}
                  onChange={(e) => setLoginUsername(e.target.value)}
                  disabled={loginBusy}
                  placeholder="admin"
                />
              </div>

              <div className="field">
                <label htmlFor="jarvis-login-password">Contraseña</label>
                <input
                  id="jarvis-login-password"
                  type="password"
                  autoComplete="current-password"
                  required
                  value={loginPassword}
                  onChange={(e) => setLoginPassword(e.target.value)}
                  disabled={loginBusy}
                  placeholder="••••••••••••"
                />
              </div>

              <div className="row" style={{ justifyContent: "space-between", gap: "8px" }}>
                <button
                  type="button"
                  className="btn-ghost-sm"
                  onClick={() => void refreshHubState()}
                  disabled={loginBusy}
                >
                  Reintentar sesión
                </button>
                <button type="submit" className="btn-primary" disabled={loginBusy}>
                  {loginBusy ? "Autenticando..." : "Iniciar sesión"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </main>
  );
}
