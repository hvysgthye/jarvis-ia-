"""
Gobernador de la Máquina de Estados (AgentExecutor) del Subsistema de Agentes.

Responsabilidades:
- Controlar las transiciones de estados del agente (AgentState) sin tomar decisiones inteligentes.
- Construir el ExecutionReport inmutable y devolver el AgentTaskResult.

Dependencias Permitidas:
- typing y time nativos.
- .contracts, .exceptions, .state, .step_engine, .tool_registry.

Dependencias Prohibidas:
- Dependencias con Core, Gateway, Memory, LLMs o razonamientos descontrolados.
"""

import hashlib
import json
import os
import time
import uuid
from typing import Any, Callable, Dict, Optional
from jarvis.events import SystemEvent, SystemEventBus
from jarvis.events.exceptions import EventStorageException, InvalidEventPayloadException, WorkspaceAccessDeniedException, SecurityPolicyException
from .contracts import (
    AgentTaskRequest,
    AgentTaskResult,
    ExecutionReport,
    ToolEffectClass,
    ToolExecutionTrace,
)
from .exceptions import (
    AgentException,
    AgentPolicyViolation,
)
from .state import AgentState, ExecutionState
from .step_engine import StepEngine
from .tool_registry import ToolRegistry
from .tool_sandbox import sanitize_tool_value
from .capabilities.registry import CapabilityRegistry
from .capabilities.exceptions import UnknownCapabilityException
from .capabilities.sandbox import CapabilitySandbox
import logging

_logger = logging.getLogger(__name__)


