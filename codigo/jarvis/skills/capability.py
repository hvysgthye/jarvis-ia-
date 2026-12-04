"""
Adaptador de ejecución para Skills declarativas bajo CapabilitySandbox (BaseCapability).
"""

from typing import Optional
from jarvis.adapters.contracts import LLMRequest
from jarvis.agents.capabilities.base import BaseCapability
from jarvis.agents.capabilities.contracts import CapabilityResult
from jarvis.agents.contracts import AgentTaskRequest
from jarvis.agents.tool_registry import ToolRegistry
from jarvis.cognition.engine import CognitiveEngine
from .contracts import DeclarativeSkillSpec


class SkillExecutionCapability(BaseCapability):
    """Expone una DeclarativeSkillSpec como BaseCapability gobernada por sandbox y ADR-002."""

    def __init__(
        self,
        spec: DeclarativeSkillSpec,
        cognitive_engine: Optional[CognitiveEngine] = None,
        tool_registry: Optional[ToolRegistry] = None,
    ):
        self._spec = spec
        self._cognitive_engine = cognitive_engine
        self._tool_registry = tool_registry

    @property
    def capability_name(self) -> str:
        return f"skill:{self._spec.name}"

    @property
    def requires_confirmation(self) -> bool:
        return bool(self._spec.requires_confirmation)

    @property
    def spec(self) -> DeclarativeSkillSpec:
        return self._spec

    def execute(self, request: AgentTaskRequest) -> CapabilityResult:
        params = dict(request.parameters or {})
        tool_id = params.get("tool_id")
        tool_output = ""
        if tool_id and self._tool_registry is not None:
            if self._spec.allowed_tools and str(tool_id) not in self._spec.allowed_tools:
                return CapabilityResult(
                    success=False,
                    output_text="",
                    error_message=f"Herramienta '{tool_id}' no permitida por skill '{self._spec.name}'.",
                )
            tool = self._tool_registry.validate_tool_access(
                str(tool_id), list(request.execution_context.permitted_tools or self._spec.allowed_tools)
            )
            tool_params = dict(params.get("tool_params") or {})
            tool_res = tool.execute(request.execution_context.workspace_id, tool_params)
            if not tool_res.success:
                return CapabilityResult(
                    success=False,
                    output_text=tool_res.output_text,
                    error_message=tool_res.error_message or f"Fallo ejecutando tool '{tool_id}' en skill.",
                )
            tool_output = tool_res.output_text

        cog = self._cognitive_engine
        extra_meta = {}
        if cog is not None and getattr(getattr(cog, "reasoning", None), "_adapter", None) is not None:
            snippets = tuple(getattr(request.execution_context, "active_memory_snippets", ()) or ())
            mem_section = ("\nMemorias relevantes:\n" + "\n".join(f"- {s}" for s in snippets[:5])) if snippets else ""
            prompt = (
                f"Skill: {self._spec.name}\n"
                f"Instrucciones:\n{self._spec.instructions}\n\n"
                f"Objetivo del usuario: {request.objective}\n"
                f"{mem_section}"
            )
            if tool_output:
                prompt += f"\nSalida de herramienta:\n{tool_output}\n"
            llm_resp = cog.reasoning._adapter.generate(
                LLMRequest(
                    prompt=prompt,
                    system_instruction=f"Ejecuta la skill '{self._spec.name}' siguiendo estrictamente sus instrucciones en español.",
                    workspace_id=request.execution_context.workspace_id,
                )
            )
            if not llm_resp.success:
                return CapabilityResult(
                    success=False,
                    output_text="",
                    error_message=llm_resp.error_message or f"Fallo LLM en skill '{self._spec.name}'.",
                )
            output_text = llm_resp.text_output or tool_output or f"Skill '{self._spec.name}' ejecutada."
            extra_meta = {
                "provider_name": getattr(llm_resp, "provider_name", "skill_engine"),
                "model_name": getattr(llm_resp, "model_name", ""),
                "cost_usd": getattr(llm_resp, "estimated_cost_usd", 0.0),
            }
        else:
            output_text = tool_output or f"Skill '{self._spec.name}' aplicada sobre '{request.objective}'."

        result_data = {"skill_name": self._spec.name, "skill_id": self._spec.skill_id}
        result_data.update(extra_meta)
        return CapabilityResult(
            success=True,
            output_text=output_text,
            data=result_data,
        )
