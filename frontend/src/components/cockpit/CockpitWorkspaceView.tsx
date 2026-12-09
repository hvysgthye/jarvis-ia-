"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  CockpitApprovalAuditRecord,
  CockpitApprovalItem,
  CognitiveRouteName,
  DeletionAuditReportItem,
  DeliberationPhaseRecord,
  EpistemicClaimBlock,
  fetchIntelligenceApprovals,
  fetchIntelligenceBudgets,
  fetchIntelligenceDeletions,
  IntelligenceBudgetItem,
  JarvisConnectionConfig,
  resolveIntelligenceApproval,
  streamIntelligenceChat,
} from "@/lib/jarvisApi";
import { CognitiveTraceMetrics, CognitiveTracePanel } from "./CognitiveTracePanel";
import { DeletionAuditDrawer } from "./DeletionAuditDrawer";
import { EpistemicInspector } from "./EpistemicInspector";
import { HumanApprovalInbox } from "./HumanApprovalInbox";
import { MissionBudgetBar } from "./MissionBudgetBar";

interface CockpitWorkspaceViewProps {
  config: JarvisConnectionConfig;
}

const DEFAULT_SEVEN_PHASES: DeliberationPhaseRecord[] = [
  { phase_number: 1, phase_name: "PERCEIVE_INTENT", summary: "Clasificación de intención y alcance de privacidad.", passed: true, duration_ms: 4.2 },
  { phase_number: 2, phase_name: "RECALL_CONTEXT", summary: "Ensamblaje aislado por (workspace_id, user_id).", passed: true, duration_ms: 9.8 },
  { phase_number: 3, phase_name: "DECOMPOSE_GOAL", summary: "Descomposición verificable en sub-objetivos.", passed: true, duration_ms: 11.4 },
  { phase_number: 4, phase_name: "CONSTRUCTIVE_CHALLENGE", summary: "Revisión crítica de premisas débiles y riesgos.", passed: true, duration_ms: 14.1 },
  { phase_number: 5, phase_name: "VERIFY_EVIDENCE", summary: "Separación estricta FACT(source_id) / INFERENCE / PROPOSAL.", passed: true, duration_ms: 7.6 },
  { phase_number: 6, phase_name: "CHECK_GOVERNANCE", summary: "Verificación de presupuesto Swarm 2.0 y compuertas ADR-002.", passed: true, duration_ms: 3.9 },
  { phase_number: 7, phase_name: "SYNTHESIZE_RESPONSE", summary: "Emisión estructurada y sanitizada por SSE.", passed: true, duration_ms: 6.5 },
];

export function CockpitWorkspaceView({ config }: CockpitWorkspaceViewProps) {
  const [prompt, setPrompt] = useState<string>("");
  const [selectedRoute, setSelectedRoute] = useState<CognitiveRouteName>("DELIBERATIVE_7_PHASE");
  const [privacyScope, setPrivacyScope] = useState<"LOCAL_ONLY" | "PRIVATE" | "WORKSPACE">("LOCAL_ONLY");
  const [streaming, setStreaming] = useState<boolean>(false);
  const [streamText, setStreamText] = useState<string>("");
  const [streamError, setStreamError] = useState<string | null>(null);
  const [metrics, setMetrics] = useState<CognitiveTraceMetrics | null>(null);
  const [phases, setPhases] = useState<DeliberationPhaseRecord[]>([]);
  const [claims, setClaims] = useState<EpistemicClaimBlock[]>([
    {
      id: "c_fact_1",
      claim_type: "FACT",
      statement: "La frontera /v1/intelligence/* aplica autenticación Bearer fail-closed y RBAC (ADR-012).",
      source_id: "ADR-012#sec-1",
    },
    {
      id: "c_inf_1",
      claim_type: "INFERENCE",
      statement: "La ruta DELIBERATIVE_7_PHASE reduce riesgo de decisiones impulsivas en consultas estratégicas.",
      confidence: 0.92,
    },
    {
      id: "c_prop_1",
      claim_type: "PROPOSAL",
      statement: "Mantener LOCAL_ONLY activado para datos personales y aprobar mutaciones vía ADR-002.",
      status: "PROPOSED",
    },
    {
      id: "c_chal_1",
      claim_type: "CHALLENGE",
      statement: "Verifica si el modelo deliberativo cabe en la RAM libre antes de aumentar max_tokens.",
    },
  ]);

  const [budgets, setBudgets] = useState<IntelligenceBudgetItem[]>([]);
  const [budgetsLoading, setBudgetsLoading] = useState<boolean>(false);
  const [approvals, setApprovals] = useState<CockpitApprovalItem[]>([]);
  const [auditLog, setAuditLog] = useState<CockpitApprovalAuditRecord[]>([]);
  const [busyActionId, setBusyActionId] = useState<string | null>(null);
  const [deletions, setDeletions] = useState<DeletionAuditReportItem[]>([]);
  const [deletionsLoading, setDeletionsLoading] = useState<boolean>(false);
  const [panelError, setPanelError] = useState<string | null>(null);

  const abortRef = useRef<AbortController | null>(null);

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

  useEffect(() => {
    void refreshBudgets();
    void refreshApprovals();
    void refreshDeletions();
  }, [refreshBudgets, refreshApprovals, refreshDeletions]);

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
    setPhases(selectedRoute === "DELIBERATIVE_7_PHASE" ? DEFAULT_SEVEN_PHASES : []);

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
              routeName: (String(ev.data.route_name || selectedRoute) as CognitiveRouteName),
              model: String(ev.data.model || "local-model"),
              routedLocal: Boolean(ev.data.routed_local ?? true),
              degradedModel: Boolean(ev.data.degraded_model ?? false),
              ttftMs: 0,
              tokensPerSec: 0,
              totalLatencyMs: 0,
              availabilityState: String(ev.data.availability_state || "PASS"),
            });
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
            setClaims((prev) => [
              {
                id: `c_turn_${Date.now().toString(36)}`,
                claim_type: "FACT",
                statement: `Turno SSE completado en ${selectedRoute} con modelo ${String(ev.data.model || "local")}.`,
                source_id: String(ev.data.request_id || "sse_stream"),
              },
              ...prev.slice(0, 7),
            ]);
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
  }, [config, privacyScope, prompt, selectedRoute]);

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
