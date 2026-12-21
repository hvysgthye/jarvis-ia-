"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ReactorState, StarkArcReactor } from "@/components/StarkArcReactor";
import { VoiceActivityState, VoiceClapController } from "@/components/VoiceClapController";
import {
  deleteHubSession,
  fetchHubSession,
  fetchHubSessions,
  generateIdempotencyKey,
  HubApprovalItem,
  HubImageAttachment,
  HubSessionItem,
  JarvisConnectionConfig,
  resolveHubApproval,
  streamHubChat,
  submitHubVoiceTurn,
  uploadHubFile,
} from "@/lib/jarvisApi";

interface ToolTraceCardItem {
  callId: string;
  toolName: string;
  summary: string;
  status: "running" | "done" | "error" | "approval";
  output?: string;
}

interface ChatImagePreview {
  filename: string;
  mimeType: string;
  dataBase64: string;
}

interface HubChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  images?: ChatImagePreview[];
  tools?: ToolTraceCardItem[];
}

interface StartHubViewProps {
  config: JarvisConnectionConfig;
  voiceMode: "browser" | "offline_pc";
  voiceBarOpen: boolean;
  onVoiceModeChange: (mode: "browser" | "offline_pc") => void;
  onReactorStateChange: (state: ReactorState) => void;
  onAudioLevelChange: (level: number) => void;
  onDoubleClap: () => void;
  onApprovalsChanged: () => void;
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

function formatRelativeDate(ts?: number): string {
  if (!ts) return "";
  const diffSec = Math.max(0, Math.floor(Date.now() / 1000 - ts));
  if (diffSec < 60) return "Ahora";
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)} min`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)} h`;
  return new Date(ts * 1000).toLocaleDateString("es-MX", { day: "2-digit", month: "short" });
}

interface ParsedSegment {
  type: "text" | "code";
  lang?: string;
  content: string;
}

function splitMarkdownSegments(text: string): ParsedSegment[] {
  const segments: ParsedSegment[] = [];
  const regex = /```([a-zA-Z0-9_-]*)\n([\s\S]*?)```/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null = regex.exec(text);
  while (match !== null) {
    if (match.index > lastIndex) {
      segments.push({ type: "text", content: text.slice(lastIndex, match.index) });
    }
    segments.push({
      type: "code",
      lang: match[1] || "texto",
      content: match[2].replace(/\n$/, ""),
    });
    lastIndex = regex.lastIndex;
    match = regex.exec(text);
  }
  if (lastIndex < text.length) {
    segments.push({ type: "text", content: text.slice(lastIndex) });
  }
  return segments;
}

