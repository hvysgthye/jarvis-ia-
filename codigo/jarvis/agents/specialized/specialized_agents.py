"""
Agentes Especializados de JARVIS AI (ResearchAgent, CodingAgent, PlanningAgent, AnalysisAgent, MemoryAgent, ValidationAgent).
Fase IV — Programa B.
"""

import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from jarvis.adapters.contracts import LLMRequest
from jarvis.agents.base_agent import BaseAgent
from jarvis.agents.contracts import (
    AgentTaskRequest,
    AgentTaskResult,
    ExecutionReport,
    StepResult,
    ToolCall,
)
from jarvis.agents.exceptions import AgentToolError
from jarvis.agents.tool_registry import ToolRegistry
from jarvis.cognition.engine import CognitiveEngine
from jarvis.memory.contracts import MemoryQuery


class _BaseSpecializedAgent(BaseAgent):
    """Base compartida para delegación cognitiva, uso de herramientas y trazabilidad."""

    def __init__(
        self,
        agent_type: str,
        name: str,
        description: str,
        agent_id: str,
        cognitive_engine: Optional[CognitiveEngine] = None,
        tool_registry: Optional[ToolRegistry] = None,
        memory_engine: Optional[Any] = None,
    ):
        super().__init__(agent_type=agent_type, name=name, description=description)
        self._agent_id = agent_id
        self._cognitive_engine = cognitive_engine if cognitive_engine is not None else CognitiveEngine()
        self._tool_registry = tool_registry
        self._memory_engine = memory_engine

    @property
    def capability(self) -> str:
        return self.agent_type

    @property
    def agent_id(self) -> str:
        return self._agent_id

    def _build_result(
        self,
        request: AgentTaskRequest,
        success: bool,
        status_name: str,
        summary: str,
        final_output: str,
        steps_history: Optional[List[StepResult]] = None,
        tools_used: Optional[List[str]] = None,
        data: Optional[Dict[str, Any]] = None,
        error_message: Optional[str] = None,
        start_time: Optional[float] = None,
    ) -> AgentTaskResult:
        now = time.time()
        elapsed = max(0.0, now - start_time) if start_time is not None else 0.0
        steps = list(steps_history or [])
        report = ExecutionReport(
            report_id=f"rep_{uuid.uuid4().hex[:8]}",
            task_id=request.task_id,
            mission_id=request.mission_id,
            agent_type=self.agent_type,
            total_steps_executed=max(1, len(steps)),
            steps_history=steps,
            tools_used=list(tools_used or []),
            final_output=final_output,
            total_execution_time=elapsed,
            timestamp=now,
        )
        return AgentTaskResult(
            task_id=request.task_id,
            mission_id=request.mission_id,
            success=success,
            status_name=status_name,
            execution_report=report,
            summary=summary,
            data=dict(data or {}),
            error_message=error_message,
        )

    def _run_optional_tool(
        self, request: AgentTaskRequest, start_time: float
    ) -> Tuple[List[StepResult], List[str], Optional[str], Optional[AgentTaskResult]]:
        tool_id = request.parameters.get("tool_id")
        if not tool_id or self._tool_registry is None:
            return [], [], None, None

        try:
            tool = self._tool_registry.validate_tool_access(
                str(tool_id), list(request.execution_context.permitted_tools)
            )
        except AgentToolError as exc:
            fail_result = self._build_result(
                request=request,
                success=False,
                status_name="FAILED",
                summary=f"Acceso denegado a herramienta '{tool_id}': {exc}",
                final_output="",
                error_message=str(exc),
                start_time=start_time,
            )
            return [], [], None, fail_result

        raw_tool_params = request.parameters.get("tool_params")
        if isinstance(raw_tool_params, dict):
            tool_params = dict(raw_tool_params)
        else:
            tool_params = {k: v for k, v in request.parameters.items() if k != "tool_id"}

        tool_call = ToolCall(
            call_id=f"call_1_{tool.tool_id}",
            tool_name=tool.tool_id,
            parameters=tool_params,
        )
        tool_res = tool.execute(request.execution_context.workspace_id, tool_params)
        step_res = StepResult(
            step_index=1,
            tool_call=tool_call,
            tool_result=tool_res,
            thought_summary=f"Ejecutada herramienta '{tool.tool_id}'.",
            success=tool_res.success,
            timestamp=time.time(),
        )
        steps = [step_res]
        tools_used = [tool.tool_id]

        if not tool_res.success:
            err = tool_res.error_message or f"Fallo al ejecutar herramienta '{tool.tool_id}'."
            fail_result = self._build_result(
                request=request,
                success=False,
                status_name="FAILED",
                summary=f"Fallo en herramienta '{tool.tool_id}': {err}",
                final_output=tool_res.output_text,
                steps_history=steps,
                tools_used=tools_used,
                data={"tool_id": tool.tool_id, "tool_data": dict(tool_res.data)},
                error_message=err,
                start_time=start_time,
            )
            return steps, tools_used, tool_res.output_text, fail_result

        return steps, tools_used, tool_res.output_text, None

    def _run_llm_delegation(
        self,
        request: AgentTaskRequest,
        role_instruction: str,
        summary_prefix: str,
        steps_history: List[StepResult],
        tools_used: List[str],
        tool_output: Optional[str],
        start_time: float,
    ) -> AgentTaskResult:
        snippets = list(request.execution_context.active_memory_snippets)
        prompt_parts = [
            f"Workspace: {request.execution_context.workspace_id}",
            f"Objetivo: {request.objective}",
        ]
        if snippets:
            prompt_parts.append("Memorias activas:\n" + "\n".join(f"- {s}" for s in snippets))
        if tool_output:
            prompt_parts.append(f"Resultado de herramienta:\n{tool_output}")
        if request.parameters:
            prompt_parts.append(f"Parámetros: {request.parameters}")

        llm_req = LLMRequest(
            prompt="\n\n".join(prompt_parts),
            system_instruction=role_instruction,
        )
        try:
            llm_resp = self._cognitive_engine.reasoning._adapter.generate(llm_req)
        except Exception as exc:
            err = str(exc)
            return self._build_result(
                request=request,
                success=False,
                status_name="FAILED",
                summary=f"Fallo de inferencia para '{request.objective}': {err}",
                final_output="",
                steps_history=steps_history,
                tools_used=tools_used,
                error_message=err,
                start_time=start_time,
            )

        if not llm_resp.success:
            err = llm_resp.error_message or "Fallo de inferencia LLM."
            return self._build_result(
                request=request,
                success=False,
                status_name="FAILED",
                summary=f"Fallo de inferencia para '{request.objective}': {err}",
                final_output="",
                steps_history=steps_history,
                tools_used=tools_used,
                error_message=err,
                start_time=start_time,
            )

        summary = f"{summary_prefix} para '{request.objective}': {llm_resp.text_output}"
        return self._build_result(
            request=request,
            success=True,
            status_name="COMPLETED",
            summary=summary,
            final_output=summary,
            steps_history=steps_history,
            tools_used=tools_used,
            data={
                "llm_output": llm_resp.text_output,
                "model_name": llm_resp.model_name,
                "provider_name": llm_resp.provider_name,
                "tool_output": tool_output,
            },
            start_time=start_time,
        )


