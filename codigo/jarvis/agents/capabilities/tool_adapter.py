"""
Adaptador oficial BaseTool -> BaseCapability (TASK-C3).
Permite ejecutar cualquier herramienta heredada bajo CapabilitySandbox y gobernanza ADR-002 unificada.
"""

from jarvis.agents.contracts import AgentTaskRequest
from jarvis.agents.tool_registry import BaseTool
from .base import BaseCapability
from .contracts import CapabilityResult


class ToolCapabilityAdapter(BaseCapability):
    """Expone una BaseTool como BaseCapability gobernada por CapabilitySandbox y ADR-002."""

    def __init__(self, tool: BaseTool):
        if tool is None or not tool.tool_id:
            raise ValueError("tool debe ser una instancia válida de BaseTool con tool_id.")
        self._tool = tool

    @property
    def capability_name(self) -> str:
        return self._tool.tool_id

    @property
    def requires_confirmation(self) -> bool:
        return bool(self._tool.requires_confirmation)

    @property
    def wrapped_tool(self) -> BaseTool:
        return self._tool

    def execute(self, request: AgentTaskRequest) -> CapabilityResult:
        workspace_id = request.execution_context.workspace_id
        params = dict(request.parameters or {})
        tool_res = self._tool.execute(workspace_id, params)
        err_msg = None if tool_res.success else (tool_res.error_message or f"Fallo en herramienta '{self._tool.tool_id}'.")
        return CapabilityResult(
            success=tool_res.success,
            output_text=tool_res.output_text,
            error_message=err_msg,
            data={
                "tool_id": self._tool.tool_id,
                "tool_name": self._tool.name,
                "result": dict(tool_res.data) if isinstance(tool_res.data, dict) else {},
            },
        )
