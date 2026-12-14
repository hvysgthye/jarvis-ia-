"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  controlProactiveMonitor,
  controlWhatsAppBridge,
  decideWhatsAppPending,
  disconnectGoogleOAuth,
  DriveFileItem,
  fetchDriveFiles,
  fetchGmailMessages,
  fetchGoogleStatus,
  fetchWhatsAppStatus,
  getUrlOriginSafe,
  GmailMessageItem,
  GoogleStatusResponse,
  isSafeHttpUrl,
  JarvisConnectionConfig,
  OmnichannelCheckResponse,
  runOmnichannelCheck,
  saveGoogleOAuthConfig,
  startGoogleOAuth,
  updateWhatsAppPolicy,
  WhatsAppStatusResponse,
} from "@/lib/jarvisApi";

interface OmnichannelCenterProps {
  config: JarvisConnectionConfig;
  onDispatchCapabilityMission: (capability: string, intent: string) => Promise<void>;
  onRefreshSystemStatus: () => Promise<void>;
}

function authSourceLabel(source?: string): { text: string; pillClass: string } {
  switch (source) {
    case "cli":
      return { text: "CLI Antigravity", pillClass: "pill ok" };
    case "oauth_vault":
      return { text: "Bóveda OAuth2", pillClass: "pill ok" };
    case "env":
      return { text: "Variables .env", pillClass: "pill ok" };
    default:
      return { text: "Sin configurar", pillClass: "pill warn" };
  }
}

