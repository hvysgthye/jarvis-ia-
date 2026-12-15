"""
Motor de Pasos (StepEngine) del Subsistema de Agentes de JARVIS AI.

Responsabilidades:
- Ejecutar el ciclo constitucional de paso (validación de contrato, contexto, políticas y ejecución de herramienta).
- Registrar evidencia auditable inmutable de cada paso.

Dependencias Permitidas:
- typing y time nativos.
- .contracts, .exceptions, .state, .tool_registry.

Dependencias Prohibidas:
- Dependencias con Core, Gateway, Memory, LLMs o razonamientos opacos.
"""

import json
import time
import uuid
from typing import Any, Dict, Optional, Tuple
from jarvis.events import SystemEvent, SystemEventBus
from .contracts import (
    AgentTaskRequest,
    StepResult,
    ToolCall,
)
from .exceptions import (
    AgentPolicyViolation,
    AgentStepLimitExceeded,
    AgentWorkspaceViolation,
)
from .state import ExecutionState
from .tool_registry import BaseTool, ToolRegistry


class StepEngine:
    """Motor de ejecución auditable paso a paso con soporte opcional de ToolCache por workspace."""

    _CACHEABLE_TOOL_IDS = frozenset({"read_file", "search_files", "json_tool", "markdown_tool"})
    _INVALIDATING_TOOL_IDS = frozenset({"write_file"})

    def __init__(
        self,
        tool_registry: ToolRegistry,
        event_bus: Optional[SystemEventBus] = None,
        tool_cache: Optional[Any] = None,
    ):
        self._tool_registry = tool_registry
        self._event_bus = event_bus
        self._tool_cache = tool_cache

    def _publish_event(self, event_type: str, correlation_id: str, causation_id: Optional[str], payload: Dict[str, Any], workspace_id: str):
        if self._event_bus:
            event = SystemEvent(
                event_id=f"evt_{uuid.uuid4().hex}",
                timestamp=time.time(),
                correlation_id=correlation_id,
                causation_id=causation_id,
                aggregate_id="step",
                aggregate_type="StepEngine",
                event_type=event_type,
                payload=payload,
                metadata={},
                workspace_id=workspace_id
            )
            self._event_bus.publish(event)

    def validate_context(self, request: AgentTaskRequest) -> None:
        """Paso 1 del Ciclo Constitucional: Validar contrato y aislamiento de workspace (ADR-003)."""
        ctx = request.execution_context
        if not ctx.workspace_id or not ctx.workspace_id.strip():
            raise AgentWorkspaceViolation("Workspace ID no especificado en la Task (ADR-003).")

    def validate_policy(self, request: AgentTaskRequest, tool: BaseTool) -> None:
        """Paso 2 del Ciclo Constitucional: Validar políticas y detección ADR-002 con prueba HMAC ligada al tool_id."""
        from jarvis.security.signature import EventSigner

        policies = request.execution_context.security_policies or {}
        proof_sig = str(policies.get("confirmation_proof") or "")
        confirmed_by = str(policies.get("confirmed_by") or "")
        confirmed_target = str(policies.get("confirmed_target") or "").strip()

        raw_confirmed_tools = policies.get("confirmed_tools")
        confirmed_tools_tuple: Tuple[str, ...] = ()
        if isinstance(raw_confirmed_tools, (list, tuple, set, frozenset)):
            confirmed_tools_tuple = tuple(
                sorted({str(t).strip() for t in raw_confirmed_tools if str(t).strip()})
            )

        target_matches = bool(confirmed_target and confirmed_target == tool.tool_id)
        plan_tool_matches = bool(confirmed_tools_tuple and tool.tool_id in confirmed_tools_tuple)

        is_user_confirmed = False
        if proof_sig and confirmed_by and (target_matches or plan_tool_matches):
            signed_payload: Dict[str, Any] = {
                "mission_id": str(request.mission_id),
                "workspace_id": str(request.execution_context.workspace_id),
                "target_capability": confirmed_target,
                "approved_by": confirmed_by,
            }
            if confirmed_tools_tuple:
                signed_payload["confirmed_tools"] = list(confirmed_tools_tuple)
            is_user_confirmed = bool(
                EventSigner.verify_confirmation_plan(
                    request.mission_id,
                    request.execution_context.workspace_id,
                    signed_payload,
                    proof_sig,
                )
            )
            if not is_user_confirmed and target_matches and confirmed_tools_tuple:
                is_user_confirmed = bool(
                    EventSigner.verify_confirmation_plan(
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

        if tool.requires_confirmation and not is_user_confirmed:
            raise AgentPolicyViolation(
                f"La herramienta '{tool.name}' requiere autorización previa del usuario (ADR-002).",
                details={
                    "tool_id": tool.tool_id,
                    "confirmed_target": confirmed_target,
                },
            )

    def execute_step(
        self,
        request: AgentTaskRequest,
        state: ExecutionState,
        tool_id: str,
        parameters: Dict[str, Any]
    ) -> Tuple[StepResult, ExecutionState]:
        """Ejecuta un paso constitucional auditable."""
        timestamp_now = time.time()
        ctx = request.execution_context

        # 1. Validar límite de pasos (maxSteps)
        if state.current_step_index >= ctx.max_steps:
            raise AgentStepLimitExceeded(
                f"Límite máximo de pasos ({ctx.max_steps}) alcanzado para la Task.",
                details={"task_id": request.task_id}
            )

        # 2. Validar contexto y workspace (ADR-003)
        self.validate_context(request)

        # 3. Validar permisos de herramienta en la Task
        tool = self._tool_registry.validate_tool_access(tool_id, ctx.permitted_tools)

        # 4. Validar política (ADR-002)
        self.validate_policy(request, tool)

        corr_id = request.mission_id or request.task_id
        self._publish_event("StepStarted", correlation_id=corr_id, causation_id=request.task_id, payload={"tool_id": tool_id}, workspace_id=ctx.workspace_id)

        # 5. Ejecutar herramienta determinista (con ToolCache aislado por workspace)
        call_id = f"call_{state.current_step_index + 1}_{tool.tool_id}"
        tool_call = ToolCall(call_id=call_id, tool_name=tool.name, parameters=parameters)
        self._publish_event("ToolCalled", correlation_id=corr_id, causation_id=request.task_id, payload={"tool_name": tool.name}, workspace_id=ctx.workspace_id)

        cache_key = None
        tool_res = None
        if self._tool_cache is not None and tool.tool_id in self._CACHEABLE_TOOL_IDS:
            cache_key = f"step_tool:{tool.tool_id}:{json.dumps(parameters or {}, sort_keys=True, default=str)}"
            tool_res = self._tool_cache.get_scoped(ctx.workspace_id, cache_key)
        if tool_res is None:
            tool_res = tool.execute(ctx.workspace_id, parameters)
            if self._tool_cache is not None and tool_res.success:
                if tool.tool_id in self._INVALIDATING_TOOL_IDS:
                    self._tool_cache.invalidate_workspace(ctx.workspace_id)
                elif cache_key is not None:
                    self._tool_cache.put_scoped(ctx.workspace_id, cache_key, tool_res)
        if tool_res.success:
            self._publish_event("ToolSucceeded", correlation_id=corr_id, causation_id=request.task_id, payload={"tool_name": tool.name}, workspace_id=ctx.workspace_id)
        else:
            self._publish_event("ToolFailed", correlation_id=corr_id, causation_id=request.task_id, payload={"tool_name": tool.name, "error": tool_res.error_message}, workspace_id=ctx.workspace_id)

        step_res = StepResult(
            step_index=state.current_step_index + 1,
            tool_call=tool_call,
            tool_result=tool_res,
            thought_summary=f"Ejecutado paso táctico con herramienta '{tool.name}'.",
            success=tool_res.success,
            timestamp=timestamp_now
        )

        # 6. Registrar en estado local
        new_state = state.add_step_result(step_res)
        
        self._publish_event("StepExecuted", correlation_id=corr_id, causation_id=request.task_id, payload={"success": step_res.success}, workspace_id=ctx.workspace_id)

        return step_res, new_state