class ResearchAgent(_BaseSpecializedAgent):
    """Agente especializado en investigación y búsqueda de información."""

    def __init__(
        self,
        agent_id: str = "agent_research",
        cognitive_engine: Optional[CognitiveEngine] = None,
        tool_registry: Optional[ToolRegistry] = None,
        memory_engine: Optional[Any] = None,
    ):
        super().__init__(
            agent_type="research",
            name="Research Agent",
            description="Agente especializado en investigación.",
            agent_id=agent_id,
            cognitive_engine=cognitive_engine,
            tool_registry=tool_registry,
            memory_engine=memory_engine,
        )

    def execute_task(self, request: AgentTaskRequest) -> AgentTaskResult:
        start_time = time.time()
        steps, tools_used, tool_output, tool_fail = self._run_optional_tool(request, start_time)
        if tool_fail is not None:
            return tool_fail
        return self._run_llm_delegation(
            request=request,
            role_instruction="Eres un agente de investigación técnica. Resume hallazgos verificables.",
            summary_prefix="Investigación completada",
            steps_history=steps,
            tools_used=tools_used,
            tool_output=tool_output,
            start_time=start_time,
        )


class CodingAgent(_BaseSpecializedAgent):
    """Agente especializado en generación e inspección de código."""

    def __init__(
        self,
        agent_id: str = "agent_coding",
        cognitive_engine: Optional[CognitiveEngine] = None,
        tool_registry: Optional[ToolRegistry] = None,
        memory_engine: Optional[Any] = None,
    ):
        super().__init__(
            agent_type="coding",
            name="Coding Agent",
            description="Agente especializado en código.",
            agent_id=agent_id,
            cognitive_engine=cognitive_engine,
            tool_registry=tool_registry,
            memory_engine=memory_engine,
        )

    def execute_task(self, request: AgentTaskRequest) -> AgentTaskResult:
        start_time = time.time()
        steps, tools_used, tool_output, tool_fail = self._run_optional_tool(request, start_time)
        if tool_fail is not None:
            return tool_fail
        return self._run_llm_delegation(
            request=request,
            role_instruction="Eres un agente de ingeniería de software. Analiza o genera código seguro y preciso.",
            summary_prefix="Código ejecutado/generado",
            steps_history=steps,
            tools_used=tools_used,
            tool_output=tool_output,
            start_time=start_time,
        )


