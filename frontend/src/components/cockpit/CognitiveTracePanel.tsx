"use client";

import React, { useState } from "react";
import { CognitiveRouteName, DeliberationPhaseRecord } from "@/lib/jarvisApi";

export interface CognitiveTraceMetrics {
  routeName: CognitiveRouteName;
  model: string;
  routedLocal: boolean;
  degradedModel: boolean;
  ttftMs: number;
  tokensPerSec: number;
  totalLatencyMs: number;
  availabilityState: string;
  complexityScore?: number;
}

interface CognitiveTracePanelProps {
  metrics: CognitiveTraceMetrics | null;
  phases: DeliberationPhaseRecord[];
  streamText: string;
  streaming: boolean;
  streamError: string | null;
  prompt: string;
  selectedRoute: CognitiveRouteName;
  privacyScope: "LOCAL_ONLY" | "PRIVATE" | "WORKSPACE";
  onPromptChange: (value: string) => void;
  onSelectedRouteChange: (route: CognitiveRouteName) => void;
  onPrivacyScopeChange: (scope: "LOCAL_ONLY" | "PRIVATE" | "WORKSPACE") => void;
  onSendPrompt: () => void;
  onAbortStream: () => void;
}

export function CognitiveTracePanel({
  metrics,
  phases,
  streamText,
  streaming,
  streamError,
  prompt,
  selectedRoute,
  privacyScope,
  onPromptChange,
  onSelectedRouteChange,
  onPrivacyScopeChange,
  onSendPrompt,
  onAbortStream,
}: CognitiveTracePanelProps) {
  const [timelineExpanded, setTimelineExpanded] = useState<boolean>(true);

  return (
    <section className="cockpit-card" aria-label="Traza Cognitiva y Streaming SSE">
      <div className="cockpit-card-header">
        <h2>1. Conversación y Traza Cognitiva</h2>
        <div className="row">
          {metrics && (
            <>
              <span className="cockpit-chip cockpit-chip-fact">
                {metrics.routeName}
              </span>
              <span className="cockpit-chip cockpit-chip-ok">
                {metrics.routedLocal ? "LOCAL" : "REMOTE"} · {metrics.model}
              </span>
              {metrics.degradedModel && (
                <span className="cockpit-chip cockpit-chip-proposal">DEGRADED MODEL</span>
              )}
            </>
          )}
        </div>
      </div>

      <form
        className="field"
        onSubmit={(e) => {
          e.preventDefault();
          if (!streaming && prompt.trim()) {
            onSendPrompt();
          }
        }}
      >
        <div className="row">
          <label htmlFor="cockpit-route-select" className="cockpit-label">
            Ruta Cognitiva
          </label>
          <select
            id="cockpit-route-select"
            value={selectedRoute}
            onChange={(e) => onSelectedRouteChange(e.target.value as CognitiveRouteName)}
            disabled={streaming}
          >
            <option value="FAST_DIRECT">FAST_DIRECT (Baja Latencia)</option>
            <option value="DELIBERATIVE_7_PHASE">DELIBERATIVE_7_PHASE (Razonamiento 7 Fases)</option>
          </select>

          <label htmlFor="cockpit-privacy-select" className="cockpit-label">
            Privacidad
          </label>
          <select
            id="cockpit-privacy-select"
            value={privacyScope}
            onChange={(e) =>
              onPrivacyScopeChange(e.target.value as "LOCAL_ONLY" | "PRIVATE" | "WORKSPACE")
            }
            disabled={streaming}
          >
            <option value="LOCAL_ONLY">LOCAL_ONLY (Fail-Closed Loopback)</option>
            <option value="PRIVATE">PRIVATE</option>
            <option value="WORKSPACE">WORKSPACE</option>
          </select>
        </div>

        <div className="row">
          <input
            id="cockpit-prompt-input"
            aria-label="Consulta al IntelligenceGateway"
            placeholder="Envía una consulta vía /v1/intelligence/chat/stream..."
            value={prompt}
            onChange={(e) => onPromptChange(e.target.value)}
            disabled={streaming}
            style={{ flex: 1, minWidth: "240px" }}
          />
          <button type="submit" className="cockpit-btn-primary" disabled={streaming || !prompt.trim()}>
            {streaming ? "Transmitiendo SSE..." : "Enviar SSE"}
          </button>
          {streaming && (
            <button type="button" className="cockpit-btn-reject" onClick={onAbortStream}>
              Abortar Stream
            </button>
          )}
        </div>
      </form>

      {streamError && (
        <div className="cockpit-alert-err" role="alert">
          <strong>Error SSE / Runtime:</strong> {streamError}
        </div>
      )}

      {metrics && (
        <div className="cockpit-metrics-row" aria-label="Métricas de inferencia local">
          <div className="cockpit-metric">
            <span className="cockpit-metric-label">TTFT</span>
            <strong className="mono">{metrics.ttftMs.toFixed(1)} ms</strong>
          </div>
          <div className="cockpit-metric">
            <span className="cockpit-metric-label">Throughput</span>
            <strong className="mono">{metrics.tokensPerSec.toFixed(2)} tok/s</strong>
          </div>
          <div className="cockpit-metric">
            <span className="cockpit-metric-label">Latencia E2E</span>
            <strong className="mono">{metrics.totalLatencyMs.toFixed(1)} ms</strong>
          </div>
          <div className="cockpit-metric">
            <span className="cockpit-metric-label">Estado Runtime</span>
            <strong className="mono">{metrics.availabilityState}</strong>
          </div>
        </div>
      )}

      <div className="cockpit-stream-box" role="region" aria-label="Salida SSE en vivo">
        <div className="cockpit-stream-header">
          <span className="cockpit-muted">Salida SSE (/v1/intelligence/chat/stream)</span>
          <span className="mono cockpit-muted">{streaming ? "LIVE" : "IDLE"}</span>
        </div>
        <pre className="cockpit-stream-output">
          {streamText || "Sin salida todavía. Envía una consulta para inspeccionar el streaming SSE y la traza."}
        </pre>
      </div>

      {phases.length > 0 && (
        <div className="cockpit-phases-wrap">
          <button
            type="button"
            className="btn-secondary btn-sm"
            aria-expanded={timelineExpanded}
            onClick={() => setTimelineExpanded((v) => !v)}
          >
            {timelineExpanded ? "Ocultar" : "Mostrar"} Línea de Tiempo ({phases.length} fases deliberativas)
          </button>

          {timelineExpanded && (
            <ol className="cockpit-phase-list" aria-label="Timeline de 7 fases deliberativas">
              {phases.map((phase) => (
                <li key={phase.phase_number} className="cockpit-phase-item">
                  <div className="cockpit-phase-head">
                    <strong>
                      Fase {phase.phase_number}: {phase.phase_name}
                    </strong>
                    <div className="row">
                      <span className={phase.passed ? "cockpit-chip cockpit-chip-ok" : "cockpit-chip cockpit-chip-err"}>
                        {phase.passed ? "PASSED" : "FAILED"}
                      </span>
                      <span className="mono cockpit-muted">{phase.duration_ms.toFixed(1)} ms</span>
                    </div>
                  </div>
                  <p className="cockpit-phase-summary">{phase.summary}</p>
                </li>
              ))}
            </ol>
          )}
        </div>
      )}
    </section>
  );
}
