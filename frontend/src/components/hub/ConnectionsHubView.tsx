"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  disconnectGoogleOAuth,
  fetchHubConnections,
  fetchHubWhatsAppQr,
  getUrlOriginSafe,
  HubConnectionsSnapshot,
  HubWhatsAppQrResponse,
  isSafeHttpUrl,
  JarvisConnectionConfig,
  launchHubChrome,
  saveGoogleOAuthConfig,
  startGoogleOAuth,
  updateHubConnections,
} from "@/lib/jarvisApi";

interface ConnectionsHubViewProps {
  config: JarvisConnectionConfig;
  onRefreshGlobalStatus: () => void;
}

export function ConnectionsHubView({ config, onRefreshGlobalStatus }: ConnectionsHubViewProps) {
  const [snapshot, setSnapshot] = useState<HubConnectionsSnapshot | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [saving, setSaving] = useState<boolean>(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Brain inputs
  const [brainMode, setBrainMode] = useState<"router" | "ollama">("router");
  const [geminiKey, setGeminiKey] = useState<string>("");
  const [ollamaModel, setOllamaModel] = useState<string>("qwen3.5:9b");

  // Folders
  const [folders, setFolders] = useState<string[]>([]);
  const [newFolderPath, setNewFolderPath] = useState<string>("");

  // Obsidian
  const [vaultPath, setVaultPath] = useState<string>("");

  // WhatsApp QR
  const [waQr, setWaQr] = useState<HubWhatsAppQrResponse | null>(null);
  const [waLoading, setWaLoading] = useState<boolean>(false);

  // Google OAuth
  const [oauthClientId, setOauthClientId] = useState<string>("");
  const [oauthClientSecret, setOauthClientSecret] = useState<string>("");
  const [oauthPopupOrigin, setOauthPopupOrigin] = useState<string | null>(null);

  const loadSnapshot = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      try {
        const data = await fetchHubConnections(config, signal);
        if (signal?.aborted) return;
        setSnapshot(data);
        setBrainMode(data.brain.mode === "ollama" ? "ollama" : "router");
        setOllamaModel(data.brain.ollama_model || "qwen3.5:9b");
        setFolders(data.folders.allowed_folders || []);
        setVaultPath(data.obsidian.vault_path || "");
        setErrorMsg(null);
      } catch (err) {
        if ((err as Error).name !== "AbortError") {
          setErrorMsg(err instanceof Error ? err.message : "No se pudieron cargar las conexiones");
        }
      } finally {
        if (!signal?.aborted) setLoading(false);
      }
    },
    [config]
  );

  useEffect(() => {
    const ctrl = new AbortController();
    const t = window.setTimeout(() => {
      void loadSnapshot(ctrl.signal);
    }, 0);
    return () => {
      window.clearTimeout(t);
      ctrl.abort();
    };
  }, [loadSnapshot]);

  // Listen for Google OAuth popup completion
  useEffect(() => {
    if (typeof window === "undefined") return;
    const onMessage = (evt: MessageEvent) => {
      const expectedOrigins = new Set<string>([window.location.origin]);
      const apiOrig = getUrlOriginSafe(config.apiUrl);
      if (apiOrig) expectedOrigins.add(apiOrig);
      if (oauthPopupOrigin) expectedOrigins.add(oauthPopupOrigin);
      if (!expectedOrigins.has(evt.origin)) return;

      const data = evt.data as { type?: string; connected_email?: string } | null;
      if (data?.type === "JARVIS_GOOGLE_OAUTH_OK") {
        setNotice(`Google conectado (${data.connected_email || "cuenta verificada"}).`);
        void loadSnapshot();
        onRefreshGlobalStatus();
      }
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [config.apiUrl, oauthPopupOrigin, loadSnapshot, onRefreshGlobalStatus]);

  const applyUpdate = async (patch: Parameters<typeof updateHubConnections>[1], okMessage: string) => {
    setSaving(true);
    setErrorMsg(null);
    setNotice(null);
    try {
      const updated = await updateHubConnections(config, patch);
      setSnapshot(updated);
      setFolders(updated.folders.allowed_folders || []);
      setVaultPath(updated.obsidian.vault_path || "");
      setNotice(okMessage);
      onRefreshGlobalStatus();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Error guardando configuración");
    } finally {
      setSaving(false);
    }
  };

  const handleLoadWaQr = async () => {
    setWaLoading(true);
    setErrorMsg(null);
    try {
      const qr = await fetchHubWhatsAppQr(config);
      setWaQr(qr);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Puente WhatsApp no disponible");
    } finally {
      setWaLoading(false);
    }
  };

  const handleConnectGoogle = async () => {
    setErrorMsg(null);
    try {
      const start = await startGoogleOAuth(config);
      if (!isSafeHttpUrl(start.authorization_url)) {
        setErrorMsg("URL de autorización inválida.");
        return;
      }
      setOauthPopupOrigin(getUrlOriginSafe(start.authorization_url));
      window.open(start.authorization_url, "jarvis_google_oauth", "width=540,height=680");
    } catch (err) {
      setErrorMsg(
        err instanceof Error
          ? err.message
          : "Configura tus credenciales en Configuración avanzada antes de conectar."
      );
    }
  };

  const handleSaveGoogleCreds = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!oauthClientId.trim() || !oauthClientSecret.trim()) return;
    setSaving(true);
    setErrorMsg(null);
    try {
      await saveGoogleOAuthConfig(config, oauthClientId, oauthClientSecret);
      setOauthClientSecret("");
      setNotice("Credenciales de Google guardadas en bóveda cifrada.");
      await loadSnapshot();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "No se pudieron guardar las credenciales");
    } finally {
      setSaving(false);
    }
  };

  const handleLaunchChrome = async () => {
    setSaving(true);
    setErrorMsg(null);
    try {
      const res = await launchHubChrome(config);
      if (res.ok) {
        setNotice("Chrome conectado a JARVIS iniciado.");
      } else {
        setErrorMsg(res.error || "No se pudo abrir Chrome.");
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Error abriendo Chrome");
    } finally {
      setSaving(false);
    }
  };

  if (loading && !snapshot) {
    return (
      <section className="card">
        <p className="hub-muted-note">Cargando estado de conexiones...</p>
      </section>
    );
  }

  return (
    <div className="hub-connections-wrap">
      {notice && <div className="pill ok">✓ {notice}</div>}
      {errorMsg && (
        <div className="adr002-banner" role="alert">
          <span>{errorMsg}</span>
        </div>
      )}

      <div className="omni-grid">
        {/* 1. Cerebro IA */}
        <section className="card">
          <div className="mission-meta">
            <h2>1. Cerebro IA</h2>
            <span className={`pill ${snapshot?.brain.gemini_configured || brainMode === "ollama" ? "ok" : "warn"}`}>
              {brainMode === "router"
                ? snapshot?.brain.gemini_configured
                  ? "Conectado (Híbrido)"
                  : "Listo (Ollama respaldo)"
                : "Conectado (Solo Local)"}
            </span>
          </div>
          <p className="skill-desc">
            Elige entre usar Gemini rápido en la nube con respaldo en tu PC, o mantener todo 100% offline.
          </p>
          <div className="field">
            <label htmlFor="hub-brain-mode">Modo de respuesta</label>
            <select
              id="hub-brain-mode"
              value={brainMode}
              onChange={(e) => setBrainMode(e.target.value === "ollama" ? "ollama" : "router")}
            >
              <option value="router">Híbrido (Gemini + Ollama respaldo)</option>
              <option value="ollama">Solo Local Privado (Ollama)</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="hub-gemini-key">
              Clave Gemini {snapshot?.brain.gemini_configured ? `(guardada: ${snapshot.brain.gemini_key_masked})` : "(opcional)"}
            </label>
            <input
              id="hub-gemini-key"
              type="password"
              placeholder={snapshot?.brain.gemini_configured ? "Dejar vacío para conservar la actual" : "AIza..."}
              value={geminiKey}
              onChange={(e) => setGeminiKey(e.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor="hub-ollama-model">Modelo local (Ollama)</label>
            <select
              id="hub-ollama-model"
              value={ollamaModel}
              onChange={(e) => setOllamaModel(e.target.value)}
            >
              {(snapshot?.brain.ollama_models_suggested || ["qwen3.5:9b", "qwen3:8b", "gemma3:4b-it-qat"]).map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))}
            </select>
          </div>
          <div className="row">
            <button
              type="button"
              className="btn-primary"
              disabled={saving}
              onClick={() =>
                void applyUpdate(
                  {
                    brain_mode: brainMode,
                    ollama_model: ollamaModel,
                    ...(geminiKey.trim() ? { gemini_api_key: geminiKey.trim() } : {}),
                  },
                  "Preferencias del Cerebro IA actualizadas."
                )
              }
            >
              Guardar Cerebro IA
            </button>
          </div>
        </section>

        {/* 2. Carpetas de Windows */}
        <section className="card">
          <div className="mission-meta">
            <h2>2. Carpetas de Windows</h2>
            <span className={`pill ${folders.length > 0 ? "ok" : "warn"}`}>
              {folders.length > 0 ? `Listo (${folders.length} rutas)` : "Pendiente configurar"}
            </span>
          </div>
          <p className="skill-desc">
            Carpetas de tu computadora donde JARVIS puede buscar, leer y organizar archivos.
          </p>
          <div className="hub-folder-list">
            {folders.map((folder) => (
              <div key={folder} className="hub-folder-chip">
                <span className="mono">{folder}</span>
                <button
                  type="button"
                  className="btn-ghost-sm"
                  disabled={saving}
                  onClick={() => {
                    const next = folders.filter((f) => f !== folder);
                    void applyUpdate({ allowed_folders: next }, "Lista de carpetas actualizada.");
                  }}
                >
                  Quitar
                </button>
              </div>
            ))}
          </div>
          <form
            className="row"
            onSubmit={(e) => {
              e.preventDefault();
              const clean = newFolderPath.trim();
              if (!clean || folders.includes(clean)) return;
              const next = [...folders, clean];
              setNewFolderPath("");
              void applyUpdate({ allowed_folders: next }, `Carpeta añadida: ${clean}`);
            }}
          >
            <input
              placeholder="C:\Users\hector\Proyectos"
              value={newFolderPath}
              onChange={(e) => setNewFolderPath(e.target.value)}
              style={{ flex: 1 }}
            />
            <button type="submit" className="btn-secondary" disabled={saving || !newFolderPath.trim()}>
              Agregar carpeta
            </button>
          </form>
        </section>

        {/* 3. Apps de Windows y Chrome */}
        <section className="card">
          <div className="mission-meta">
            <h2>3. Apps de Windows y Chrome</h2>
            <span className="pill ok">Listo ({snapshot?.desktop.tools_count || 0} acciones)</span>
          </div>
          <p className="skill-desc">
            Control directo para abrir programas, capturar pantalla, gestionar ventanas y navegar en tu Chrome persistente.
          </p>
          <div className="row">
            <button type="button" className="btn-primary" disabled={saving} onClick={() => void handleLaunchChrome()}>
              Abrir Chrome conectado a JARVIS
            </button>
          </div>
        </section>

        {/* 4. WhatsApp */}
        <section className="card">
          <div className="mission-meta">
            <h2>4. WhatsApp</h2>
            <span className={`pill ${snapshot?.whatsapp.connected ? "ok" : "warn"}`}>
              {snapshot?.whatsapp.connected ? "Conectado" : "Pendiente vincular"}
            </span>
          </div>
          <p className="skill-desc">
            Envía mensajes y recibe resúmenes en WhatsApp con aprobación previa cuando escribas a terceros.
          </p>
          <div className="row">
            <button type="button" className="btn-secondary" disabled={waLoading} onClick={() => void handleLoadWaQr()}>
              {waLoading ? "Consultando..." : "Ver QR y vincular"}
            </button>
            <label className="row" style={{ gap: "0.45rem" }}>
              <input
                type="checkbox"
                checked={Boolean(snapshot?.whatsapp.copilot_default)}
                onChange={(e) =>
                  void applyUpdate(
                    { whatsapp_copilot: e.target.checked },
                    e.target.checked ? "Copiloto de WhatsApp activado." : "Copiloto de WhatsApp desactivado."
                  )
                }
              />
              <span>Modo Copiloto</span>
            </label>
          </div>
          {waQr && (
            <div className="wa-qr-box">
              {waQr.connected ? (
                <div className="wa-paired-info">
                  <strong>Vinculado como {waQr.user?.name || waQr.user?.id || "WhatsApp activo"}</strong>
                </div>
              ) : waQr.qr_data_url ? (
                <div className="wa-qr-frame">
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img src={waQr.qr_data_url} alt="Código QR de WhatsApp" className="wa-qr-img" />
                  <span className="hub-muted-note">Escanea este código desde WhatsApp → Dispositivos vinculados.</span>
                </div>
              ) : (
                <span className="hub-muted-note">
                  Estado actual: {waQr.bridge_status}. {waQr.last_error || "Inicia el puente de WhatsApp para generar QR."}
                </span>
              )}
            </div>
          )}
        </section>

        {/* 5. Google (Gmail & Drive) */}
        <section className="card">
          <div className="mission-meta">
            <h2>5. Google (Gmail &amp; Drive)</h2>
            <span className={`pill ${snapshot?.google.connected ? "ok" : "warn"}`}>
              {snapshot?.google.connected
                ? `Conectado (${snapshot.google.connected_email || "Google"})`
                : "Pendiente configurar"}
            </span>
          </div>
          <p className="skill-desc">
            Permite que JARVIS lea tus correos importantes, redacte respuestas y administre carpetas de Google Drive.
          </p>
          <div className="row">
            <button type="button" className="btn-primary" onClick={() => void handleConnectGoogle()}>
              {snapshot?.google.connected ? "Reconectar con Google" : "Conectar con Google"}
            </button>
            {snapshot?.google.connected && (
              <button
                type="button"
                className="btn-secondary"
                onClick={async () => {
                  await disconnectGoogleOAuth(config);
                  setNotice("Sesión de Google desconectada.");
                  void loadSnapshot();
                }}
              >
                Desconectar
              </button>
            )}
          </div>
          <details className="hub-tool-details">
            <summary className="hub-details-summary">Configuración avanzada de credenciales</summary>
            <form onSubmit={(e) => void handleSaveGoogleCreds(e)} className="field" style={{ marginTop: "8px" }}>
              <input
                placeholder="Google Client ID"
                value={oauthClientId}
                onChange={(e) => setOauthClientId(e.target.value)}
              />
              <input
                type="password"
                placeholder="Google Client Secret"
                value={oauthClientSecret}
                onChange={(e) => setOauthClientSecret(e.target.value)}
              />
              <button type="submit" className="btn-secondary btn-sm" disabled={saving}>
                Guardar credenciales
              </button>
            </form>
          </details>
        </section>

        {/* 6. Obsidian */}
        <section className="card">
          <div className="mission-meta">
            <h2>6. Obsidian</h2>
            <span className={`pill ${snapshot?.obsidian.exists ? "ok" : "warn"}`}>
              {snapshot?.obsidian.exists ? "Conectado" : "Pendiente configurar"}
            </span>
          </div>
          <p className="skill-desc">
            Conecta tu bóveda local de notas Markdown para buscar, leer y guardar apuntes desde el chat.
          </p>
          <div className="row">
            <input
              placeholder="C:\Users\hector\Documents\Obsidian"
              value={vaultPath}
              onChange={(e) => setVaultPath(e.target.value)}
              style={{ flex: 1 }}
            />
            <button
              type="button"
              className="btn-secondary"
              disabled={saving}
              onClick={() => void applyUpdate({ obsidian_vault_path: vaultPath }, "Ruta de Obsidian guardada.")}
            >
              Guardar bóveda
            </button>
          </div>
        </section>

        {/* 7. Voz y Proactividad 24/7 */}
        <section className="card omni-card-wide">
          <div className="mission-meta">
            <h2>7. Voz y Proactividad 24/7</h2>
            <span className={`pill ${snapshot?.voice_proactivity.proactive_running ? "ok" : "warn"}`}>
              {snapshot?.voice_proactivity.proactive_running ? "Monitor Activo" : "En espera"}
            </span>
          </div>
          <div className="row" style={{ justifyContent: "space-between" }}>
            <div className="row">
              <span className={`pill ${snapshot?.voice_proactivity.stt_ready ? "ok" : "warn"}`}>
                Voz Entrada: {snapshot?.voice_proactivity.stt_ready ? "Offline Listo" : "Usar navegador"}
              </span>
              <span className={`pill ${snapshot?.voice_proactivity.tts_ready ? "ok" : "warn"}`}>
                Voz Salida: {snapshot?.voice_proactivity.tts_ready ? "Piper Listo" : "Síntesis estándar"}
              </span>
            </div>
            <label className="row" style={{ gap: "0.5rem" }}>
              <input
                type="checkbox"
                checked={Boolean(snapshot?.voice_proactivity.proactive_enabled)}
                onChange={(e) =>
                  void applyUpdate(
                    { proactive_enabled: e.target.checked },
                    e.target.checked ? "Alertas proactivas 24/7 activadas." : "Alertas proactivas pausadas."
                  )
                }
              />
              <span>Activar alertas proactivas y recordatorios 24/7</span>
            </label>
          </div>
        </section>
      </div>
    </div>
  );
}