class PlanningAgent(_BaseSpecializedAgent):
    """Agente especializado en planificación de tareas."""

    def __init__(
        self,
        agent_id: str = "agent_planning",
        cognitive_engine: Optional[CognitiveEngine] = None,
        tool_registry: Optional[ToolRegistry] = None,
        memory_engine: Optional[Any] = None,
    ):
        super().__init__(
            agent_type="planning",
            name="Planning Agent",
            description="Agente especializado en planificación.",
            agent_id=agent_id,
            cognitive_engine=cognitive_engine,
            tool_registry=tool_registry,
            memory_engine=memory_engine,
        )

    def execute_task(self, request: AgentTaskRequest) -> AgentTaskResult:
        start_time = time.time()
        steps, tools_used, tool_output, tool_fail = self._run_optional_tool(request, start_time)
        if tool_fail is not None:
            return tool_fail

        ws = request.execution_context.workspace_id
        context_data: Dict[str, Any] = {
            "workspace_id": ws,
            "parameters": dict(request.parameters),
        }
        if request.execution_context.active_memory_snippets:
            context_data["memories"] = list(request.execution_context.active_memory_snippets)
        if tool_output:
            context_data["tool_output"] = tool_output

        try:
            plan = self._cognitive_engine.reasoning.execute_reasoning_pipeline(
                request.objective, context_data
            )
        except Exception as exc:
            err = str(exc)
            return self._build_result(
                request=request,
                success=False,
                status_name="FAILED",
                summary=f"Fallo generando plan para '{request.objective}': {err}",
                final_output="",
                steps_history=steps,
                tools_used=tools_used,
                error_message=err,
                start_time=start_time,
            )

        summary = f"Plan generado para '{request.objective}': {plan.selected_hypothesis.description}"
        return self._build_result(
            request=request,
            success=True,
            status_name="COMPLETED",
            summary=summary,
            final_output=plan.selected_hypothesis.description,
            steps_history=steps,
            tools_used=tools_used,
            data={
                "plan_id": plan.plan_id,
                "target_capability": plan.selected_hypothesis.target_capability,
                "confidence": plan.confidence,
                "rationale": plan.rationale,
            },
            start_time=start_time,
        )


class AnalysisAgent(_BaseSpecializedAgent):
    """Agente especializado en análisis de datos."""

    def __init__(
        self,
        agent_id: str = "agent_analysis",
        cognitive_engine: Optional[CognitiveEngine] = None,
        tool_registry: Optional[ToolRegistry] = None,
        memory_engine: Optional[Any] = None,
    ):
        super().__init__(
            agent_type="analysis",
            name="Analysis Agent",
            description="Agente especializado en análisis.",
            agent_id=agent_id,
            cognitive_engine=cognitive_engine,
            tool_registry=tool_registry,
            memory_engine=memory_engine,
        )

    def execute_task(self, request: AgentTaskRequest) -> AgentTaskResult:
        start_time = time.time()
        steps, tools_used, tool_output, tool_fail = self._run_optional_tool(request, start_time)
        if tool_fail is not None:
            return tool_fail
        return self._run_llm_delegation(
            request=request,
            role_instruction="Eres un agente de análisis de datos y diagnóstico. Sintetiza conclusiones basadas en evidencia.",
            summary_prefix="Análisis procesado",
            steps_history=steps,
            tools_used=tools_used,
            tool_output=tool_output,
            start_time=start_time,
        )


