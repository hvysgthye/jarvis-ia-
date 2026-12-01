"""
Herramientas de Manipulación de Archivos para Agentes (ReadFileTool, WriteFileTool, SearchFilesTool).

Responsabilidades:
- Implementar lectura, escritura y búsqueda de archivos confinadas estrictamente
  al directorio del Workspace autorizado (ADR-003) con protección anti-traversal y anti-symlinks.

Dependencias Permitidas:
- os, pathlib y typing.
- agents (BaseTool, ToolResult).
"""

import os
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from jarvis.agents.tool_registry import BaseTool
from jarvis.agents.contracts import ToolResult


def _resolve_workspace_root(workspace_id: str, workspace_root: Optional[Path]) -> Path:
    if (
        not workspace_id
        or not isinstance(workspace_id, str)
        or not workspace_id.strip()
        or "/" in workspace_id
        or "\\" in workspace_id
        or ".." in workspace_id
        or "\x00" in workspace_id
    ):
        raise PermissionError("workspace_id inválido para acceso a archivos (ADR-003).")

    base = workspace_root
    if base is None:
        env_root = os.environ.get("JARVIS_WORKSPACES_ROOT")
        base = Path(env_root) if env_root else (Path.cwd() / "workspaces")

    base_resolved = base.resolve()
    ws_base = (base_resolved / workspace_id.strip()).resolve()
    if not ws_base.is_relative_to(base_resolved):
        raise PermissionError("Acceso denegado: workspace fuera del directorio raíz permitido (ADR-003).")
    return ws_base


def _resolve_workspace_path(workspace_id: str, raw_path: str, workspace_root: Optional[Path]) -> Tuple[Path, Path]:
    ws_base = _resolve_workspace_root(workspace_id, workspace_root)
    if not raw_path or "\x00" in raw_path:
        raise PermissionError("Ruta de archivo inválida.")

    candidate = Path(raw_path)
    resolved = candidate.resolve() if candidate.is_absolute() else (ws_base / candidate).resolve()

    if not resolved.is_relative_to(ws_base):
        raise PermissionError(
            f"Acceso denegado: ruta '{raw_path}' fuera del workspace autorizado '{workspace_id}' (ADR-003)."
        )
    return ws_base, resolved


class ReadFileTool(BaseTool):
    """Herramienta para leer contenido de archivos de texto con aislamiento estricto de Workspace (ADR-003)."""

    def __init__(self, workspace_root: Optional[str] = None):
        super().__init__(
            tool_id="read_file",
            name="Read File Tool",
            description="Lee el contenido de un archivo dentro del Workspace autorizado (ADR-003).",
            requires_confirmation=False,
        )
        self._workspace_root = Path(workspace_root) if workspace_root else None

    def execute(self, workspace_id: str, parameters: Dict[str, Any]) -> ToolResult:
        file_path_str = parameters.get("file_path", "")
        if not file_path_str:
            return ToolResult("call_read", self.name, False, "", error_message="Parámetro 'file_path' requerido.")

        try:
            _, p = _resolve_workspace_path(workspace_id, file_path_str, self._workspace_root)
        except PermissionError as e:
            return ToolResult("call_read", self.name, False, "", error_message=str(e))

        if not p.exists() or not p.is_file():
            return ToolResult("call_read", self.name, False, "", error_message=f"El archivo '{file_path_str}' no existe.")

        try:
            content = p.read_text(encoding="utf-8", errors="replace")
            return ToolResult("call_read", self.name, True, content, data={"file_path": str(p), "size_bytes": len(content)})
        except Exception as e:
            return ToolResult("call_read", self.name, False, "", error_message=f"Error leyendo archivo: {str(e)}")


class WriteFileTool(BaseTool):
    """Herramienta para escribir o modificar archivos dentro del Workspace. Requiere confirmación (ADR-002)."""

    def __init__(self, workspace_root: Optional[str] = None):
        super().__init__(
            tool_id="write_file",
            name="Write File Tool",
            description="Escribe contenido en un archivo dentro del Workspace. Requiere confirmación previa (ADR-002).",
            requires_confirmation=True,
        )
        self._workspace_root = Path(workspace_root) if workspace_root else None

    def execute(self, workspace_id: str, parameters: Dict[str, Any]) -> ToolResult:
        file_path_str = parameters.get("file_path", "")
        content = parameters.get("content", "")
        if not file_path_str:
            return ToolResult("call_write", self.name, False, "", error_message="Parámetro 'file_path' requerido.")

        try:
            _, p = _resolve_workspace_path(workspace_id, file_path_str, self._workspace_root)
        except PermissionError as e:
            return ToolResult("call_write", self.name, False, "", error_message=str(e))

        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
            return ToolResult("call_write", self.name, True, f"Archivo '{p.name}' escrito exitosamente.", data={"file_path": str(p)})
        except Exception as e:
            return ToolResult("call_write", self.name, False, "", error_message=f"Error escribiendo archivo: {str(e)}")


class SearchFilesTool(BaseTool):
    """Herramienta para buscar archivos coincidiendo con un patrón confinado al Workspace."""

    def __init__(self, workspace_root: Optional[str] = None):
        super().__init__(
            tool_id="search_files",
            name="Search Files Tool",
            description="Busca patrones de nombres de archivos en el directorio del Workspace.",
            requires_confirmation=False,
        )
        self._workspace_root = Path(workspace_root) if workspace_root else None

    def execute(self, workspace_id: str, parameters: Dict[str, Any]) -> ToolResult:
        pattern = parameters.get("pattern", "*")
        if not isinstance(pattern, str) or ".." in pattern or "\x00" in pattern or pattern.startswith(("/", "\\")):
            return ToolResult("call_search", self.name, False, "", error_message="Patrón de búsqueda no permitido.")

        try:
            ws_base = _resolve_workspace_root(workspace_id, self._workspace_root)
            raw_dir = parameters.get("directory")
            if raw_dir:
                _, search_path = _resolve_workspace_path(workspace_id, str(raw_dir), self._workspace_root)
            else:
                search_path = ws_base

            if not search_path.exists() or not search_path.is_dir():
                return ToolResult("call_search", self.name, True, "Encontrados 0 archivos coincidentes.", data={"matches": []})

            matches = []
            for candidate in search_path.glob(pattern):
                resolved_cand = candidate.resolve()
                if resolved_cand.is_relative_to(ws_base) and resolved_cand.is_file():
                    matches.append(str(resolved_cand))

            output_msg = f"Encontrados {len(matches)} archivos coincidentes."
            return ToolResult("call_search", self.name, True, output_msg, data={"matches": matches[:50]})
        except PermissionError as e:
            return ToolResult("call_search", self.name, False, "", error_message=str(e))
        except Exception as e:
            return ToolResult("call_search", self.name, False, "", error_message=f"Error buscando archivos: {str(e)}")