function renderInlineFormatting(line: string): React.ReactNode[] {
  const parts = line.split(/(`[^`]+`|\*\*[^*]+\*\*)/g);
  return parts.map((part, idx) => {
    if (part.startsWith("`") && part.endsWith("`") && part.length >= 2) {
      return (
        <code key={idx} className="inline-code">
          {part.slice(1, -1)}
        </code>
      );
    }
    if (part.startsWith("**") && part.endsWith("**") && part.length >= 4) {
      return <strong key={idx}>{part.slice(2, -2)}</strong>;
    }
    return <React.Fragment key={idx}>{part}</React.Fragment>;
  });
}

function MessageContent({ content }: { content: string }) {
  const [copiedIdx, setCopiedIdx] = useState<number | null>(null);
  const segments = useMemo(() => splitMarkdownSegments(content), [content]);

  async function copyCode(text: string, idx: number) {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedIdx(idx);
      window.setTimeout(() => setCopiedIdx((curr) => (curr === idx ? null : curr)), 1600);
    } catch {
      // clipboard blocked
    }
  }

  return (
    <div className="bubble-body">
      {segments.map((seg, idx) => {
        if (seg.type === "code") {
          return (
            <div key={idx} className="code-block">
              <div className="code-block-header">
                <span className="mono">{seg.lang}</span>
                <button type="button" className="btn-ghost-sm" onClick={() => void copyCode(seg.content, idx)}>
                  {copiedIdx === idx ? "Copiado ✓" : "Copiar"}
                </button>
              </div>
              <pre>{seg.content}</pre>
            </div>
          );
        }
        const lines = seg.content.split("\n");
        return (
          <div key={idx} className="bubble-text">
            {lines.map((ln, lineIdx) => (
              <React.Fragment key={lineIdx}>
                {renderInlineFormatting(ln)}
                {lineIdx < lines.length - 1 && <br />}
              </React.Fragment>
            ))}
          </div>
        );
      })}
    </div>
  );
}

const QUICK_CHIPS = [
  { id: "downloads", label: "Organiza mis Descargas", prompt: "Revisa mi carpeta de Descargas y dime qué archivos hay para organizarlos." },
  { id: "emails", label: "Revisa mis correos", prompt: "Revisa mis correos recientes no leídos y dime si hay algo importante." },
  { id: "chrome", label: "Abre Chrome y busca...", prefill: "Abre Chrome y busca " },
  { id: "file", label: "Resume un archivo", action: "upload" as const },
];

export function StartHubView({
  config,
  voiceMode,
  voiceBarOpen,
  onVoiceModeChange,
  onReactorStateChange,
  onAudioLevelChange,
  onDoubleClap,
  onApprovalsChanged,
}: StartHubViewProps) {
  const [sessions, setSessions] = useState<HubSessionItem[]>([]);
  const [sessionSearch, setSessionSearch] = useState<string>("");
  const [activeSessionId, setActiveSessionId] = useState<string>("hub_inicio");
  const [messages, setMessages] = useState<HubChatMessage[]>([]);
  const [composerText, setComposerText] = useState<string>("");
  const [pendingImages, setPendingImages] = useState<ChatImagePreview[]>([]);
  const [uploadNotice, setUploadNotice] = useState<string | null>(null);
  const [streaming, setStreaming] = useState<boolean>(false);
  const [liveStatusText, setLiveStatusText] = useState<string>("");
  const [pendingApproval, setPendingApproval] = useState<HubApprovalItem | null>(null);
  const [approvalBusy, setApprovalBusy] = useState<boolean>(false);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [dragOver, setDragOver] = useState<boolean>(false);

  // Voice states
  const [browserVoiceState, setBrowserVoiceState] = useState<VoiceActivityState>("IDLE");
  const [recordingOffline, setRecordingOffline] = useState<boolean>(false);
  const [offlineSpeaking, setOfflineSpeaking] = useState<boolean>(false);
  const [latestResponseKey, setLatestResponseKey] = useState<string>("");

  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const messagesEndRef = useRef<HTMLDivElement | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const mediaChunksRef = useRef<Blob[]>([]);
  const offlineAudioRef = useRef<HTMLAudioElement | null>(null);

  const loadSessions = useCallback(
    async (signal?: AbortSignal) => {
      try {
        const list = await fetchHubSessions(config, signal);
        if (!signal?.aborted) {
          setSessions(list);
        }
      } catch (err) {
        if ((err as Error).name !== "AbortError" && !signal?.aborted) {
          setErrorBanner(
            err instanceof Error ? `No se pudieron cargar las conversaciones: ${err.message}` : "Error cargando conversaciones"
          );
        }
      }
    },
    [config]
  );

  useEffect(() => {
    const ctrl = new AbortController();
    const t = window.setTimeout(() => {
      void loadSessions(ctrl.signal);
    }, 0);
    return () => {
      window.clearTimeout(t);
      ctrl.abort();
    };
  }, [loadSessions]);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages, liveStatusText, pendingApproval]);

  useEffect(() => {
    if (offlineSpeaking || browserVoiceState === "SPEAKING") {
      onReactorStateChange("SPEAKING");
    } else if (recordingOffline || browserVoiceState === "LISTENING") {
      onReactorStateChange("LISTENING");
    } else if (pendingApproval) {
      onReactorStateChange("AWAITING_CONFIRMATION");
    } else if (streaming) {
      onReactorStateChange("RUNNING");
    } else {
      onReactorStateChange("IDLE");
    }
  }, [offlineSpeaking, browserVoiceState, recordingOffline, pendingApproval, streaming, onReactorStateChange]);

  const resizeTextarea = useCallback(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(180, Math.max(44, el.scrollHeight))}px`;
  }, []);

  useEffect(() => {
    resizeTextarea();
  }, [composerText, resizeTextarea]);

  const handleSelectSession = async (sessionId: string) => {
    if (streaming) return;
    setActiveSessionId(sessionId);
    setPendingApproval(null);
    setErrorBanner(null);
    try {
      const detail = await fetchHubSession(config, sessionId);
      setMessages(
        (detail.messages || []).map((m, idx) => ({
          id: `${sessionId}_${idx}`,
          role: m.role === "user" ? "user" : "assistant",
          content: m.content,
        }))
      );
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "No se pudo cargar la conversación");
    }
  };

  const handleNewSession = useCallback(() => {
    if (streaming) abortRef.current?.abort();
    setActiveSessionId(generateIdempotencyKey("hub"));
    setMessages([]);
    setPendingApproval(null);
    setErrorBanner(null);
    setLiveStatusText("");
  }, [streaming]);

  const handleDeleteSession = async (e: React.MouseEvent, targetId: string) => {
    e.stopPropagation();
    try {
      await deleteHubSession(config, targetId);
      setSessions((prev) => prev.filter((s) => s.session_id !== targetId));
      if (targetId === activeSessionId) {
        handleNewSession();
      }
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Error al eliminar conversación");
    }
  };

  const handleFilesSelected = async (files: FileList | File[]) => {
    const fileArray = Array.from(files);
    if (!fileArray.length) return;
    setErrorBanner(null);

    for (const file of fileArray) {
      try {
        const res = await uploadHubFile(config, file);
        if (res.kind === "image" && res.image_base64) {
          setPendingImages((prev) => [
            ...prev.slice(-3),
            {
              filename: res.filename,
              mimeType: res.mime_type || "image/png",
              dataBase64: res.image_base64 as string,
            },
          ]);
        } else {
          setUploadNotice(res.summary || `Archivo "${res.filename}" listo para usar en el chat.`);
        }
      } catch (err) {
        setErrorBanner(err instanceof Error ? err.message : `No se pudo procesar ${file.name}`);
      }
    }
  };

  const sendMessage = useCallback(
    async (textOverride?: string) => {
      const cleanText = (textOverride ?? composerText).trim();
      const imagesToSend = textOverride === undefined ? pendingImages : [];
      if (!cleanText && imagesToSend.length === 0) return;
      if (streaming) return;

      setErrorBanner(null);
      setPendingApproval(null);
      if (textOverride === undefined) {
        setComposerText("");
        setPendingImages([]);
        setUploadNotice(null);
      }

      const userMsgId = `u_${Date.now().toString(36)}`;
      const assistantMsgId = `a_${Date.now().toString(36)}`;

      setMessages((prev) => [
        ...prev,
        {
          id: userMsgId,
          role: "user",
          content: cleanText || "(Imagen adjunta)",
          images: imagesToSend.length ? imagesToSend : undefined,
        },
        {
          id: assistantMsgId,
          role: "assistant",
          content: "",
          tools: [],
        },
      ]);

      const ctrl = new AbortController();
      abortRef.current = ctrl;
      setStreaming(true);
      setLiveStatusText("Pensando...");

      const apiImages: HubImageAttachment[] = imagesToSend.map((img) => ({
        mime_type: img.mimeType,
        data_base64: img.dataBase64,
      }));

      try {
        await streamHubChat(
          config,
          {
            message: cleanText,
            session_id: activeSessionId,
            images: apiImages,
            use_rag: true,
            max_steps: 8,
          },
          (ev) => {
            if (ev.event === "status") {
              setLiveStatusText(String(ev.data.message || "Procesando..."));
            } else if (ev.event === "tool_start") {
              const callId = String(ev.data.call_id || Math.random());
              const toolName = String(ev.data.tool_name || "herramienta");
              const summary = String(ev.data.summary_es || `Usando ${toolName}...`);
              setLiveStatusText(summary);
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === assistantMsgId
                    ? {
                        ...m,
                        tools: [
                          ...(m.tools || []),
                          { callId, toolName, summary, status: "running" },
                        ],
                      }
                    : m
                )
              );
            } else if (ev.event === "tool_result") {
              const callId = String(ev.data.call_id || "");
              const ok = Boolean(ev.data.success);
              const output = String(ev.data.output || ev.data.error || "");
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === assistantMsgId
                    ? {
                        ...m,
                        tools: (m.tools || []).map((t) =>
                          t.callId === callId
                            ? { ...t, status: ok ? "done" : "error", output }
                            : t
                        ),
                      }
                    : m
                )
              );
            } else if (ev.event === "approval_required") {
              const approval: HubApprovalItem = {
                id: String(ev.data.approval_id || ""),
                workspace_id: config.workspaceId,
                session_id: activeSessionId,
                source: "hub_agent",
                tool_name: String(ev.data.tool_name || ""),
                summary_es: String(ev.data.summary_es || "Acción pendiente de confirmación."),
                args_preview: String(ev.data.args_preview || ""),
                risk_level: "CONFIRM",
                status: "PENDING",
                created_at: Date.now() / 1000,
              };
              setPendingApproval(approval);
              onApprovalsChanged();
            } else if (ev.event === "token") {
              const chunk = String(ev.data.text || "");
              if (chunk) {
                setMessages((prev) =>
                  prev.map((m) =>
                    m.id === assistantMsgId ? { ...m, content: `${m.content}${chunk}` } : m
                  )
                );
              }
            } else if (ev.event === "done") {
              const finalText = String(ev.data.text || "");
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === assistantMsgId
                    ? { ...m, content: m.content.trim() ? m.content : finalText }
                    : m
                )
              );
              setLatestResponseKey(`${assistantMsgId}:${Date.now()}`);
            } else if (ev.event === "error") {
              setErrorBanner(String(ev.data.error || "Ocurrió un problema generando la respuesta."));
            }
          },
          ctrl.signal
        );
      } catch (err) {
        if ((err as Error).name !== "AbortError") {
          setErrorBanner(err instanceof Error ? err.message : "Error de conexión con JARVIS");
        }
      } finally {
        setStreaming(false);
        setLiveStatusText("");
        abortRef.current = null;
        void loadSessions();
      }
    },
    [composerText, pendingImages, streaming, config, activeSessionId, loadSessions, onApprovalsChanged]
  );

  const handleResolveInlineApproval = async (decision: "approve" | "reject") => {
    if (!pendingApproval) return;
    setApprovalBusy(true);
    try {
      const res = await resolveHubApproval(config, pendingApproval.id, decision);
      setPendingApproval(null);
      onApprovalsChanged();
      const note =
        decision === "approve"
          ? res.execution_output || "Acción aprobada y ejecutada."
          : "Acción rechazada. No se realizaron cambios.";
      setMessages((prev) => [
        ...prev,
        {
          id: `apr_${Date.now().toString(36)}`,
          role: "assistant",
          content: note,
        },
      ]);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "No se pudo resolver la aprobación");
    } finally {
      setApprovalBusy(false);
    }
  };

  const toggleOfflineRecording = async () => {
    if (recordingOffline) {
      mediaRecorderRef.current?.stop();
      setRecordingOffline(false);
      return;
    }
    setErrorBanner(null);
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      setErrorBanner("Tu navegador no permite grabar audio desde el micrófono.");
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const recorder = new MediaRecorder(stream);
      mediaChunksRef.current = [];
      recorder.ondataavailable = (evt) => {
        if (evt.data.size > 0) mediaChunksRef.current.push(evt.data);
      };
      recorder.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        const blob = new Blob(mediaChunksRef.current, { type: recorder.mimeType || "audio/webm" });
        if (blob.size < 256) return;
        setLiveStatusText("Procesando audio...");
        setStreaming(true);
        try {
          const buf = await blob.arrayBuffer();
          const b64 = arrayBufferToBase64(buf);
          const turnRes = await submitHubVoiceTurn(config, {
            audio_base64: b64,
            mime_type: blob.type || "audio/webm",
            session_id: activeSessionId,
            transcript_hint: composerText.trim() || undefined,
          });
          setMessages((prev) => [
            ...prev,
            { id: `vu_${Date.now()}`, role: "user", content: turnRes.transcript },
            {
              id: `va_${Date.now() + 1}`,
              role: "assistant",
              content: turnRes.reply,
              tools: (turnRes.tool_events || []).map((t, idx) => ({
                callId: String(t.call_id || idx),
                toolName: String(t.tool_name || "herramienta"),
                summary: String(t.summary_es || t.tool_name || "Herramienta"),
                status: t.success === false ? "error" : "done",
                output: String(t.output || ""),
              })),
            },
          ]);
          if (turnRes.audio_wav_base64) {
            offlineAudioRef.current?.pause();
            const audio = new Audio(`data:audio/wav;base64,${turnRes.audio_wav_base64}`);
            offlineAudioRef.current = audio;
            setOfflineSpeaking(true);
            audio.onended = () => setOfflineSpeaking(false);
            audio.onerror = () => setOfflineSpeaking(false);
            void audio.play().catch(() => setOfflineSpeaking(false));
          }
          void loadSessions();
        } catch (err) {
          setErrorBanner(err instanceof Error ? err.message : "No se pudo procesar el turno de voz offline");
        } finally {
          setStreaming(false);
          setLiveStatusText("");
        }
      };
      mediaRecorderRef.current = recorder;
      recorder.start();
      setRecordingOffline(true);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Permiso de micrófono requerido");
    }
  };

  const handleBrowserTranscript = useCallback(
    (text: string, autoSubmit: boolean) => {
      if (autoSubmit) {
        void sendMessage(text);
      } else {
        setComposerText((prev) => (prev ? `${prev} ${text}` : text));
      }
    },
    [sendMessage]
  );

  const latestAssistantText = useMemo(() => {
    const rev = [...messages].reverse().find((m) => m.role === "assistant" && m.content.trim());
    return rev?.content || "";
  }, [messages]);

  const filteredSessions = useMemo(() => {
    const q = sessionSearch.trim().toLowerCase();
    if (!q) return sessions;
    return sessions.filter(
      (s) => s.title.toLowerCase().includes(q) || s.preview.toLowerCase().includes(q)
    );
  }, [sessions, sessionSearch]);

  return (
    <div
      className={`hub-layout ${dragOver ? "hub-drag-active" : ""}`}
      onDragOver={(e) => {
        e.preventDefault();
        setDragOver(true);
      }}
      onDragLeave={() => setDragOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setDragOver(false);
        if (e.dataTransfer.files?.length) {
          void handleFilesSelected(e.dataTransfer.files);
        }
      }}
    >
      {/* Barra lateral de conversaciones */}
      <aside className="card hub-sidebar" aria-label="Conversaciones">
        <button type="button" className="btn-primary hub-new-btn" onClick={handleNewSession}>
          + Nueva conversación
        </button>
        <input
          type="search"
          placeholder="Buscar conversación..."
          value={sessionSearch}
          onChange={(e) => setSessionSearch(e.target.value)}
        />
        <div className="hub-session-list">
          {filteredSessions.length === 0 ? (
            <p className="hub-muted-note">
              {sessions.length === 0 ? "Aún no hay conversaciones guardadas." : "Sin coincidencias."}
            </p>
          ) : (
            filteredSessions.map((sess) => (
              <div
                key={sess.session_id}
                role="button"
                tabIndex={0}
                className={`mission-item session-row ${sess.session_id === activeSessionId ? "active" : ""}`}
                onClick={() => void handleSelectSession(sess.session_id)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") void handleSelectSession(sess.session_id);
                }}
              >
                <div className="session-select-btn">
                  <div className="hub-session-title">{sess.title || sess.preview || "Conversación"}</div>
                  <div className="hub-session-meta">
                    <span>{formatRelativeDate(sess.updated_at)}</span>
                    <span>{sess.turn_count} msgs</span>
                  </div>
                </div>
                <button
                  type="button"
                  className="btn-ghost-sm"
                  aria-label={`Eliminar conversación ${sess.title}`}
                  onClick={(e) => void handleDeleteSession(e, sess.session_id)}
                >
                  ✕
                </button>
              </div>
            ))
          )}
        </div>
      </aside>

      {/* Área central unificada */}
      <section className="card hub-chat-stage" aria-label="Chat con JARVIS">
        {(voiceBarOpen || voiceMode === "browser") && (
          <div style={{ display: voiceBarOpen ? "block" : "none" }}>
            <VoiceClapController
              latestAssistantText={latestAssistantText}
              latestResponseKey={latestResponseKey}
              onTranscript={handleBrowserTranscript}
              onDoubleClap={onDoubleClap}
              onVoiceStateChange={setBrowserVoiceState}
              onAudioLevel={onAudioLevelChange}
              compact
            />
          </div>
        )}

        {errorBanner && (
          <div className="adr002-banner" role="alert">
            <span>{errorBanner}</span>
          </div>
        )}

        <div className="hub-messages">
          {messages.length === 0 ? (
            <div className="hub-welcome">
              <StarkArcReactor
                state={streaming ? "RUNNING" : "IDLE"}
                size="hero"
                label="LISTO PARA AYUDARTE"
              />
              <h2>Hola Héctor, ¿en qué trabajamos hoy?</h2>
              <p className="hub-muted-note">
                Puedo organizar tus archivos, controlar aplicaciones y Chrome, revisar tu correo o recordar lo importante.
              </p>
              <div className="hub-quick-chips">
                {QUICK_CHIPS.map((chip) => (
                  <button
                    key={chip.id}
                    type="button"
                    className="btn-secondary hub-chip-btn"
                    onClick={() => {
                      if (chip.action === "upload") {
                        fileInputRef.current?.click();
                      } else if (chip.prefill) {
                        setComposerText(chip.prefill);
                        textareaRef.current?.focus();
                      } else if (chip.prompt) {
                        void sendMessage(chip.prompt);
                      }
                    }}
                  >
                    {chip.label}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            messages.map((msg) => (
              <article
                key={msg.id}
                className={`chat-bubble ${msg.role === "user" ? "chat-bubble-user" : "chat-bubble-assistant"}`}
              >
                <div className="chat-bubble-header">
                  <strong>{msg.role === "user" ? "Tú" : "JARVIS"}</strong>
                </div>

                {msg.images && msg.images.length > 0 && (
                  <div className="hub-attached-previews">
                    {msg.images.map((img, i) => (
                      // eslint-disable-next-line @next/next/no-img-element
                      <img
                        key={i}
                        src={`data:${img.mimeType};base64,${img.dataBase64}`}
                        alt={img.filename}
                        className="hub-thumb-img"
                      />
                    ))}
                  </div>
                )}

                {msg.tools && msg.tools.length > 0 && (
                  <div className="hub-tools-wrap">
                    {msg.tools.map((t) => (
                      <details key={t.callId} className="hub-tool-details">
                        <summary>
                          <span
                            className={`pill ${
                              t.status === "done"
                                ? "ok"
                                : t.status === "error"
                                  ? "err"
                                  : "warn"
                            }`}
                          >
                            {t.status === "running"
                              ? "⏳"
                              : t.status === "done"
                                ? "✓"
                                : "⚠️"}{" "}
                            {t.summary}
                          </span>
                        </summary>
                        {t.output && <div className="hub-tool-output">{t.output}</div>}
                      </details>
                    ))}
                  </div>
                )}

                {msg.content ? (
                  <MessageContent content={msg.content} />
                ) : (
                  msg.role === "assistant" &&
                  streaming && <span className="hub-muted-note">{liveStatusText || "Escribiendo..."}</span>
                )}
              </article>
            ))
          )}

          {pendingApproval && (
            <div className="adr002-banner" role="region" aria-label="Confirmación requerida">
              <strong>JARVIS pide tu confirmación</strong>
              <span>{pendingApproval.summary_es}</span>
              <div className="row">
                <button
                  type="button"
                  className="btn-approve"
                  disabled={approvalBusy}
                  onClick={() => void handleResolveInlineApproval("approve")}
                >
                  Aprobar
                </button>
                <button
                  type="button"
                  className="btn-reject"
                  disabled={approvalBusy}
                  onClick={() => void handleResolveInlineApproval("reject")}
                >
                  Rechazar
                </button>
              </div>
            </div>
          )}

          {streaming && liveStatusText && (
            <div className="hub-status-pill">⚡ {liveStatusText}</div>
          )}
          <div ref={messagesEndRef} />
        </div>

        {/* Barra de entrada */}
        <form
          className="hub-composer"
          onSubmit={(e) => {
            e.preventDefault();
            void sendMessage();
          }}
        >
          {(pendingImages.length > 0 || uploadNotice) && (
            <div className="hub-pending-strip">
              {pendingImages.map((img, idx) => (
                <span key={idx} className="pill ok">
                  🖼️ {img.filename}
                  <button
                    type="button"
                    className="btn-ghost-sm"
                    onClick={() => setPendingImages((prev) => prev.filter((_, i) => i !== idx))}
                  >
                    ✕
                  </button>
                </span>
              ))}
              {uploadNotice && (
                <span className="pill ok">
                  📄 {uploadNotice}
                  <button type="button" className="btn-ghost-sm" onClick={() => setUploadNotice(null)}>
                    ✕
                  </button>
                </span>
              )}
            </div>
          )}

          <div className="hub-composer-row">
            <input
              ref={fileInputRef}
              type="file"
              multiple
              accept=".png,.jpg,.jpeg,.webp,.pdf,.md,.txt,.py,.ts,.tsx,.js,.json,.csv,.yaml,.yml"
              style={{ display: "none" }}
              onChange={(e) => {
                if (e.target.files?.length) {
                  void handleFilesSelected(e.target.files);
                  e.target.value = "";
                }
              }}
            />
            <button
              type="button"
              className="btn-secondary hub-icon-btn"
              title="Adjuntar imagen o documento"
              onClick={() => fileInputRef.current?.click()}
            >
              📎
            </button>

            <textarea
              ref={textareaRef}
              rows={1}
              placeholder="Escribe o arrastra un archivo aquí..."
              value={composerText}
              onChange={(e) => setComposerText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  void sendMessage();
                }
              }}
              className="hub-textarea"
            />

            <select
              aria-label="Modo de micrófono"
              value={voiceMode}
              onChange={(e) => onVoiceModeChange(e.target.value === "offline_pc" ? "offline_pc" : "browser")}
              className="hub-voice-select"
              title="Elige entre voz rápida del navegador o voz offline local"
            >
              <option value="browser">Voz Rápida</option>
              <option value="offline_pc">Voz Offline PC</option>
            </select>

            <button
              type="button"
              className={recordingOffline ? "btn-reject hub-icon-btn" : "btn-secondary hub-icon-btn"}
              title={
                voiceMode === "offline_pc"
                  ? recordingOffline
                    ? "Detener y enviar audio"
                    : "Grabar voz offline PC"
                  : "Abrir controles de voz rápida y doble aplauso"
              }
              onClick={() => {
                if (voiceMode === "offline_pc") {
                  void toggleOfflineRecording();
                } else {
                  onDoubleClap();
                }
              }}
            >
              {recordingOffline ? "⏹️" : "🎤"}
            </button>

            <button
              type="submit"
              className="btn-primary"
              disabled={streaming || (!composerText.trim() && pendingImages.length === 0)}
            >
              {streaming ? "..." : "Enviar"}
            </button>
          </div>
        </form>
      </section>
    </div>
  );
}