class MemoryAgent(_BaseSpecializedAgent):
    """Agente especializado en gestión de contexto y memoria."""

    def __init__(
        self,
        agent_id: str = "agent_memory",
        cognitive_engine: Optional[CognitiveEngine] = None,
        tool_registry: Optional[ToolRegistry] = None,
        memory_engine: Optional[Any] = None,
    ):
        super().__init__(
            agent_type="memory",
            name="Memory Agent",
            description="Agente especializado en memoria.",
            agent_id=agent_id,
            cognitive_engine=cognitive_engine,
            tool_registry=tool_registry,
            memory_engine=memory_engine,
        )

    def execute_task(self, request: AgentTaskRequest) -> AgentTaskResult:
        start_time = time.time()
        steps, tools_used, tool_output, tool_fail = self._run_optional_tool(request, start_time)
        if tool_fail is not None:
            return tool_fail

        ws = request.execution_context.workspace_id
        retrieved_snippets: List[str] = list(request.execution_context.active_memory_snippets)

        if self._memory_engine is not None:
            query = MemoryQuery(workspace_id=ws, query_text=request.objective)
            mem_res = self._memory_engine.query_context(query)
            if mem_res and getattr(mem_res, "items", None):
                for item in mem_res.items:
                    if item.content and item.content not in retrieved_snippets:
                        retrieved_snippets.append(item.content)

        prompt_parts = [
            f"Workspace: {ws}",
            f"Consulta de contexto: {request.objective}",
        ]
        if retrieved_snippets:
            prompt_parts.append(
                "Memorias recuperadas:\n" + "\n".join(f"- {s}" for s in retrieved_snippets)
            )
        if tool_output:
            prompt_parts.append(f"Resultado de herramienta:\n{tool_output}")

        llm_req = LLMRequest(
            prompt="\n\n".join(prompt_parts),
            system_instruction="Sintetiza el contexto y las memorias relevantes para la tarea.",
        )
        try:
            llm_resp = self._cognitive_engine.reasoning._adapter.generate(llm_req)
        except Exception as exc:
            err = str(exc)
            return self._build_result(
                request=request,
                success=False,
                status_name="FAILED",
                summary=f"Fallo recuperando contexto para '{request.objective}': {err}",
                final_output="",
                steps_history=steps,
                tools_used=tools_used,
                error_message=err,
                start_time=start_time,
            )

        if not llm_resp.success:
            err = llm_resp.error_message or "Fallo de inferencia LLM en MemoryAgent."
            return self._build_result(
                request=request,
                success=False,
                status_name="FAILED",
                summary=f"Fallo recuperando contexto para '{request.objective}': {err}",
                final_output="",
                steps_history=steps,
                tools_used=tools_used,
                error_message=err,
                start_time=start_time,
            )

        summary = f"Contexto recuperado para '{request.objective}': {llm_resp.text_output}"
        return self._build_result(
            request=request,
            success=True,
            status_name="COMPLETED",
            summary=summary,
            final_output=summary,
            steps_history=steps,
            tools_used=tools_used,
            data={
                "memory_snippets": retrieved_snippets,
                "llm_output": llm_resp.text_output,
                "model_name": llm_resp.model_name,
                "tool_output": tool_output,
            },
            start_time=start_time,
        )


class ValidationAgent(_BaseSpecializedAgent):
    """Agente especializado en validación y auditoría de resultados."""

    def __init__(
        self,
        agent_id: str = "agent_validation",
        cognitive_engine: Optional[CognitiveEngine] = None,
        tool_registry: Optional[ToolRegistry] = None,
        memory_engine: Optional[Any] = None,
    ):
        super().__init__(
            agent_type="validation",
            name="Validation Agent",
            description="Agente especializado en validación.",
            agent_id=agent_id,
            cognitive_engine=cognitive_engine,
            tool_registry=tool_registry,
            memory_engine=memory_engine,
        )

    def execute_task(self, request: AgentTaskRequest) -> AgentTaskResult:
        start_time = time.time()
        steps, tools_used, tool_output, tool_fail = self._run_optional_tool(request, start_time)
        if tool_fail is not None:
            return tool_fail

        output_text = str(request.parameters.get("output_text") or tool_output or request.objective)
        try:
            critique = self._cognitive_engine.critic.evaluate_output(output_text, request.objective)
        except Exception as exc:
            err = str(exc)
            return self._build_result(
                request=request,
                success=False,
                status_name="FAILED",
                summary=f"Error validando '{request.objective}': {err}",
                final_output="",
                steps_history=steps,
                tools_used=tools_used,
                error_message=err,
                start_time=start_time,
            )

        if critique.passed:
            summary = (
                f"Validación aprobada para '{request.objective}' "
                f"(quality={critique.quality_score:.2f}, risk={critique.risk_level})"
            )
            status_name = "COMPLETED"
        else:
            notes = "; ".join(critique.critique_notes) if critique.critique_notes else "Sin detalle."
            summary = f"Validación rechazada para '{request.objective}': {notes}"
            status_name = "FAILED"

        return self._build_result(
            request=request,
            success=critique.passed,
            status_name=status_name,
            summary=summary,
            final_output=summary,
            steps_history=steps,
            tools_used=tools_used,
            data={
                "passed": critique.passed,
                "quality_score": critique.quality_score,
                "coherence_score": critique.coherence_score,
                "risk_level": critique.risk_level,
                "critique_notes": list(critique.critique_notes),
            },
            error_message=None if critique.passed else summary,
            start_time=start_time,
        )