export function OmnichannelCenter({
  config,
  onDispatchCapabilityMission,
  onRefreshSystemStatus,
}: OmnichannelCenterProps) {
  // Card A: WhatsApp
  const [waStatus, setWaStatus] = useState<WhatsAppStatusResponse | null>(null);
  const [waOwnerInput, setWaOwnerInput] = useState<string>("");
  const [waWhitelistInput, setWaWhitelistInput] = useState<string>("");
  const [waCopilotDefault, setWaCopilotDefault] = useState<boolean>(true);
  const [waBusy, setWaBusy] = useState<boolean>(false);
  const [waNotice, setWaNotice] = useState<string | null>(null);

  // Card B: Google OAuth2 & Monitor
  const [googleStatus, setGoogleStatus] = useState<GoogleStatusResponse | null>(null);
  const [clientIdInput, setClientIdInput] = useState<string>("");
  const [clientSecretInput, setClientSecretInput] = useState<string>("");
  const [driveFolderMonitorInput, setDriveFolderMonitorInput] = useState<string>("");
  const [monitorResult, setMonitorResult] = useState<OmnichannelCheckResponse | null>(null);
  const [monitorRunning, setMonitorRunning] = useState<boolean>(false);
  const [monitorInterval, setMonitorInterval] = useState<number | null>(null);
  const [googleBusy, setGoogleBusy] = useState<boolean>(false);
  const [googleNotice, setGoogleNotice] = useState<string | null>(null);

  // Card C: Gmail & Drive Inbox
  const [inboxTab, setInboxTab] = useState<"gmail" | "gdrive">("gmail");
  const [gmailQuery, setGmailQuery] = useState<string>("is:unread");
  const [gmailMessages, setGmailMessages] = useState<GmailMessageItem[]>([]);
  const [expandedMailId, setExpandedMailId] = useState<string | null>(null);
  const [driveQuery, setDriveQuery] = useState<string>("");
  const [driveFolderId, setDriveFolderId] = useState<string>("");
  const [driveFiles, setDriveFiles] = useState<DriveFileItem[]>([]);
  const [inboxBusy, setInboxBusy] = useState<boolean>(false);
  const [inboxNotice, setInboxNotice] = useState<string | null>(null);

  const loadWhatsApp = useCallback(
    async (probeBridge = true, syncInputs = false) => {
      try {
        const status = await fetchWhatsAppStatus(config, probeBridge);
        setWaStatus(status);
        const pm = status.proactive_monitor;
        setMonitorRunning(Boolean(pm?.running));
        if (typeof pm?.interval_seconds === "number") {
          setMonitorInterval(pm.interval_seconds);
        }
        if (syncInputs) {
          setWaOwnerInput(status.policy.owner_phone || "");
          setWaWhitelistInput((status.policy.whitelist_phones || []).join(", "));
          setWaCopilotDefault(Boolean(status.policy.copilot_default));
        }
      } catch (err) {
        setWaNotice(err instanceof Error ? err.message : "Error cargando estado de WhatsApp");
      }
    },
    [config]
  );

  const loadGoogleStatus = useCallback(async () => {
    try {
      const status = await fetchGoogleStatus(config);
      setGoogleStatus(status);
    } catch (err) {
      setGoogleNotice(err instanceof Error ? err.message : "Error consultando estado Google OAuth2/CLI");
    }
  }, [config]);

  useEffect(() => {
    const t = window.setTimeout(() => {
      void loadWhatsApp(true, true);
      void loadGoogleStatus();
    }, 0);
    return () => window.clearTimeout(t);
  }, [loadWhatsApp, loadGoogleStatus]);

  // Auto-poll WhatsApp bridge every 5s while disconnected / awaiting QR scan (paused when tab is hidden)
  const waConnected = Boolean(waStatus?.bridge_health?.connected);
  useEffect(() => {
    if (waConnected) return;
    const timer = window.setInterval(() => {
      if (typeof document !== "undefined" && document.hidden) return;
      void loadWhatsApp(true, false);
    }, 5000);
    return () => window.clearInterval(timer);
  }, [waConnected, loadWhatsApp]);

  // Listen for OAuth popup completion postMessage (strict evt.origin validation)
  useEffect(() => {
    const allowedOrigins = new Set<string>();
    const apiOrigin = getUrlOriginSafe(config.apiUrl);
    if (apiOrigin) allowedOrigins.add(apiOrigin);
    if (typeof window !== "undefined" && window.location?.origin) {
      allowedOrigins.add(window.location.origin);
    }

    const onMessage = (evt: MessageEvent) => {
      if (!evt.origin || !allowedOrigins.has(evt.origin)) {
        return;
      }
      if (evt.data && typeof evt.data === "object" && (evt.data as { type?: string }).type === "JARVIS_GOOGLE_OAUTH_OK") {
        setGoogleNotice("Google OAuth2 conectado y guardado en bóveda cifrada.");
        void loadGoogleStatus();
        void onRefreshSystemStatus();
      }
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [config.apiUrl, loadGoogleStatus, onRefreshSystemStatus]);

  async function handleSavePolicy(e: React.FormEvent) {
    e.preventDefault();
    setWaBusy(true);
    setWaNotice(null);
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
      setWaNotice("Política WhatsApp actualizada.");
      await onRefreshSystemStatus();
    } catch (err) {
      setWaNotice(err instanceof Error ? err.message : "Error guardando política WhatsApp");
    } finally {
      setWaBusy(false);
    }
  }

  async function handleBridgeControl(action: "reconnect" | "logout") {
    setWaBusy(true);
    setWaNotice(null);
    try {
      await controlWhatsAppBridge(config, action);
      setWaNotice(
        action === "reconnect"
          ? "Reconexión del puente WhatsApp solicitada."
          : "Sesión WhatsApp cerrada; generando nuevo QR..."
      );
      await loadWhatsApp(true, false);
    } catch (err) {
      setWaNotice(err instanceof Error ? err.message : `Error en ${action} puente WA`);
    } finally {
      setWaBusy(false);
    }
  }

  async function handleDecidePending(itemId: string, approved: boolean) {
    setWaBusy(true);
    setWaNotice(null);
    try {
      const res = await decideWhatsAppPending(
        config,
        itemId,
        approved,
        approved ? "Aprobado desde Centro Omnicanal" : "Rechazado desde Centro Omnicanal",
        true
      );
      setWaStatus((prev) =>
        prev ? { ...prev, pending: res.pending, pending_count: res.pending.length } : prev
      );
      setWaNotice(approved ? `Ticket ${itemId} aprobado y enviado.` : `Ticket ${itemId} rechazado.`);
      await onRefreshSystemStatus();
    } catch (err) {
      setWaNotice(err instanceof Error ? err.message : "Error procesando borrador Copiloto");
    } finally {
      setWaBusy(false);
    }
  }

  async function handleSaveGoogleConfig(e: React.FormEvent) {
    e.preventDefault();
    if (!clientIdInput.trim() || !clientSecretInput.trim()) return;
    setGoogleBusy(true);
    setGoogleNotice(null);
    try {
      await saveGoogleOAuthConfig(config, clientIdInput, clientSecretInput);
      setClientSecretInput("");
      setGoogleNotice("Credenciales OAuth2 guardadas en bóveda Fernet.");
      await loadGoogleStatus();
    } catch (err) {
      setGoogleNotice(err instanceof Error ? err.message : "Error guardando credenciales OAuth2");
    } finally {
      setGoogleBusy(false);
    }
  }

  async function handleStartGoogleOAuth() {
    setGoogleBusy(true);
    setGoogleNotice(null);
    try {
      const res = await startGoogleOAuth(config);
      if (!isSafeHttpUrl(res.authorization_url)) {
        throw new Error("URL de autorización OAuth2 inválida (solo http/https).");
      }
      const popup = window.open(
        res.authorization_url,
        "jarvis_google_oauth",
        "width=540,height=680,menubar=no,toolbar=no,status=no"
      );
      if (!popup) {
        setGoogleNotice("El navegador bloqueó el popup. Autoriza popups para completar OAuth2.");
      } else {
        setGoogleNotice("Completa el consentimiento de Google en la ventana emergente...");
      }
    } catch (err) {
      setGoogleNotice(err instanceof Error ? err.message : "No se pudo iniciar flujo OAuth2");
    } finally {
      setGoogleBusy(false);
    }
  }

  async function handleDisconnectGoogle() {
    setGoogleBusy(true);
    setGoogleNotice(null);
    try {
      await disconnectGoogleOAuth(config);
      setGoogleNotice("Sesión OAuth2 de Google desconectada.");
      await loadGoogleStatus();
    } catch (err) {
      setGoogleNotice(err instanceof Error ? err.message : "Error desconectando Google OAuth2");
    } finally {
      setGoogleBusy(false);
    }
  }

  async function handleRunMonitor() {
    setGoogleBusy(true);
    setGoogleNotice(null);
    try {
      const result = await runOmnichannelCheck(config, {
        drive_folder_id: driveFolderMonitorInput.trim() || undefined,
        gmail_query: "is:unread",
        notify_owner: true,
        max_emails: 10,
      });
      setMonitorResult(result);
      setGoogleNotice(
        `Monitor ejecutado: ${result.unread_emails_count} correos, ${result.drive_chunks_synced} chunks Drive.`
      );
      await loadWhatsApp(false, false);
    } catch (err) {
      setGoogleNotice(err instanceof Error ? err.message : "Error ejecutando monitor proactivo");
    } finally {
      setGoogleBusy(false);
    }
  }

  async function handleToggleProactiveMonitor() {
    setGoogleBusy(true);
    setGoogleNotice(null);
    const nextAction = monitorRunning ? "stop" : "start";
    try {
      const res = await controlProactiveMonitor(config, nextAction);
      setMonitorRunning(Boolean(res.running));
      if (typeof res.interval_seconds === "number") {
        setMonitorInterval(res.interval_seconds);
      }
      setGoogleNotice(
        res.running
          ? `Monitor 24/7 iniciado${typeof res.interval_seconds === "number" ? ` (cada ${res.interval_seconds}s)` : ""}.`
          : "Monitor 24/7 detenido."
      );
      await loadWhatsApp(false, false);
      await onRefreshSystemStatus();
    } catch (err) {
      setGoogleNotice(err instanceof Error ? err.message : "Error cambiando estado del Monitor 24/7");
    } finally {
      setGoogleBusy(false);
    }
  }

  async function handleSearchGmail(e?: React.FormEvent) {
    if (e) e.preventDefault();
    setInboxBusy(true);
    setInboxNotice(null);
    try {
      const res = await fetchGmailMessages(config, gmailQuery.trim() || "is:unread", 12);
      setGmailMessages(res.messages);
      if (res.error) {
        setInboxNotice(res.error);
      } else {
        setInboxNotice(`Gmail: ${res.messages.length} mensajes (${res.source || "live"}).`);
      }
    } catch (err) {
      setInboxNotice(err instanceof Error ? err.message : "Error consultando Gmail");
    } finally {
      setInboxBusy(false);
    }
  }

  async function handleSearchDrive(e?: React.FormEvent) {
    if (e) e.preventDefault();
    setInboxBusy(true);
    setInboxNotice(null);
    try {
      const res = await fetchDriveFiles(config, driveQuery.trim(), driveFolderId.trim(), 20);
      setDriveFiles(res.files);
      if (res.error) {
        setInboxNotice(res.error);
      } else {
        setInboxNotice(`Google Drive: ${res.files.length} archivos (${res.source || "live"}).`);
      }
    } catch (err) {
      setInboxNotice(err instanceof Error ? err.message : "Error consultando Google Drive");
    } finally {
      setInboxBusy(false);
    }
  }

  async function handleSyncFolderToMemory() {
    const folderTarget = driveFolderId.trim() || driveFolderMonitorInput.trim() || "root";
    await onDispatchCapabilityMission(
      "GDRIVE_CAPABILITY",
      `Sincroniza la carpeta de conocimiento de Google Drive '${folderTarget}' hacia la memoria cognitiva del workspace '${config.workspaceId}'`
    );
  }

  const bridgeHealth = waStatus?.bridge_health;
  const qrDataUrl = typeof bridgeHealth?.qr_data_url === "string" ? bridgeHealth.qr_data_url : null;
  const pairedUser = bridgeHealth?.user;
  const bridgeStatusText = String(bridgeHealth?.bridge_status || bridgeHealth?.status || "desconocido");
  const authBadge = authSourceLabel(googleStatus?.auth_source);

  return (
    <div className="omni-grid">
      {/* Card A: WhatsApp QR & Copiloto */}
      <section className="card" aria-label="WhatsApp QR y Copiloto">
        <div className="mission-meta">
          <h2>WhatsApp QR &amp; Copiloto</h2>
          <div className="row">
            <span className={waConnected ? "pill ok" : "pill warn"}>
              {waConnected ? "Conectado" : `Puente: ${bridgeStatusText}`}
            </span>
            <span className={waStatus?.policy?.owner_phone ? "pill ok" : "pill warn"}>
              Owner: {waStatus?.policy?.owner_phone || "Sin configurar"}
            </span>
          </div>
        </div>

        <div className="wa-qr-box">
          {waConnected ? (
            <div className="wa-paired-info">
              <span className="pill ok">✓ WhatsApp Vinculado</span>
              <div className="mono">
                JID: {pairedUser?.id || "Sesión activa"} {pairedUser?.name ? `(${pairedUser.name})` : ""}
              </div>
            </div>
          ) : qrDataUrl ? (
            <div className="wa-qr-frame">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={qrDataUrl} alt="Código QR de WhatsApp" className="wa-qr-img" />
              <span className="mono">Escanea con WhatsApp → Dispositivos vinculados (auto-sondeo 5s)</span>
            </div>
          ) : (
            <div className="mono" style={{ padding: "12px 0" }}>
              Esperando QR del puente Baileys ({waStatus?.bridge_url || "127.0.0.1:8090"})...
              {bridgeHealth?.lastError ? ` Error: ${String(bridgeHealth.lastError)}` : ""}
            </div>
          )}

          <div className="row">
            <button
              type="button"
              className="btn-secondary"
              disabled={waBusy}
              onClick={() => void loadWhatsApp(true, false)}
            >
              Actualizar QR
            </button>
            <button
              type="button"
              className="btn-secondary"
              disabled={waBusy}
              onClick={() => void handleBridgeControl("reconnect")}
            >
              Reconectar Puente
            </button>
            <button
              type="button"
              className="btn-reject"
              disabled={waBusy}
              onClick={() => void handleBridgeControl("logout")}
            >
              Cerrar Sesión WA
            </button>
          </div>
        </div>

        <form onSubmit={(e) => void handleSavePolicy(e)} className="field">
          <label htmlFor="wa-owner-phone">Política Owner / Whitelist / Copiloto</label>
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
            <label className="row mono" style={{ gap: "0.35rem", fontSize: "0.82rem" }}>
              <input
                type="checkbox"
                checked={waCopilotDefault}
                onChange={(e) => setWaCopilotDefault(e.target.checked)}
              />
              Copiloto
            </label>
            <button type="submit" className="btn-primary" disabled={waBusy}>
              Guardar Política
            </button>
          </div>
        </form>

        {waNotice && <div className="mono">{waNotice}</div>}

        <div>
          <h3 className="section-subtitle">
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
                      disabled={waBusy}
                      onClick={() => void handleDecidePending(item.item_id, true)}
                    >
                      Aprobar y Enviar
                    </button>
                    <button
                      type="button"
                      className="btn-reject"
                      disabled={waBusy}
                      onClick={() => void handleDecidePending(item.item_id, false)}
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

      {/* Card B: Google OAuth2 & CLI */}
      <section className="card" aria-label="Google OAuth2 y CLI">
        <div className="mission-meta">
          <h2>Google OAuth2 &amp; CLI</h2>
          <div className="row">
            <span className={authBadge.pillClass}>{authBadge.text}</span>
            {googleStatus?.connected_email && (
              <span className="pill ok">{googleStatus.connected_email}</span>
            )}
          </div>
        </div>

        <div className="row">
          <span className={googleStatus?.gmail_cli_available ? "pill ok" : "pill warn"}>
            CLI gmail: {googleStatus?.gmail_cli_available ? "Disponible" : "No detectada"}
          </span>
          <span className={googleStatus?.gdrive_cli_available ? "pill ok" : "pill warn"}>
            CLI gdrive: {googleStatus?.gdrive_cli_available ? "Disponible" : "No detectada"}
          </span>
          <span className={googleStatus?.has_client_credentials ? "pill ok" : "pill warn"}>
            Client ID/Secret: {googleStatus?.has_client_credentials ? "Guardados" : "Pendiente"}
          </span>
        </div>

        <form onSubmit={(e) => void handleSaveGoogleConfig(e)} className="field">
          <label htmlFor="google-client-id">Credenciales OAuth2 (Bóveda Cifrada Fernet)</label>
          <div className="row">
            <input
              id="google-client-id"
              placeholder="Google Client ID"
              value={clientIdInput}
              onChange={(e) => setClientIdInput(e.target.value)}
            />
            <input
              id="google-client-secret"
              type="password"
              placeholder="Google Client Secret"
              value={clientSecretInput}
              onChange={(e) => setClientSecretInput(e.target.value)}
            />
            <button
              type="submit"
              className="btn-secondary"
              disabled={googleBusy || !clientIdInput.trim() || !clientSecretInput.trim()}
            >
              Guardar Credenciales
            </button>
          </div>
        </form>

        <div className="row">
          <button
            type="button"
            className="btn-primary"
            disabled={googleBusy}
            onClick={() => void handleStartGoogleOAuth()}
          >
            Conectar con Google (OAuth2)
          </button>
          <button
            type="button"
            className="btn-secondary"
            disabled={googleBusy || googleStatus?.auth_source !== "oauth_vault"}
            onClick={() => void handleDisconnectGoogle()}
          >
            Desconectar
          </button>
          <button
            type="button"
            className="btn-secondary"
            disabled={googleBusy}
            onClick={() => void loadGoogleStatus()}
          >
            Refrescar Estado
          </button>
        </div>

        <div className="field" style={{ marginTop: "0.35rem" }}>
          <div className="mission-meta">
            <label htmlFor="wa-drive-folder">Monitor Proactivo (Gmail + Drive → WhatsApp)</label>
            <div className="row">
              <span className={monitorRunning ? "pill ok" : "pill warn"}>
                Monitor 24/7: {monitorRunning ? "ACTIVO" : "DETENIDO"}
              </span>
              {monitorInterval !== null && (
                <span className="mono">Intervalo: {monitorInterval}s</span>
              )}
            </div>
          </div>
          <div className="row">
            <input
              id="wa-drive-folder"
              placeholder="Drive Folder ID (opcional)"
              value={driveFolderMonitorInput}
              onChange={(e) => setDriveFolderMonitorInput(e.target.value)}
            />
            <button
              type="button"
              className="btn-primary"
              disabled={googleBusy}
              onClick={() => void handleRunMonitor()}
            >
              {googleBusy ? "Ejecutando..." : "Ejecutar Monitor Proactivo"}
            </button>
            <button
              type="button"
              className={monitorRunning ? "btn-secondary" : "btn-approve"}
              disabled={googleBusy}
              onClick={() => void handleToggleProactiveMonitor()}
            >
              {monitorRunning ? "Detener Monitor 24/7" : "Iniciar Monitor 24/7"}
            </button>
          </div>
          {monitorResult && (
            <div className="mono" style={{ fontSize: "0.78rem", marginTop: "0.35rem" }}>
              No leídos: {monitorResult.unread_emails_count} · Urgentes: {monitorResult.urgent_emails_count} · Chunks
              Drive: {monitorResult.drive_chunks_synced} · Notificado: {monitorResult.owner_notified ? "Sí" : "No"}
            </div>
          )}
        </div>

        {googleNotice && <div className="mono">{googleNotice}</div>}
      </section>

      {/* Card C: Bandeja Rápida Gmail & Google Drive */}
      <section className="card omni-card-wide" aria-label="Bandeja Rápida Gmail y Google Drive">
        <div className="mission-meta">
          <h2>Bandeja Rápida Gmail &amp; Google Drive</h2>
          <div className="subtab-strip" role="tablist" aria-label="Selector de bandeja rápida">
            <button
              type="button"
              role="tab"
              aria-selected={inboxTab === "gmail"}
              className={`subtab-btn ${inboxTab === "gmail" ? "active" : ""}`}
              onClick={() => setInboxTab("gmail")}
            >
              Gmail ({gmailMessages.length})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={inboxTab === "gdrive"}
              className={`subtab-btn ${inboxTab === "gdrive" ? "active" : ""}`}
              onClick={() => setInboxTab("gdrive")}
            >
              Google Drive ({driveFiles.length})
            </button>
          </div>
        </div>

        {inboxTab === "gmail" ? (
          <>
            <form onSubmit={(e) => void handleSearchGmail(e)} className="row">
              <input
                placeholder="Query Gmail (ej. is:unread, from:boss)"
                value={gmailQuery}
                onChange={(e) => setGmailQuery(e.target.value)}
                style={{ flex: 1, minWidth: "220px" }}
              />
              <button type="submit" className="btn-primary" disabled={inboxBusy}>
                {inboxBusy ? "Buscando..." : "Buscar Gmail"}
              </button>
              <button
                type="button"
                className="btn-secondary"
                disabled={inboxBusy}
                onClick={() =>
                  void onDispatchCapabilityMission(
                    "GMAIL_CAPABILITY",
                    `Resume los correos recientes que coincidan con '${gmailQuery.trim() || "is:unread"}'`
                  )
                }
              >
                Resumir con JARVIS
              </button>
            </form>

            {inboxNotice && <div className="mono">{inboxNotice}</div>}

            <div className="mission-list">
              {gmailMessages.length === 0 ? (
                <p className="mono">Pulsa &ldquo;Buscar Gmail&rdquo; para listar mensajes recientes.</p>
              ) : (
                gmailMessages.map((msg, idx) => {
                  const key = msg.id || msg.message_id || `mail-${idx}`;
                  const isOpen = expandedMailId === key;
                  return (
                    <div key={key} className="event-card">
                      <div className="mission-meta">
                        <strong>{msg.subject || "(Sin asunto)"}</strong>
                        <span className="mono">{msg.date || ""}</span>
                      </div>
                      <div className="mono" style={{ fontSize: "0.78rem" }}>
                        De: {msg.from || msg.sender || "Desconocido"}
                      </div>
                      {msg.snippet && <div style={{ marginTop: "0.3rem" }}>{msg.snippet}</div>}
                      {isOpen && msg.body && (
                        <pre style={{ marginTop: "0.4rem" }}>{msg.body}</pre>
                      )}
                      {msg.body && (
                        <button
                          type="button"
                          className="btn-ghost-sm"
                          onClick={() => setExpandedMailId(isOpen ? null : key)}
                        >
                          {isOpen ? "Ocultar cuerpo" : "Leer completo"}
                        </button>
                      )}
                    </div>
                  );
                })
              )}
            </div>
          </>
        ) : (
          <>
            <form onSubmit={(e) => void handleSearchDrive(e)} className="row">
              <input
                placeholder="Buscar archivo en Drive..."
                value={driveQuery}
                onChange={(e) => setDriveQuery(e.target.value)}
                style={{ flex: 1, minWidth: "200px" }}
              />
              <input
                placeholder="Folder ID (opcional)"
                value={driveFolderId}
                onChange={(e) => setDriveFolderId(e.target.value)}
                style={{ minWidth: "180px" }}
              />
              <button type="submit" className="btn-primary" disabled={inboxBusy}>
                {inboxBusy ? "Cargando..." : "Listar Drive"}
              </button>
              <button
                type="button"
                className="btn-approve"
                disabled={inboxBusy}
                onClick={() => void handleSyncFolderToMemory()}
              >
                Sincronizar Carpeta a Memoria
              </button>
            </form>

            {inboxNotice && <div className="mono">{inboxNotice}</div>}

            <div className="mission-list">
              {driveFiles.length === 0 ? (
                <p className="mono">Pulsa &ldquo;Listar Drive&rdquo; para explorar archivos o sincronizar carpeta.</p>
              ) : (
                driveFiles.map((file) => (
                  <div key={file.id} className="event-card">
                    <div className="mission-meta">
                      <strong>{file.name}</strong>
                      <span className="mono">{file.mimeType || file.mime_type || "archivo"}</span>
                    </div>
                    <div className="row" style={{ justifyContent: "space-between", marginTop: "0.3rem" }}>
                      <span className="mono">ID: {file.id}</span>
                      {(() => {
                        const rawLink = file.webViewLink || file.web_view_link;
                        if (!rawLink || !isSafeHttpUrl(String(rawLink))) return null;
                        return (
                          <a
                            href={String(rawLink)}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="mono"
                            style={{ color: "var(--accent)" }}
                          >
                            Abrir en Drive ↗
                          </a>
                        );
                      })()}
                    </div>
                  </div>
                ))
              )}
            </div>
          </>
        )}
      </section>
    </div>
  );
}
