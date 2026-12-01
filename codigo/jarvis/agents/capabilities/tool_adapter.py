"""
Adaptador oficial BaseTool -> BaseCapability (TASK-C3 + ToolCache Fase H).
Permite ejecutar cualquier herramienta heredada bajo CapabilitySandbox, ADR-002 y caché por workspace.
"""

import json
from typing import Any, Optional
from jarvis.agents.contracts import AgentTaskRequest
from jarvis.agents.tool_registry import BaseTool
from .base import BaseCapability
from .contracts import CapabilityResult

_CACHEABLE_TOOL_IDS = frozenset({"read_file", "search_files", "json_tool", "markdown_tool"})
_INVALIDATING_TOOL_IDS = frozenset({"write_file"})


class ToolCapabilityAdapter(BaseCapability):
    """Expone una BaseTool como BaseCapability gobernada por CapabilitySandbox, ADR-002 y ToolCache."""

    def __init__(self, tool: BaseTool, tool_cache: Optional[Any] = None):
        if tool is None or not tool.tool_id:
            raise ValueError("tool debe ser una instancia válida de BaseTool con tool_id.")
        self._tool = tool
        self._tool_cache = tool_cache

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
        cache_key = None
        if self._tool_cache is not None and self._tool.tool_id in _CACHEABLE_TOOL_IDS:
            cache_key = f"tool:{self._tool.tool_id}:{json.dumps(params, sort_keys=True, default=str)}"
            cached = self._tool_cache.get_scoped(workspace_id, cache_key)
            if cached is not None:
                return cached

        tool_res = self._tool.execute(workspace_id, params)
        err_msg = None if tool_res.success else (tool_res.error_message or f"Fallo en herramienta '{self._tool.tool_id}'.")
        cap_res = CapabilityResult(
            success=tool_res.success,
            output_text=tool_res.output_text,
            error_message=err_msg,
            data={
                "tool_id": self._tool.tool_id,
                "tool_name": self._tool.name,
                "result": dict(tool_res.data) if isinstance(tool_res.data, dict) else {},
            },
        )
        if self._tool_cache is not None:
            if self._tool.tool_id in _INVALIDATING_TOOL_IDS and cap_res.success:
                self._tool_cache.invalidate_workspace(workspace_id)
            elif cache_key is not None and cap_res.success:
                self._tool_cache.put_scoped(workspace_id, cache_key, cap_res)
        return cap_res
