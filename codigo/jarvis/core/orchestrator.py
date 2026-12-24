"""
Coordinador / Orquestador (Orchestrator) del Core Oficial.
Integrado con el Subsistema de Agentes (Misión 020).
"""

import logging
import uuid
import time
from typing import Optional, Any, Dict
from .contracts import EnrichedContext, ExecutionPlan, ExecutionResult
from .exceptions import CapabilityExecutionException, UserConfirmationRequiredException
from jarvis.agents import AgentEngine, AgentTaskRequest, ExecutionContext, AgentState

_logger = logging.getLogger(__name__)


class Orchestrator:
    """Coordina la ejecución de capacidades e integra el Subsistema de Agentes (ADR-001)."""

    def __init__(self, agent_engine: Optional[AgentEngine] = None, event_bus: Optional[Any] = None):
        self._agent_engine = agent_engine or AgentEngine()
        self._event_bus = event_bus
        self._swarm_orch = None
        self._dispatcher_sub = None
        
        if self._event_bus:
            from jarvis.cognition.engine import CognitiveEngine
            from jarvis.agents.orchestration import SwarmOrchestrator, AgentDispatcherSubscriber
            self._swarm_orch = SwarmOrchestrator(self._event_bus, CognitiveEngine())
            self._dispatcher_sub = AgentDispatcherSubscriber(self._event_bus, self._agent_engine)

    @property
    def agent_engine(self) -> AgentEngine:
        return self._agent_engine

    def execute_plan(self, plan: ExecutionPlan, context: EnrichedContext) -> ExecutionResult:
        from jarvis.cognition.engine import CognitiveEngine
        from jarvis.memory.engine import MemoryEngine
        from jarvis.memory.contracts import MemoryQuery
        
        try:
            exec_id = f"exec_{uuid.uuid4().hex}"
            
            # Cognitive Engine Integration (Phase 4)
            cognitive_engine = getattr(self, "_cognitive_engine", None) or CognitiveEngine()
            memory_engine = getattr(self, "_memory_engine", None) or MemoryEngine()
            
            # Context Preparation & ARB-5 Memory Retrieval (Pre-Loop)
            memory_snippets = []
            corr_id = context.session_metadata.get("correlation_id", f"mission_{plan.plan_id}")
            cause_id = context.session_metadata.get("causation_id", f"task_{plan.plan_id}")
            
            if isinstance(plan.intent, str):
                query_text = plan.intent
            elif hasattr(plan.intent, "entities") and isinstance(plan.intent.entities, dict) and plan.intent.entities.get("raw_message"):
                query_text = str(plan.intent.entities["raw_message"])
            else:
                query_text = str(getattr(plan.intent, "target_capability", None) or plan.assigned_target or "")

            query = MemoryQuery(workspace_id=context.workspace_id, query_text=query_text, causation_id=cause_id)
            try:
                mem_res = memory_engine.query_context(query)
                if mem_res and mem_res.items:
                    memory_snippets.extend([it.content for it in mem_res.items])
            except Exception as exc:
                _logger.warning(
                    "Fallo al consultar memoria para plan '%s' en workspace '%s': %s",
                    plan.plan_id,
                    context.workspace_id,
                    exc,
                )

            if getattr(context, "active_memory_snippets", None):
                memory_snippets.extend([str(s.get("content", s)) if isinstance(s, dict) else str(s) for s in context.active_memory_snippets])

            use_swarm = context.session_metadata.get("use_swarm", False) or plan.strategy == "swarm"
            if use_swarm and getattr(self, "_event_bus", None) and getattr(self, "_swarm_orch", None):
                swarm_result = self._swarm_orch.execute_swarm(plan, context)

                if swarm_result.success:
                    output_msg = (
                        f"Procesado asincronamente por SwarmOrchestrator en Workspace '{context.workspace_id}'."
                    )
                else:
                    output_msg = (
                        f"Fallo en la ejecución asíncrona de SwarmOrchestrator en Workspace '{context.workspace_id}'."
                    )
                swarm_data = {
                    "plan_id": plan.plan_id,
                    "success": swarm_result.success,
                    "agent_report_id": swarm_result.execution_report.report_id if swarm_result and swarm_result.execution_report else None,
                    "swarm_result": swarm_result.data,
                    "swarm_summary": swarm_result.summary,
                }
                if not swarm_result.success:
                    swarm_data["error"] = swarm_result.error_message or swarm_result.summary
                return ExecutionResult(
                    execution_id=exec_id,
                    success=swarm_result.success,
                    output_text=output_msg,
                    data=swarm_data,
                )

            if isinstance(plan.intent, str):
                raw_msg = plan.intent
            elif hasattr(plan.intent, "entities") and isinstance(plan.intent.entities, dict):
                raw_msg = str(plan.intent.entities.get("raw_message") or "")
            else:
                raw_msg = ""

            max_steps = 3
            current_step = context.session_metadata.get("start_step", 0)
            last_result = None
            selected_target = str(context.session_metadata.get("target") or plan.assigned_target)

            while current_step < max_steps:
                current_step += 1

                # 1. Reasoning (solo omitir si se solicita explícitamente skip_cognition)
                target_val = context.session_metadata.get("target") or plan.assigned_target
                is_direct_conversation = (
                    target_val == "LLM_CAPABILITY"
                    and bool(context.session_metadata.get("skip_cognition"))
                    and not context.session_metadata.get("allow_retry")
                )
                if is_direct_conversation:
                    selected_target = "LLM_CAPABILITY"
                    task_params: Dict[str, Any] = {}
                    hypothesis_desc = raw_msg or "Conversación directa"
                else:
                    cap_reg = getattr(self._agent_engine, "capability_registry", None)
                    registered_caps = (
                        list(cap_reg.list_capabilities())
                        if cap_reg is not None and hasattr(cap_reg, "list_capabilities")
                        else []
                    )
                    reasoning_context: Dict[str, Any] = {
                        "target": target_val,
                        "step": current_step,
                        "user_message": raw_msg,
                        "memories": memory_snippets[:5],
                    }
                    if registered_caps:
                        reasoning_context["allowed_capabilities"] = registered_caps

                    reasoning_plan = cognitive_engine.reasoning.execute_reasoning_pipeline(
                        target_goal=raw_msg or plan.intent.intent_type.name,
                        context_data=reasoning_context,
                        workspace_id=context.workspace_id,
                    )
                    selected_target = reasoning_plan.selected_hypothesis.target_capability
                    task_params = dict(reasoning_plan.selected_hypothesis.parameters or {})
                    hypothesis_desc = reasoning_plan.selected_hypothesis.description

                # 2. Agent Execution
                _internal_meta_keys = {
                    "correlation_id",
                    "causation_id",
                    "trace_context",
                    "start_step",
                    "allow_retry",
                    "use_swarm",
                    "target",
                    "is_recovery",
                    "tool_params",
                    "user_confirmed",
                    "confirmed_by",
                    "confirmation_proof",
                    "confirmed_target",
                    "confirmation_signature",
                    "confirmation_ticket_id",
                    "security_policies",
                    "frozen_plan",
                    "internal_plan",
                }
                for m_k, m_v in (context.session_metadata or {}).items():
                    if m_k not in _internal_meta_keys and m_k not in task_params:
                        task_params[m_k] = m_v

                # ADR-002: Propagar confirmación ÚNICAMENTE cuando existe prueba HMAC firmada por el servidor.
                from .confirmation_store import verify_server_confirmation_proof

                session_meta = context.session_metadata or {}
                proof_sig = str(session_meta.get("confirmation_proof") or "")
                confirmed_by = str(session_meta.get("confirmed_by") or "")
                confirmed_target = str(session_meta.get("confirmed_target") or "")

                server_confirmed = bool(
                    proof_sig
                    and confirmed_by
                    and confirmed_target == selected_target
                    and verify_server_confirmation_proof(
                        mission_id=corr_id,
                        workspace_id=context.workspace_id,
                        target_capability=confirmed_target,
                        approved_by=confirmed_by,
                        signature=proof_sig,
                    )
                )
                sec_policies: Dict[str, Any] = {}
                if server_confirmed:
                    sec_policies = {
                        "user_confirmed": True,
                        "confirmed_by": confirmed_by,
                        "confirmed_target": confirmed_target,
                        "confirmation_proof": proof_sig,
                    }

                if selected_target == "LLM_CAPABILITY" and not task_params.get("prompt"):
                    task_params["prompt"] = raw_msg or hypothesis_desc

                task_objective = (
                    (raw_msg or hypothesis_desc)
                    if (
                        selected_target.startswith(("skill:", "mcp:"))
                        or selected_target in ("GMAIL_CAPABILITY", "GDRIVE_CAPABILITY", "WHATSAPP_CAPABILITY")
                    )
                    else hypothesis_desc
                )

                task_req = AgentTaskRequest(
                    task_id=cause_id,
                    mission_id=corr_id,
                    agent_type=selected_target,
                    objective=task_objective,
                    execution_context=ExecutionContext(
                        workspace_id=context.workspace_id,
                        user_id=context.user_id,
                        active_memory_snippets=memory_snippets,
                        security_policies=sec_policies,
                    ),
                    parameters=task_params
                )

                trace_ctx = context.session_metadata.get("trace_context")
                from jarvis.observability.tracing import DistributedTracing
                span_ctx = DistributedTracing.create_child_span(trace_ctx) if trace_ctx else None

                if getattr(self, "_logger_ext", None):
                    self._logger_ext.info(f"Executing step {current_step}: {selected_target}", trace_ctx=span_ctx)
                
                t0 = time.time()
                agent_result = self._agent_engine.execute_task(task_req)
                t1 = time.time()
                
                if getattr(self, "_metrics_ext", None):
                    self._metrics_ext.record_metric("agent_execution_time", (t1 - t0) * 1000, "ms", tags={"target": selected_target, "step": str(current_step), "trace_id": getattr(span_ctx, "trace_id", None), "span_id": getattr(span_ctx, "span_id", None)})

                if getattr(self, "_logger_ext", None):
                    self._logger_ext.info(f"Step {current_step} completed with success={agent_result.success}", trace_ctx=span_ctx)

                if agent_result.status_name == AgentState.REQUIRES_CONFIRMATION.name:
                    raise UserConfirmationRequiredException(
                        message=agent_result.summary or "Acción requiere autorización.",
                        confirmation_reason=agent_result.confirmation_reason
                    )

                # 3. Reflection & 4. Cognitive Decision
                if is_direct_conversation and agent_result.success:
                    decision = "SUCCESS"
                else:
                    reflection_context = {
                        "allow_retry": context.session_metadata.get("allow_retry", False),
                    }
                    try:
                        reflection_report = cognitive_engine.reflection.generate_reflection(
                            mission_id=corr_id,
                            success=agent_result.success,
                            execution_steps_count=current_step,
                            result_data=reflection_context,
                            workspace_id=context.workspace_id,
                        )
                        decision = cognitive_engine.evaluate_reflection(reflection_report, current_step, max_steps)
                    except (ValueError, TypeError) as refl_err:
                        if not agent_result.success:
                            raise
                        if getattr(self, "_logger_ext", None):
                            self._logger_ext.warning(
                                f"Reflection degraded gracefully after successful step {current_step}: {refl_err}",
                                trace_ctx=span_ctx,
                            )
                        decision = "SUCCESS"
                
                last_result = agent_result
                
                if decision == "STOP" or decision == "SUCCESS" or decision == "FAILURE":
                    break
                elif decision == "RETRY":
                    continue

            if last_result is None:
                return ExecutionResult(
                    execution_id=exec_id,
                    success=True,
                    output_text=(
                        f"Plan '{plan.plan_id}' ya completó los {current_step} pasos cognitivos "
                        f"en el Workspace '{context.workspace_id}'."
                    ),
                    data={
                        "plan_id": plan.plan_id,
                        "target": context.session_metadata.get("target") or plan.assigned_target,
                        "steps_completed": current_step,
                        "success": True,
                        "agent_report_id": None,
                    },
                )

            if last_result.success:
                selected_cap = selected_target
                res_meta = dict(last_result.data or {})
                provider_name = str(res_meta.get("provider_name") or "").strip()
                raw_summary = (last_result.summary or "").strip()
                is_real_capability_output = bool(
                    raw_summary
                    and (
                        (provider_name and provider_name != "mock_provider")
                        or selected_cap.lower().startswith(("skill:", "mcp:"))
                        or selected_cap in (
                            "SKILL_EXECUTION",
                            "WORKSPACE_FILE_READ",
                            "GMAIL_CAPABILITY",
                            "GDRIVE_CAPABILITY",
                            "WHATSAPP_CAPABILITY",
                        )
                        or selected_cap.startswith("MCP_")
                    )
                )
                if is_real_capability_output:
                    output_msg = raw_summary
                else:
                    output_msg = (
                        f"Procesado exitosamente por la capacidad '{plan.assigned_target}' "
                        f"en el Workspace '{context.workspace_id}' tras {current_step} pasos cognitivos."
                    )
                result_data = {
                    "plan_id": plan.plan_id,
                    "target": selected_cap,
                    "steps_completed": current_step,
                    "success": True,
                    "agent_report_id": last_result.execution_report.report_id if last_result and last_result.execution_report else None,
                    "capability_output": raw_summary,
                }
                for extra_key in ("provider_name", "model_name", "tokens_used", "cost_usd"):
                    if extra_key in res_meta:
                        result_data[extra_key] = res_meta[extra_key]
            else:
                error_detail = last_result.error_message or last_result.summary or "Fallo en la ejecución de la capacidad."
                output_msg = (
                    f"Fallo en la ejecución de la capacidad '{selected_target}' "
                    f"en el Workspace '{context.workspace_id}' tras {current_step} pasos cognitivos: {error_detail}"
                )
                result_data = {
                    "plan_id": plan.plan_id,
                    "target": selected_target,
                    "steps_completed": current_step,
                    "success": False,
                    "agent_report_id": last_result.execution_report.report_id if last_result and last_result.execution_report else None,
                    "error": error_detail,
                }

            return ExecutionResult(
                execution_id=exec_id,
                success=last_result.success,
                output_text=output_msg,
                data=result_data,
            )

        except UserConfirmationRequiredException:
            raise
        except CapabilityExecutionException:
            raise
        except Exception as e:
            raise CapabilityExecutionException(
                f"Fallo durante la ejecución coordinada: {str(e)}",
                details={"plan_id": plan.plan_id}
            )

    def configure_dependencies(
        self,
        agent_engine: AgentEngine,
        memory_engine=None,
        logger=None,
        metrics_engine=None,
        cognitive_engine=None,
    ) -> None:
        """Inyecta dependencias de AgentEngine, MemoryEngine y CognitiveEngine sin exponer privados."""
        self._agent_engine = agent_engine
        self._memory_engine = memory_engine
        self._logger_ext = logger
        self._metrics_ext = metrics_engine
        self._cognitive_engine = cognitive_engine
        if getattr(self, "_swarm_orch", None):
            self._swarm_orch._logger_ext = logger
            if cognitive_engine is not None:
                self._swarm_orch.cognitive = cognitive_engine

    def recover_swarm(self, events) -> None:
        if getattr(self, "_swarm_orch", None):
            self._swarm_orch.recover_state(events)

