"""
Registro y Catálogo de Herramientas (ToolRegistry) del Subsistema de Agentes.

Responsabilidades:
- Definir la clase base abstracta BaseTool.
- Implementar el registro, búsqueda, validación y restricción de herramientas por permisos de la Task.

Dependencias Permitidas:
- abc y typing nativos de Python.
- .contracts (ToolResult) y .exceptions (AgentToolError).

Dependencias Prohibidas:
- Dependencias con Core, Gateway, Memory o herramientas externas reales.
"""

from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional
from .contracts import ToolResult
from .exceptions import AgentToolError, AgentWorkspaceViolation


class BaseTool(ABC):
    """Clase base abstracta inmutable para herramientas autorizadas del sistema."""

    def __init__(self, tool_id: str, name: str, description: str, requires_confirmation: bool = False):
        self._tool_id = tool_id
        self._name = name
        self._description = description
        self._requires_confirmation = requires_confirmation

    @property
    def tool_id(self) -> str:
        return self._tool_id

    @property
    def name(self) -> str:
        return self._name

    @property
    def description(self) -> str:
        return self._description

    @property
    def requires_confirmation(self) -> bool:
        return self._requires_confirmation

    @abstractmethod
    def execute(self, workspace_id: str, parameters: Dict[str, Any]) -> ToolResult:
        """Ejecuta la herramienta de forma determinista para un workspace específico."""
        pass


class ToolRegistry:
    """Registro y catálogo de herramientas autorizadas para el subsistema de agentes."""

    def __init__(self):
        self._tools: Dict[str, BaseTool] = {}

    def register(self, tool: BaseTool) -> None:
        """Registra una herramienta en el catálogo global."""
        if not tool or not tool.tool_id:
            raise AgentToolError("Instancia de herramienta inválida.")
        self._tools[tool.tool_id] = tool

    def get_tool(self, tool_id: str) -> Optional[BaseTool]:
        """Obtiene una herramienta por su ID."""
        return self._tools.get(tool_id)

    def get_authorized_tools(self, permitted_tool_ids: List[str]) -> List[BaseTool]:
        """Obtiene únicamente las herramientas explícitamente autorizadas para una Task."""
        authorized = []
        for tid in permitted_tool_ids:
            tool = self._tools.get(tid)
            if tool:
                authorized.append(tool)
        return authorized

    def validate_tool_access(self, tool_id: str, permitted_tool_ids: List[str]) -> BaseTool:
        """Verifica que una herramienta exista y esté en la lista permitida."""
        if tool_id not in permitted_tool_ids:
            raise AgentToolError(
                f"La herramienta '{tool_id}' no está autorizada para esta Task.",
                details={"permitted_tools": permitted_tool_ids}
            )
        tool = self.get_tool(tool_id)
        if not tool:
            raise AgentToolError(f"La herramienta '{tool_id}' no se encuentra registrada en el sistema.")
        return tool
