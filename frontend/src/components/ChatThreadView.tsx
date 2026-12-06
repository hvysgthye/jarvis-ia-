"use client";

import React, { useMemo, useState } from "react";
import {
  MissionEventFrame,
  MissionSummary,
  SessionSummary,
  SessionTurn,
} from "@/lib/jarvisApi";

interface ChatThreadViewProps {
  workspaceId: string;
  sessionId: string;
  onSelectSession: (nextSessionId: string) => void;
  onNewSession: () => void;
  onDeleteSession: (targetSessionId: string) => Promise<void>;
  sessions: SessionSummary[];
  sessionHistory: SessionTurn[];
  sessionsBusy: boolean;
  missions: MissionSummary[];
  selectedMissionId: string | null;
  onSelectMission: (missionId: string) => void;
  activeMission: MissionSummary | null;
  events: MissionEventFrame[];
  awaitingConfirmation: boolean;
  confirmReason: string;
  onConfirmReasonChange: (val: string) => void;
  onConfirmMission: (missionId: string, approved: boolean) => Promise<void>;
  latestAssistantOutput: string;
  intent: string;
  onIntentChange: (val: string) => void;
  targetCapability: string;
  onTargetCapabilityChange: (val: string) => void;
  skillOptions: string[];
  mcpOptions: string[];
  omnichannelOptions: string[];
  coreOptions: string[];
  busy: boolean;
  onSubmitMission: (e: React.FormEvent) => Promise<void>;
  voiceBar?: React.ReactNode;
}

interface MessageSegment {
  kind: "text" | "code";
  lang?: string;
  content: string;
}

function parseCodeSegments(raw: string): MessageSegment[] {
  const segments: MessageSegment[] = [];
  const fenceRegex = /```([a-zA-Z0-9_+-]*)\r?\n([\s\S]*?)```/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null = fenceRegex.exec(raw);
  while (match !== null) {
    if (match.index > lastIndex) {
      segments.push({ kind: "text", content: raw.slice(lastIndex, match.index) });
    }
    segments.push({
      kind: "code",
      lang: match[1] || "text",
      content: match[2].replace(/\n$/, ""),
    });
    lastIndex = fenceRegex.lastIndex;
    match = fenceRegex.exec(raw);
  }
  if (lastIndex < raw.length) {
    segments.push({ kind: "text", content: raw.slice(lastIndex) });
  }
  return segments;
}

