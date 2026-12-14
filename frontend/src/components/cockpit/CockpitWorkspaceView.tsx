"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  CockpitApprovalAuditRecord,
  CockpitApprovalItem,
  CognitiveRouteName,
  deleteRagDocument,
  DeletionAuditReportItem,
  DeliberationPhaseRecord,
  EpistemicClaimBlock,
  fetchIntelligenceApprovals,
  fetchIntelligenceBudgets,
  fetchIntelligenceDeletions,
  fetchToolTraces,
  fetchVoiceStatus,
  ingestRagDocument,
  IntelligenceBudgetItem,
  JarvisConnectionConfig,
  RAGDocumentIngestResponse,
  RAGSourceResolutionResponse,
  resolveIntelligenceApproval,
  resolveRagSource,
  streamIntelligenceChat,
  ToolExecutionTraceItem,
  triggerVoiceBargeIn,
  VoiceStatusResponse,
} from "@/lib/jarvisApi";
import { CognitiveTraceMetrics, CognitiveTracePanel } from "./CognitiveTracePanel";
import { DeletionAuditDrawer } from "./DeletionAuditDrawer";
import { EpistemicInspector } from "./EpistemicInspector";
import { HumanApprovalInbox } from "./HumanApprovalInbox";
import { MissionBudgetBar } from "./MissionBudgetBar";

interface CockpitWorkspaceViewProps {
  config: JarvisConnectionConfig;
}

function parseServerPhases(raw: unknown): DeliberationPhaseRecord[] {
  if (!Array.isArray(raw)) return [];
  const parsed: DeliberationPhaseRecord[] = [];
  for (let i = 0; i < raw.length; i += 1) {
    const item = raw[i];
    if (!item || typeof item !== "object") continue;
    const rec = item as Record<string, unknown>;
    parsed.push({
      phase_number: Number(rec.phase_number ?? i + 1),
      phase_name: String(rec.phase_name ?? `PHASE_${i + 1}`),
      summary: String(rec.summary ?? ""),
      passed: Boolean(rec.passed ?? true),
      duration_ms: Number(rec.duration_ms ?? 0),
    });
  }
  return parsed;
}

function parseServerClaims(raw: unknown): EpistemicClaimBlock[] {
  if (!Array.isArray(raw)) return [];
  const validTypes = new Set(["FACT", "INFERENCE", "PROPOSAL", "CHALLENGE"]);
  const out: EpistemicClaimBlock[] = [];
  for (let i = 0; i < raw.length; i += 1) {
    const item = raw[i];
    if (!item || typeof item !== "object") continue;
    const rec = item as Record<string, unknown>;
    const ctype = String(rec.claim_type ?? "").toUpperCase();
    if (!validTypes.has(ctype)) continue;
    out.push({
      id: String(rec.id ?? `srv_claim_${Date.now().toString(36)}_${i}`),
      claim_type: ctype as EpistemicClaimBlock["claim_type"],
      statement: String(rec.statement ?? ""),
      source_id: typeof rec.source_id === "string" ? rec.source_id : null,
      confidence: typeof rec.confidence === "number" ? rec.confidence : undefined,
      status: typeof rec.status === "string" ? rec.status : undefined,
    });
  }
  return out;
}