class AgentExecutor:
    """Maquinaria que gobierna las transiciones de la Máquina de Estados del Agente."""

    def __init__(
        self,
        tool_registry: ToolRegistry,
        capability_registry: Optional[CapabilityRegistry] = None,
        event_bus: Optional[SystemEventBus] = None,
        tool_cache: Optional[Any] = None,
        trace_sink: Optional[Callable[[ToolExecutionTrace], None]] = None,
    ):
        self._tool_registry = tool_registry
        self._capability_registry = capability_registry or CapabilityRegistry()
        self._event_bus = event_bus
        self._trace_sink = trace_sink
        self._step_engine = StepEngine(tool_registry, event_bus, tool_cache=tool_cache)

    def set_trace_sink(self, trace_sink: Optional[Callable[[ToolExecutionTrace], None]]) -> None:
        self._trace_sink = trace_sink

    def _emit_trace(
        self,
        *,
        request: AgentTaskRequest,
        tool_name: str,
        arguments: Dict[str, Any],
        is_mutating: bool,
        verdict: str,
        exit_status: int,
        duration_ms: float,
    ) -> None:
        if self._trace_sink is None:
            return
        ws = (request.execution_context.workspace_id or "default_workspace").strip() or "default_workspace"
        sec_policies = request.execution_context.security_policies or {}
        raw_uid = (
            getattr(request.execution_context, "user_id", None)
            or sec_policies.get("user_id")
            or sec_policies.get("confirmed_by")
            or (request.parameters or {}).get("user_id")
            or "system"
        )
        uid = str(raw_uid).strip() or "system"
        sanitized = sanitize_tool_value(dict(arguments or {}))
        digest = hashlib.sha256(
            json.dumps({"tool": tool_name, "args": sanitized}, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()
        trace = ToolExecutionTrace(
            tool_call_id=f"ae_{uuid.uuid4().hex[:12]}",
            mission_id=str(request.mission_id or request.task_id or "mission"),
            worker_id=str(request.agent_type or "AgentExecutor"),
            tool_name=str(tool_name),
            effect_class=ToolEffectClass.IS_MUTATING if is_mutating else ToolEffectClass.READ_ONLY,
            workspace_id=ws,
            user_id=uid,
            sanitized_args=sanitized if isinstance(sanitized, dict) else {},
            args_digest=digest,
            sandbox_verdict=verdict,
            approval_request_id=None,
            exit_status=int(exit_status),
            duration_ms=round(float(duration_ms), 3),
            budget_delta_tool_calls=1,
            recorded_at=time.time(),
        )
        try:
            self._trace_sink(trace)
        except Exception as _exc:
            _logger.debug("Suppressed non-fatal exception: %s", _exc)

    def _publish_event(self, event_type: str, correlation_id: str, causation_id: Optional[str], payload: Dict[str, Any], workspace_id: str) -> Optional[SystemEvent]:
        if self._event_bus:
            event = SystemEvent(
                event_id=f"evt_{uuid.uuid4().hex}",
                timestamp=time.time(),
                correlation_id=correlation_id,
                causation_id=causation_id,
                aggregate_id="agent",
                aggregate_type="AgentExecutor",
                event_type=event_type,
                payload=payload,
                metadata={},
                workspace_id=workspace_id
            )
            self._event_bus.publish(event)
            return event
        return None

    def run_execution_cycle(
        self,
        request: AgentTaskRequest,
        default_tool_id: Optional[str] = None,
        default_parameters: Optional[Dict[str, Any]] = None
    ) -> AgentTaskResult:
        """Gobierna el ciclo completo de estados del agente."""
        start_time = time.time()
        current_state = AgentState.IDLE
        exec_state = ExecutionState(task_id=request.task_id)
        cap_meta: Dict[str, Any] = {}

        try:
            current_cause = request.task_id
            # 1. IDLE -> READY
            current_state = AgentState.READY

            # 2. READY -> VALIDATING_AUTHORITY
            current_state = AgentState.VALIDATING_AUTHORITY
            self._step_engine.validate_context(request)

            # 3. VALIDATING_AUTHORITY -> PLANNING
            current_state = AgentState.PLANNING
            evt = self._publish_event("AgentPlanningStarted", correlation_id=request.mission_id, causation_id=current_cause, payload={"agent_type": request.agent_type}, workspace_id=request.execution_context.workspace_id)
            if evt:
                current_cause = evt.event_id

            # 4. PLANNING -> EXECUTING
            current_state = AgentState.EXECUTING
            evt = self._publish_event("AgentExecutionStarted", correlation_id=request.mission_id, causation_id=current_cause, payload={"objective": request.objective}, workspace_id=request.execution_context.workspace_id)
            if evt:
                current_cause = evt.event_id

            # Si hay herramienta por defecto (Legacy behavior para tests pre-3B)
            if default_tool_id:
                current_state = AgentState.VALIDATING_POLICY
                current_state = AgentState.WAITING_TOOL

                t_step = time.perf_counter()
                step_res, exec_state = self._step_engine.execute_step(
                    request=request,
                    state=exec_state,
                    tool_id=default_tool_id,
                    parameters=default_parameters or {}
                )
                tool_obj = getattr(self._tool_registry, "_tools", {}).get(default_tool_id)
                self._emit_trace(
                    request=request,
                    tool_name=default_tool_id,
                    arguments=default_parameters or {},
                    is_mutating=bool(getattr(tool_obj, "requires_confirmation", False)),
                    verdict="ALLOWED_OK" if step_res.success else "EXECUTION_ERROR",
                    exit_status=0 if step_res.success else 1,
                    duration_ms=(time.perf_counter() - t_step) * 1000.0,
                )

                current_state = AgentState.VALIDATING_RESULT
                cap_output = f"Tarea '{request.objective}' completada exitosamente."
            else:
                # Resolve Capability
                try:
                    capability = self._capability_registry.resolve(request.agent_type)
                except UnknownCapabilityException as e:
                    raise AgentException(str(e))
                
                if capability:
                    from jarvis.security.signature import EventSigner

                    policies = request.execution_context.security_policies or {}
                    proof_sig = str(policies.get("confirmation_proof") or "")
                    confirmed_by = str(policies.get("confirmed_by") or "")
                    confirmed_target = str(policies.get("confirmed_target") or "")
                    is_user_confirmed = bool(
                        proof_sig
                        and confirmed_by
                        and confirmed_target == request.agent_type
                        and EventSigner.verify_confirmation_plan(
                            request.mission_id,
                            request.execution_context.workspace_id,
                            {
                                "mission_id": str(request.mission_id),
                                "workspace_id": str(request.execution_context.workspace_id),
                                "target_capability": confirmed_target,
                                "approved_by": confirmed_by,
                            },
                            proof_sig,
                        )
                    )
                    conf_fn = getattr(capability, "confirmation_required", None)
                    needs_confirmation = (
                        bool(conf_fn(request))
                        if callable(conf_fn)
                        else bool(getattr(capability, "requires_confirmation", False))
                    )
                    if needs_confirmation and not is_user_confirmed:
                        raise AgentPolicyViolation(
                            f"La capacidad '{capability.capability_name}' requiere autorización previa del usuario (ADR-002).",
                            details={"capability_name": capability.capability_name},
                        )
                    is_extended = bool(
                        getattr(capability, "adapter", None) is not None
                        or capability.capability_name.startswith(("skill:", "mcp:"))
                        or capability.capability_name in ("GMAIL_CAPABILITY", "GDRIVE_CAPABILITY", "WHATSAPP_CAPABILITY")
                    )
                    default_sbx_timeout = 90.0 if is_extended else 5.0
                    raw_sbx_timeout = os.environ.get("JARVIS_CAPABILITY_TIMEOUT", "").strip()
                    sbx_timeout = float(raw_sbx_timeout) if raw_sbx_timeout else default_sbx_timeout
                    sandbox = CapabilitySandbox(timeout_seconds=sbx_timeout)
                    cap_payload: Dict[str, Any] = {"capability_name": capability.capability_name}
                    if isinstance(request.parameters, dict) and "tool" in request.parameters:
                        cap_payload["tool"] = str(request.parameters["tool"])
                    evt = self._publish_event(
                        "CapabilityExecutionStarted",
                        correlation_id=request.mission_id,
                        causation_id=current_cause,
                        payload=cap_payload,
                        workspace_id=request.execution_context.workspace_id,
                    )
                    
                    t_cap = time.perf_counter()
                    cap_result = sandbox.execute_in_sandbox(capability, request)
                    cap_dur_ms = (time.perf_counter() - t_cap) * 1000.0
                    self._emit_trace(
                        request=request,
                        tool_name=capability.capability_name,
                        arguments=dict(request.parameters or {}),
                        is_mutating=needs_confirmation,
                        verdict="ALLOWED_OK" if cap_result.success else "EXECUTION_ERROR",
                        exit_status=0 if cap_result.success else 1,
                        duration_ms=cap_dur_ms,
                    )
                    
                    if not cap_result.success:
                        self._publish_event("CapabilityExecutionFailed", correlation_id=request.mission_id, causation_id=evt.event_id if evt else current_cause, payload={"error": cap_result.error_message}, workspace_id=request.execution_context.workspace_id)
                        raise AgentException(cap_result.error_message or "Fallo en sandbox.")
                        
                    self._publish_event("CapabilityExecutionCompleted", correlation_id=request.mission_id, causation_id=evt.event_id if evt else current_cause, payload={"success": True}, workspace_id=request.execution_context.workspace_id)
                    cap_output = cap_result.output_text
                    if isinstance(cap_result.data, dict):
                        cap_meta = dict(cap_result.data)

            # Transición final exitosa
            current_state = AgentState.SUCCESS
            total_time = time.time() - start_time
            self._publish_event(
                "AgentCompleted",
                correlation_id=request.mission_id,
                causation_id=current_cause,
                payload={"status": "SUCCESS", "output": str(cap_output) if cap_output is not None else ""},
                workspace_id=request.execution_context.workspace_id,
            )

            report = ExecutionReport(
                report_id=f"rep_{uuid.uuid4().hex}",
                task_id=request.task_id,
                mission_id=request.mission_id,
                agent_type=request.agent_type,
                total_steps_executed=len(exec_state.executed_steps),
                steps_history=exec_state.executed_steps.copy(),
                tools_used=exec_state.tools_called_names.copy(),
                final_output=cap_output,
                total_execution_time=total_time,
                timestamp=time.time()
            )

            merged_data: Dict[str, Any] = {"steps_count": report.total_steps_executed}
            merged_data.update(cap_meta)

            return AgentTaskResult(
                task_id=request.task_id,
                mission_id=request.mission_id,
                success=True,
                status_name=current_state.name,
                execution_report=report,
                summary=report.final_output,
                data=merged_data
            )

        except AgentPolicyViolation as e:
            current_state = AgentState.REQUIRES_CONFIRMATION
            total_time = time.time() - start_time
            self._publish_event("AgentRequiresConfirmation", correlation_id=request.mission_id, causation_id=current_cause if current_cause else request.task_id, payload={"reason": e.message}, workspace_id=request.execution_context.workspace_id)
            report = ExecutionReport(
                report_id=f"rep_{uuid.uuid4().hex}",
                task_id=request.task_id,
                mission_id=request.mission_id,
                agent_type=request.agent_type,
                total_steps_executed=len(exec_state.executed_steps),
                steps_history=exec_state.executed_steps.copy(),
                tools_used=exec_state.tools_called_names.copy(),
                final_output=e.message,
                total_execution_time=total_time,
                timestamp=time.time()
            )
            return AgentTaskResult(
                task_id=request.task_id,
                mission_id=request.mission_id,
                success=False,
                status_name=current_state.name,
                execution_report=report,
                summary=e.message,
                confirmation_reason=e.message,
                error_message=e.message
            )

        except AgentException as e:
            current_state = AgentState.FAILED
            total_time = time.time() - start_time
            self._publish_event("AgentFailed", correlation_id=request.mission_id, causation_id=current_cause if current_cause else request.task_id, payload={"error": e.message}, workspace_id=request.execution_context.workspace_id)
            report = ExecutionReport(
                report_id=f"rep_{uuid.uuid4().hex}",
                task_id=request.task_id,
                mission_id=request.mission_id,
                agent_type=request.agent_type,
                total_steps_executed=len(exec_state.executed_steps),
                steps_history=exec_state.executed_steps.copy(),
                tools_used=exec_state.tools_called_names.copy(),
                final_output=f"Error en ejecución: {e.message}",
                total_execution_time=total_time,
                timestamp=time.time()
            )
            return AgentTaskResult(
                task_id=request.task_id,
                mission_id=request.mission_id,
                success=False,
                status_name=current_state.name,
                execution_report=report,
                summary=f"Fallo en ejecución: {e.message}",
                error_message=e.message
            )
        except (EventStorageException, InvalidEventPayloadException, WorkspaceAccessDeniedException, SecurityPolicyException) as e:
            current_state = AgentState.FAILED
            total_time = time.time() - start_time
            # No podemos publicar evento de fallo porque la infraestructura falló o el payload era inválido
            report = ExecutionReport(
                report_id=f"rep_{uuid.uuid4().hex}",
                task_id=request.task_id,
                mission_id=request.mission_id,
                agent_type=request.agent_type,
                total_steps_executed=len(exec_state.executed_steps),
                steps_history=exec_state.executed_steps.copy(),
                tools_used=exec_state.tools_called_names.copy(),
                final_output=f"Error catastrófico de infraestructura de eventos: {e}",
                total_execution_time=total_time,
                timestamp=time.time()
            )
            return AgentTaskResult(
                task_id=request.task_id,
                mission_id=request.mission_id,
                success=False,
                status_name=current_state.name,
                execution_report=report,
                summary=f"Fallo de infraestructura: {e}",
                error_message=str(e)
            )