function renderInlineFormatting(text: string): React.ReactNode[] {
  const parts = text.split(/(`[^`]+`|\*\*[^*]+\*\*)/g);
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

function CodeBlock({ lang, code }: { lang: string; code: string }) {
  const [copied, setCopied] = useState(false);

  async function handleCopy() {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      setCopied(false);
    }
  }

  return (
    <div className="code-block">
      <div className="code-block-header">
        <span className="mono">{lang || "code"}</span>
        <button type="button" className="btn-ghost-sm" onClick={() => void handleCopy()}>
          {copied ? "✓ Copiado" : "Copiar"}
        </button>
      </div>
      <pre>
        <code>{code}</code>
      </pre>
    </div>
  );
}

function FormattedContent({ content }: { content: string }) {
  const segments = useMemo(() => parseCodeSegments(content), [content]);
  return (
    <div className="bubble-body">
      {segments.map((seg, idx) =>
        seg.kind === "code" ? (
          <CodeBlock key={idx} lang={seg.lang || "text"} code={seg.content} />
        ) : (
          <div key={idx} className="bubble-text">
            {renderInlineFormatting(seg.content)}
          </div>
        )
      )}
    </div>
  );
}

function statusPillClass(status: string): string {
  const s = status.toUpperCase();
  if (s === "COMPLETED" || s === "READY" || s === "OK") return "pill ok";
  if (s === "AWAITING_CONFIRMATION" || s === "IN_PROGRESS" || s === "PENDING" || s === "ACCEPTED") {
    return "pill warn";
  }
  return "pill err";
}

export function ChatThreadView({
  workspaceId,
  sessionId,
  onSelectSession,
  onNewSession,
  onDeleteSession,
  sessions,
  sessionHistory,
  sessionsBusy,
  missions,
  selectedMissionId,
  onSelectMission,
  activeMission,
  events,
  awaitingConfirmation,
  confirmReason,
  onConfirmReasonChange,
  onConfirmMission,
  latestAssistantOutput,
  intent,
  onIntentChange,
  targetCapability,
  onTargetCapabilityChange,
  skillOptions,
  mcpOptions,
  omnichannelOptions,
  coreOptions,
  busy,
  onSubmitMission,
  voiceBar,
}: ChatThreadViewProps) {
  const [sidebarTab, setSidebarTab] = useState<"sessions" | "missions">("sessions");
  const [timelineOpen, setTimelineOpen] = useState<boolean>(false);

  const displayTurns = useMemo(() => {
    const turns = [...sessionHistory];
    const activeIntent = activeMission?.intent?.trim();
    if (activeIntent) {
      const alreadyHasIntent = turns.some(
        (t) => t.role.toLowerCase() === "user" && t.content.trim() === activeIntent
      );
      if (!alreadyHasIntent) {
        turns.push({ role: "user", content: activeIntent, timestamp: activeMission?.updated_at });
      }
    }
    if (latestAssistantOutput) {
      const lastTurn = turns[turns.length - 1];
      const alreadyHasReply =
        lastTurn &&
        lastTurn.role.toLowerCase() !== "user" &&
        lastTurn.content.trim() === latestAssistantOutput.trim();
      if (!alreadyHasReply) {
        turns.push({ role: "assistant", content: latestAssistantOutput, timestamp: activeMission?.updated_at });
      }
    }
    return turns;
  }, [sessionHistory, activeMission, latestAssistantOutput]);

  function handleComposerKeyDown(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      if (!busy && intent.trim()) {
        e.currentTarget.form?.requestSubmit();
      }
    }
  }

  return (
    <div className="chat-layout">
      <aside className="card chat-sidebar">
        <div className="mission-meta">
          <h2>Conversaciones &amp; Misiones</h2>
          <button type="button" className="btn-primary btn-sm" onClick={onNewSession}>
            + Nueva Conversación
          </button>
        </div>

        <div className="subtab-strip">
          <button
            type="button"
            className={`subtab-btn ${sidebarTab === "sessions" ? "active" : ""}`}
            onClick={() => setSidebarTab("sessions")}
          >
            Sesiones ({sessions.length})
          </button>
          <button
            type="button"
            className={`subtab-btn ${sidebarTab === "missions" ? "active" : ""}`}
            onClick={() => setSidebarTab("missions")}
          >
            Misiones ({missions.length})
          </button>
        </div>

        {sidebarTab === "sessions" ? (
          <div className="mission-list">
            {sessionsBusy && sessions.length === 0 && (
              <p className="mono">Cargando sesiones de {workspaceId}...</p>
            )}
            {!sessionsBusy && sessions.length === 0 && (
              <p className="mono">Sin sesiones persistidas en {workspaceId}. Inicia una conversación.</p>
            )}
            {sessions.map((s) => {
              const isCurrent = s.session_id === sessionId;
              return (
                <div key={s.session_id} className={`mission-item session-row ${isCurrent ? "active" : ""}`}>
                  <button
                    type="button"
                    className="session-select-btn"
                    onClick={() => onSelectSession(s.session_id)}
                  >
                    <div className="mission-meta">
                      <span className="mono">{s.session_id}</span>
                      <span className="pill ok">{s.turn_count} turnos</span>
                    </div>
                    <div className="session-preview">{s.preview || "(sesión vacía)"}</div>
                  </button>
                  <button
                    type="button"
                    className="btn-ghost-sm"
                    title={`Eliminar sesión ${s.session_id}`}
                    onClick={() => void onDeleteSession(s.session_id)}
                  >
                    🗑️
                  </button>
                </div>
              );
            })}
          </div>
        ) : (
          <div className="mission-list">
            {missions.length === 0 ? (
              <p className="mono">Sin misiones registradas en {workspaceId}.</p>
            ) : (
              missions.map((m) => {
                const outputPreview = m.last_output?.trim();
                return (
                  <button
                    key={m.mission_id}
                    type="button"
                    onClick={() => onSelectMission(m.mission_id)}
                    className={`mission-item ${selectedMissionId === m.mission_id ? "active" : ""}`}
                  >
                    <div className="mission-meta">
                      <span className="mono">{m.mission_id.slice(0, 18)}</span>
                      <span className={statusPillClass(m.status)}>{m.status}</span>
                    </div>
                    <div>{m.intent || "(sin intención textual)"}</div>
                    {outputPreview && (
                      <div className="mono" style={{ color: "var(--muted)", fontSize: "0.75rem" }}>
                        {outputPreview.length > 90 ? `${outputPreview.slice(0, 90)}...` : outputPreview}
                      </div>
                    )}
                  </button>
                );
              })
            )}
          </div>
        )}
      </aside>

      <section className="card chat-main">
        <div className="mission-meta">
          <h2>Sesión Activa // {sessionId}</h2>
          <div className="row">
            {selectedMissionId && <span className="mono">Stream: {selectedMissionId.slice(0, 20)}</span>}
            {activeMission?.status && (
              <span className={statusPillClass(activeMission.status)}>{activeMission.status}</span>
            )}
          </div>
        </div>

        {voiceBar}

        <div className="chat-thread" aria-label="Hilo de conversación multi-turno">
          {displayTurns.length === 0 ? (
            <div className="chat-empty mono">
              Escribe un objetivo abajo o usa el micrófono para iniciar una conversación multi-turno con JARVIS.
            </div>
          ) : (
            displayTurns.map((turn, idx) => {
              const isUser = turn.role.toLowerCase() === "user";
              return (
                <div
                  key={`${turn.role}-${idx}`}
                  className={`chat-bubble ${isUser ? "chat-bubble-user" : "chat-bubble-assistant"}`}
                >
                  <div className="chat-bubble-header">
                    <strong>{isUser ? "Operador" : "JARVIS IA"}</strong>
                    {turn.timestamp ? (
                      <span className="mono">{new Date(turn.timestamp * 1000).toLocaleTimeString()}</span>
                    ) : null}
                  </div>
                  <FormattedContent content={turn.content} />
                </div>
              );
            })
          )}
        </div>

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
              onChange={(e) => onConfirmReasonChange(e.target.value)}
            />
            <div className="row">
              <button
                type="button"
                className="btn-approve"
                disabled={busy}
                onClick={() => void onConfirmMission(selectedMissionId, true)}
              >
                Aprobar Ejecución
              </button>
              <button
                type="button"
                className="btn-reject"
                disabled={busy}
                onClick={() => void onConfirmMission(selectedMissionId, false)}
              >
                Rechazar Misión
              </button>
            </div>
          </div>
        )}

        {selectedMissionId && latestAssistantOutput && (
          <div className="event-card jarvis-response-card" role="region" aria-label="Respuesta de JARVIS">
            <div className="mission-meta">
              <strong>Respuesta de JARVIS</strong>
              {activeMission?.status && (
                <span className={statusPillClass(activeMission.status)}>{activeMission.status}</span>
              )}
            </div>
            <FormattedContent content={latestAssistantOutput} />
          </div>
        )}

        <form onSubmit={(e) => void onSubmitMission(e)} className="field chat-composer">
          <div className="row">
            <label htmlFor="target-capability" className="mono" style={{ fontSize: "0.8rem" }}>
              Capacidad / Skill / MCP:
            </label>
            <select
              id="target-capability"
              value={targetCapability}
              onChange={(e) => onTargetCapabilityChange(e.target.value)}
              style={{ minWidth: "250px" }}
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
            placeholder="Describe el objetivo para JARVIS (Enter envía, Shift+Enter salto de línea)..."
            value={intent}
            onChange={(e) => onIntentChange(e.target.value)}
            onKeyDown={handleComposerKeyDown}
          />
          <div className="row" style={{ justifyContent: "space-between" }}>
            <button type="submit" className="btn-primary" disabled={busy || !intent.trim()}>
              {busy ? "Enviando..." : "Ejecutar Misión"}
            </button>
            <button
              type="button"
              className="btn-secondary"
              onClick={() => setTimelineOpen((v) => !v)}
            >
              {timelineOpen
                ? `Ocultar Timeline WS (${events.length})`
                : `Timeline WebSocket en Vivo (${events.length})`}
            </button>
          </div>
        </form>

        {timelineOpen && (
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
        )}
      </section>
    </div>
  );
}