export function CockpitWorkspaceView({ config }: CockpitWorkspaceViewProps) {
  const [prompt, setPrompt] = useState<string>("");
  const [selectedRoute, setSelectedRoute] = useState<CognitiveRouteName>("DELIBERATIVE_7_PHASE");
  const [privacyScope, setPrivacyScope] = useState<"LOCAL_ONLY" | "PRIVATE" | "WORKSPACE">("LOCAL_ONLY");
  const [streaming, setStreaming] = useState<boolean>(false);
  const [streamText, setStreamText] = useState<string>("");
  const [streamError, setStreamError] = useState<string | null>(null);
  const [metrics, setMetrics] = useState<CognitiveTraceMetrics | null>(null);
  const [phases, setPhases] = useState<DeliberationPhaseRecord[]>([]);
  const [claims, setClaims] = useState<EpistemicClaimBlock[]>([]);

  const [budgets, setBudgets] = useState<IntelligenceBudgetItem[]>([]);
  const [budgetsLoading, setBudgetsLoading] = useState<boolean>(false);
  const [approvals, setApprovals] = useState<CockpitApprovalItem[]>([]);
  const [auditLog, setAuditLog] = useState<CockpitApprovalAuditRecord[]>([]);
  const [busyActionId, setBusyActionId] = useState<string | null>(null);
  const [deletions, setDeletions] = useState<DeletionAuditReportItem[]>([]);
  const [deletionsLoading, setDeletionsLoading] = useState<boolean>(false);
  const [panelError, setPanelError] = useState<string | null>(null);

  // Fase 14 — RAG Local (ADR-029), Trazas de Herramientas (ADR-031) y Voz Local (ADR-028)
  const [ragPath, setRagPath] = useState<string>("docs/nota_operativa.md");
  const [ragContent, setRagContent] = useState<string>("");
  const [ragFormat, setRagFormat] = useState<"markdown" | "code">("markdown");
  const [ragBusy, setRagBusy] = useState<boolean>(false);
  const [ragDocs, setRagDocs] = useState<RAGDocumentIngestResponse[]>([]);
  const [sourceLookupId, setSourceLookupId] = useState<string>("");
  const [resolvedSource, setResolvedSource] = useState<RAGSourceResolutionResponse | null>(null);
  const [ragNotice, setRagNotice] = useState<string | null>(null);

  const [toolTraces, setToolTraces] = useState<ToolExecutionTraceItem[]>([]);
  const [toolTracesLoading, setToolTracesLoading] = useState<boolean>(false);

  const [voiceStatus, setVoiceStatus] = useState<VoiceStatusResponse | null>(null);
  const [voiceLoading, setVoiceLoading] = useState<boolean>(false);
  const [voiceNotice, setVoiceNotice] = useState<string | null>(null);

  const abortRef = useRef<AbortController | null>(null);

  // Abort active SSE stream cleanly on component unmount
  useEffect(() => {
    return () => {
      abortRef.current?.abort();
      abortRef.current = null;
    };
  }, []);

  const refreshBudgets = useCallback(async () => {
    setBudgetsLoading(true);
    try {
      const res = await fetchIntelligenceBudgets(config);
      setBudgets(res.budgets);
      setPanelError(null);
    } catch (err) {
      setPanelError(err instanceof Error ? err.message : "Error cargando presupuesto");
    } finally {
      setBudgetsLoading(false);
    }
  }, [config]);

  const refreshApprovals = useCallback(async () => {
    try {
      const res = await fetchIntelligenceApprovals(config, true);
      setApprovals(res.approvals);
      setAuditLog(res.audit_log);
      setPanelError(null);
    } catch (err) {
      setPanelError(err instanceof Error ? err.message : "Error cargando aprobaciones ADR-002");
    }
  }, [config]);

  const refreshDeletions = useCallback(async () => {
    setDeletionsLoading(true);
    try {
      const res = await fetchIntelligenceDeletions(config);
      setDeletions(res.deletions);
      setPanelError(null);
    } catch (err) {
      setPanelError(err instanceof Error ? err.message : "Error cargando auditoría de borrado");
    } finally {
      setDeletionsLoading(false);
    }
  }, [config]);

  const refreshToolTraces = useCallback(async () => {
    setToolTracesLoading(true);
    try {
      const res = await fetchToolTraces(config, undefined, 40);
      setToolTraces(res.traces);
    } catch (err) {
      setPanelError(err instanceof Error ? err.message : "Error cargando trazas de herramientas");
    } finally {
      setToolTracesLoading(false);
    }
  }, [config]);

  const refreshVoiceStatus = useCallback(async () => {
    setVoiceLoading(true);
    try {
      const res = await fetchVoiceStatus(config);
      setVoiceStatus(res);
    } catch (err) {
      setVoiceNotice(err instanceof Error ? err.message : "Error consultando pipeline de voz");
    } finally {
      setVoiceLoading(false);
    }
  }, [config]);

  useEffect(() => {
    const t = window.setTimeout(() => {
      void refreshBudgets();
      void refreshApprovals();
      void refreshDeletions();
      void refreshToolTraces();
      void refreshVoiceStatus();
    }, 0);
    return () => window.clearTimeout(t);
  }, [refreshBudgets, refreshApprovals, refreshDeletions, refreshToolTraces, refreshVoiceStatus]);

  const handleSendPrompt = useCallback(async () => {
    const clean = prompt.trim();
    if (!clean) return;
    if (abortRef.current) {
      abortRef.current.abort();
    }
    const ctrl = new AbortController();
    abortRef.current = ctrl;

    setStreaming(true);
    setStreamText("");
    setStreamError(null);
    setPhases([]);

    try {
      await streamIntelligenceChat(
        config,
        {
          messages: [{ role: "user", content: clean }],
          privacy_scope: privacyScope,
          route_name: selectedRoute,
        },
        (ev) => {
          if (ev.event === "meta") {
            setMetrics({
              routeName: String(ev.data.route_name || selectedRoute) as CognitiveRouteName,
              model: String(ev.data.model || "local-model"),
              routedLocal: Boolean(ev.data.routed_local ?? true),
              degradedModel: Boolean(ev.data.degraded_model ?? false),
              ttftMs: 0,
              tokensPerSec: 0,
              totalLatencyMs: 0,
              availabilityState: String(ev.data.availability_state || "PASS"),
            });
            const srvPhases = parseServerPhases(ev.data.phases);
            if (srvPhases.length > 0) {
              setPhases(srvPhases);
            }
          } else if (ev.event === "delta") {
            const chunk = String(ev.data.text || "");
            setStreamText((prev) => prev + chunk);
            const ttft = Number(ev.data.ttft_ms || 0);
            if (ttft > 0) {
              setMetrics((prev) => (prev ? { ...prev, ttftMs: ttft } : prev));
            }
          } else if (ev.event === "done") {
            setMetrics((prev) => ({
              routeName: prev?.routeName ?? selectedRoute,
              model: String(ev.data.model || prev?.model || "local-model"),
              routedLocal: Boolean(ev.data.routed_local ?? prev?.routedLocal ?? true),
              degradedModel: Boolean(ev.data.degraded_model ?? prev?.degradedModel ?? false),
              ttftMs: Number(ev.data.ttft_ms ?? prev?.ttftMs ?? 0),
              tokensPerSec: Number(ev.data.tokens_per_s ?? 0),
              totalLatencyMs: Number(ev.data.total_latency_ms ?? 0),
              availabilityState: String(ev.data.availability_state || "PASS"),
            }));
            const srvPhases = parseServerPhases(ev.data.phases);
            if (srvPhases.length > 0) {
              setPhases(srvPhases);
            }
            const srvClaims = parseServerClaims(ev.data.claims);
            if (srvClaims.length > 0) {
              setClaims((prev) => [...srvClaims, ...prev].slice(0, 12));
            }
            const citedIds = Array.isArray(ev.data.source_ids)
              ? ev.data.source_ids.map((s) => String(s)).filter(Boolean)
              : [];
            if (citedIds.length > 0) {
              setClaims((prev) => [
                ...citedIds.map((sid, idx) => ({
                  id: `cite_${Date.now().toString(36)}_${idx}`,
                  claim_type: "FACT" as const,
                  statement: `Cita RAG verificada del turno SSE (${String(ev.data.model || "local")}).`,
                  source_id: sid,
                })),
                ...prev,
              ].slice(0, 12));
            }
            void refreshToolTraces();
            void refreshBudgets();
          } else if (ev.event === "error") {
            setStreamError(String(ev.data.detail || ev.data.reason_code || "Error en stream SSE"));
          }
        },
        ctrl.signal
      );
      setPrompt("");
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        setStreamError(err instanceof Error ? err.message : "Fallo en /v1/intelligence/chat/stream");
      }
    } finally {
      setStreaming(false);
      abortRef.current = null;
    }
  }, [config, privacyScope, prompt, selectedRoute, refreshToolTraces, refreshBudgets]);

  const handleAbortStream = useCallback(() => {
    abortRef.current?.abort();
  }, []);

  const handleResolveApproval = useCallback(
    async (actionId: string, approved: boolean, reason: string) => {
      setBusyActionId(actionId);
      setPanelError(null);
      try {
        await resolveIntelligenceApproval(config, actionId, approved, reason);
        await refreshApprovals();
      } catch (err) {
        setPanelError(err instanceof Error ? err.message : "Error resolviendo aprobación ADR-002");
      } finally {
        setBusyActionId(null);
      }
    },
    [config, refreshApprovals]
  );

  const handleIngestRag = useCallback(
    async (e: React.FormEvent) => {
      e.preventDefault();
      if (!ragPath.trim() || !ragContent.trim()) return;
      setRagBusy(true);
      setRagNotice(null);
      try {
        const ingested = await ingestRagDocument(config, {
          relative_path: ragPath,
          content: ragContent,
          doc_format: ragFormat,
          privacy_classification: privacyScope,
        });
        setRagDocs((prev) => [ingested, ...prev.filter((d) => d.document_id !== ingested.document_id)]);
        setRagContent("");
        if (ingested.source_ids.length > 0) {
          setSourceLookupId(ingested.source_ids[0]);
        }
        setRagNotice(
          `Documento ingestado (${ingested.chunk_count} chunks, ${ingested.source_ids.length} citas ADR-029).`
        );
      } catch (err) {
        setRagNotice(err instanceof Error ? err.message : "Error ingestando documento RAG");
      } finally {
        setRagBusy(false);
      }
    },
    [config, ragPath, ragContent, ragFormat, privacyScope]
  );

  const handleVerifySource = useCallback(
    async (sid: string) => {
      const clean = sid.trim();
      if (!clean) return;
      setRagBusy(true);
      setRagNotice(null);
      try {
        const res = await resolveRagSource(config, clean);
        setResolvedSource(res);
        setClaims((prev) => {
          const exists = prev.some((c) => c.source_id === res.source_id);
          if (exists) return prev;
          return [
            {
              id: `rag_verified_${Date.now().toString(36)}`,
              claim_type: "FACT" as const,
              statement: `[${res.relative_path}] ${res.excerpt.slice(0, 220)}`,
              source_id: res.source_id,
            },
            ...prev,
          ].slice(0, 12);
        });
        setRagNotice(`Cita ADR-029 verificada: ${res.relative_path}`);
      } catch (err) {
        setResolvedSource(null);
        setRagNotice(err instanceof Error ? err.message : "No se pudo verificar el source_id");
      } finally {
        setRagBusy(false);
      }
    },
    [config]
  );

  const handleDeleteRagDoc = useCallback(
    async (docId: string) => {
      setRagBusy(true);
      setRagNotice(null);
      try {
        const res = await deleteRagDocument(config, docId);
        setRagDocs((prev) => prev.filter((d) => d.document_id !== docId));
        setResolvedSource((prev) => (prev?.document_id === docId ? null : prev));
        setRagNotice(
          `Documento ${res.document_id} purgado (ADR-016 verified_clean=${String(res.verified_clean)}, epoch=${res.tombstone_epoch}).`
        );
        await refreshDeletions();
      } catch (err) {
        setRagNotice(err instanceof Error ? err.message : "Error eliminando documento RAG (requiere permiso approve)");
      } finally {
        setRagBusy(false);
      }
    },
    [config, refreshDeletions]
  );

  const activeVoiceTurnId = voiceStatus?.active_turn_id || undefined;
  const handleVoiceBargeIn = useCallback(async () => {
    setVoiceLoading(true);
    setVoiceNotice(null);
    try {
      const res = await triggerVoiceBargeIn(config, activeVoiceTurnId);
      setVoiceNotice(
        `Barge-in ejecutado: ${res.cancelled_turns} turno(s) cancelado(s) en ${res.barge_in_stop_ms.toFixed(1)} ms.`
      );
      await refreshVoiceStatus();
    } catch (err) {
      setVoiceNotice(err instanceof Error ? err.message : "Error enviando barge-in");
    } finally {
      setVoiceLoading(false);
    }
  }, [config, activeVoiceTurnId, refreshVoiceStatus]);

  return (
    <div className="cockpit-grid" aria-label="Cockpit Visual Oscuro de JARVIS Modular">
      {panelError && (
        <div className="cockpit-alert-err cockpit-wide" role="alert">
          <strong>Política Backend (/v1/intelligence/*):</strong> {panelError}
        </div>
      )}

      <div className="cockpit-wide">
        <CognitiveTracePanel
          metrics={metrics}
          phases={phases}
          streamText={streamText}
          streaming={streaming}
          streamError={streamError}
          prompt={prompt}
          selectedRoute={selectedRoute}
          privacyScope={privacyScope}
          onPromptChange={setPrompt}
          onSelectedRouteChange={setSelectedRoute}
          onPrivacyScopeChange={setPrivacyScope}
          onSendPrompt={() => void handleSendPrompt()}
          onAbortStream={handleAbortStream}
        />
      </div>

      <EpistemicInspector claims={claims} />

      <MissionBudgetBar
        budgets={budgets}
        loading={budgetsLoading}
        onRefresh={() => void refreshBudgets()}
      />

      {/* Fase 14.2: Documentos RAG & Resolución de Citas ADR-029 */}
      <section className="cockpit-card cockpit-wide" aria-label="Documentos RAG y Citas ADR-029">
        <div className="cockpit-card-header">
          <h2>5. Documentos RAG &amp; Citas Verificables (ADR-029)</h2>
          <span className="cockpit-muted mono">{ragDocs.length} ingestados en sesión</span>
        </div>

        <form onSubmit={(e) => void handleIngestRag(e)} className="field">
          <div className="row">
            <input
              aria-label="Ruta relativa del documento RAG"
              placeholder="docs/manual.md"
              value={ragPath}
              onChange={(e) => setRagPath(e.target.value)}
              style={{ minWidth: "220px" }}
            />
            <select
              aria-label="Formato de documento RAG"
              value={ragFormat}
              onChange={(e) => setRagFormat(e.target.value as "markdown" | "code")}
            >
              <option value="markdown">Markdown</option>
              <option value="code">Código</option>
            </select>
            <button type="submit" className="cockpit-btn-primary" disabled={ragBusy || !ragPath.trim() || !ragContent.trim()}>
              {ragBusy ? "Ingestando..." : "Ingestar Documento"}
            </button>
          </div>
          <textarea
            aria-label="Contenido del documento RAG"
            rows={3}
            placeholder="Pega contenido Markdown o código para indexar en LocalRAGStore..."
            value={ragContent}
            onChange={(e) => setRagContent(e.target.value)}
          />
        </form>

        <div className="row" style={{ marginTop: "0.5rem" }}>
          <input
            aria-label="Source ID ADR-029 a verificar"
            placeholder="Verificar source_id (GET /v1/intelligence/sources/{id})"
            value={sourceLookupId}
            onChange={(e) => setSourceLookupId(e.target.value)}
            style={{ flex: 1, minWidth: "240px" }}
          />
          <button
            type="button"
            className="btn-secondary btn-sm"
            disabled={ragBusy || !sourceLookupId.trim()}
            onClick={() => void handleVerifySource(sourceLookupId)}
          >
            Verificar source_id
          </button>
        </div>

        {ragNotice && <p className="mono cockpit-muted">{ragNotice}</p>}

        {resolvedSource && (
          <div className="event-card" style={{ marginTop: "0.5rem" }}>
            <div className="mission-meta">
              <strong>Fuente Verificada: {resolvedSource.relative_path}</strong>
              <span className="cockpit-chip cockpit-chip-ok">ADR-029 VALID</span>
            </div>
            <div className="mono" style={{ fontSize: "0.78rem" }}>
              source_id: {resolvedSource.source_id} · doc: {resolvedSource.document_id}
              {resolvedSource.line_start ? ` · L${resolvedSource.line_start}-L${resolvedSource.line_end}` : ""}
            </div>
            <pre style={{ marginTop: "0.35rem", whiteSpace: "pre-wrap" }}>{resolvedSource.excerpt}</pre>
          </div>
        )}

        {ragDocs.length > 0 && (
          <div className="mission-list" style={{ marginTop: "0.5rem" }}>
            {ragDocs.map((doc) => (
              <div key={doc.document_id} className="event-card">
                <div className="mission-meta">
                  <strong>{doc.relative_path}</strong>
                  <div className="row">
                    <span className="mono">{doc.chunk_count} chunks</span>
                    {doc.source_ids[0] && (
                      <button
                        type="button"
                        className="btn-secondary btn-sm"
                        disabled={ragBusy}
                        onClick={() => void handleVerifySource(doc.source_ids[0])}
                      >
                        Inspeccionar Cita
                      </button>
                    )}
                    <button
                      type="button"
                      className="cockpit-btn-reject btn-sm"
                      disabled={ragBusy}
                      onClick={() => void handleDeleteRagDoc(doc.document_id)}
                    >
                      Purgar ADR-016
                    </button>
                  </div>
                </div>
                <div className="mono" style={{ fontSize: "0.76rem" }}>
                  ID: {doc.document_id} · SHA256: {doc.doc_sha256.slice(0, 16)}… · Scope: {doc.privacy_classification}
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* Fase 14.2: Trazas de Herramientas ADR-031 */}
      <section className="cockpit-card" aria-label="Trazas de Herramientas ADR-031">
        <div className="cockpit-card-header">
          <h2>6. Trazas de Herramientas (ADR-031)</h2>
          <button type="button" className="btn-secondary btn-sm" disabled={toolTracesLoading} onClick={() => void refreshToolTraces()}>
            {toolTracesLoading ? "Cargando..." : "Refrescar"}
          </button>
        </div>

        {toolTraces.length === 0 ? (
          <p className="cockpit-muted">No hay ejecuciones de herramientas registradas para este workspace/usuario.</p>
        ) : (
          <div className="mission-list">
            {toolTraces.slice(0, 12).map((tr) => (
              <div key={tr.tool_call_id} className="event-card">
                <div className="mission-meta">
                  <strong>{tr.tool_name}</strong>
                  <div className="row">
                    <span className="cockpit-chip cockpit-chip-fact">{tr.effect_class}</span>
                    <span className={tr.exit_status === "OK" ? "cockpit-chip cockpit-chip-ok" : "cockpit-chip cockpit-chip-err"}>
                      {tr.sandbox_verdict} / {tr.exit_status}
                    </span>
                  </div>
                </div>
                <div className="mono" style={{ fontSize: "0.75rem" }}>
                  misión: {tr.mission_id} · {tr.duration_ms.toFixed(1)} ms · digest: {tr.args_digest.slice(0, 12)}
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* Fase 14.1: Pipeline Local de Voz Offline ADR-028 */}
      <section className="cockpit-card" aria-label="Estado del Pipeline Local de Voz ADR-028">
        <div className="cockpit-card-header">
          <h2>7. Voz Local Offline (ADR-028)</h2>
          <div className="row">
            <button type="button" className="btn-secondary btn-sm" disabled={voiceLoading} onClick={() => void refreshVoiceStatus()}>
              {voiceLoading ? "Sondeando..." : "Refrescar"}
            </button>
            <button type="button" className="cockpit-btn-reject btn-sm" disabled={voiceLoading} onClick={() => void handleVoiceBargeIn()}>
              Barge-in (Abortar)
            </button>
          </div>
        </div>

        {!voiceStatus ? (
          <p className="cockpit-muted">Consultando /v1/intelligence/voice/status...</p>
        ) : (
          <div className="field">
            <div className="row">
              <span className={voiceStatus.availability === "PASS" ? "cockpit-chip cockpit-chip-ok" : "cockpit-chip cockpit-chip-proposal"}>
                Disponibilidad: {voiceStatus.availability}
              </span>
              <span className="cockpit-chip cockpit-chip-fact">Estado: {voiceStatus.state}</span>
              <span className="cockpit-chip cockpit-chip-ok">
                LOCAL_ONLY: {voiceStatus.local_only_guard_active ? "ACTIVO" : "INACTIVO"}
              </span>
            </div>
            <div className="mono" style={{ fontSize: "0.78rem" }}>
              STT ({voiceStatus.stt.provider_name}): {voiceStatus.stt.status} [{voiceStatus.stt.reason_code}]
            </div>
            <div className="mono" style={{ fontSize: "0.78rem" }}>
              TTS ({voiceStatus.tts.provider_name}): {voiceStatus.tts.status} [{voiceStatus.tts.reason_code}]
            </div>
            <div className="mono" style={{ fontSize: "0.76rem" }}>
              RAM PCM volátil: {voiceStatus.volatile_ram_buffer_bytes} B · Turnos activos: {voiceStatus.active_turns_count}
            </div>
          </div>
        )}
        {voiceNotice && <p className="mono cockpit-muted">{voiceNotice}</p>}
      </section>

      <div className="cockpit-wide">
        <HumanApprovalInbox
          approvals={approvals}
          auditLog={auditLog}
          busyActionId={busyActionId}
          onRefresh={() => void refreshApprovals()}
          onResolve={(id, ok, r) => void handleResolveApproval(id, ok, r)}
        />
      </div>

      <div className="cockpit-wide">
        <DeletionAuditDrawer
          deletions={deletions}
          loading={deletionsLoading}
          onRefresh={() => void refreshDeletions()}
        />
      </div>
    </div>
  );
}
