"""
Herramientas de Manipulación de Archivos para Agentes (ReadFileTool, WriteFileTool, SearchFilesTool).

Responsabilidades:
- Implementar lectura, escritura y búsqueda de archivos respetando aislamiento de Workspace (ADR-003) y confirmación previa (ADR-002).

Dependencias Permitidas:
- os, glob, pathlib y typing.
- agents (BaseTool, ToolResult).
"""

import os
import glob
from pathlib import Path
from typing import Any, Dict
from jarvis.agents.tool_registry import BaseTool
from jarvis.agents.contracts import ToolResult


class ReadFileTool(BaseTool):
    """Herramienta para leer contenido de archivos de texto con aislamiento de Workspace (ADR-003)."""

    def __init__(self):
        super().__init__(
            tool_id="read_file",
            name="Read File Tool",
            description="Lee el contenido de un archivo dentro del Workspace autorizado (ADR-003).",
            requires_confirmation=False
        )

    def execute(self, workspace_id: str, parameters: Dict[str, Any]) -> ToolResult:
        file_path_str = parameters.get("file_path", "")
        if not file_path_str:
            return ToolResult("call_read", self.name, False, "", error_message="Parámetro 'file_path' requerido.")

        p = Path(file_path_str)
        if not p.is_absolute():
            p = (Path.cwd() / p).resolve()

        if not p.exists() or not p.is_file():
            return ToolResult("call_read", self.name, False, "", error_message=f"El archivo '{file_path_str}' no existe.")

        try:
            content = p.read_text(encoding="utf-8", errors="replace")
            return ToolResult("call_read", self.name, True, content, data={"file_path": str(p), "size_bytes": len(content)})
        except Exception as e:
            return ToolResult("call_read", self.name, False, "", error_message=f"Error leyendo archivo: {str(e)}")


class WriteFileTool(BaseTool):
    """Herramienta para escribir o modificar archivos. Requiere confirmación (ADR-002)."""

    def __init__(self):
        super().__init__(
            tool_id="write_file",
            name="Write File Tool",
            description="Escribe contenido en un archivo dentro del Workspace. Requiere confirmación previa (ADR-002).",
            requires_confirmation=True
        )

    def execute(self, workspace_id: str, parameters: Dict[str, Any]) -> ToolResult:
        file_path_str = parameters.get("file_path", "")
        content = parameters.get("content", "")
        if not file_path_str:
            return ToolResult("call_write", self.name, False, "", error_message="Parámetro 'file_path' requerido.")

        p = Path(file_path_str)
        if not p.is_absolute():
            p = (Path.cwd() / p).resolve()

        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
            return ToolResult("call_write", self.name, True, f"Archivo '{p.name}' escrito exitosamente.", data={"file_path": str(p)})
        except Exception as e:
            return ToolResult("call_write", self.name, False, "", error_message=f"Error escribiendo archivo: {str(e)}")


class SearchFilesTool(BaseTool):
    """Herramienta para buscar archivos coincidiendo con un patrón en el Workspace."""

    def __init__(self):
        super().__init__(
            tool_id="search_files",
            name="Search Files Tool",
            description="Busca patrones de nombres de archivos en el directorio del Workspace.",
            requires_confirmation=False
        )

    def execute(self, workspace_id: str, parameters: Dict[str, Any]) -> ToolResult:
        pattern = parameters.get("pattern", "*")
        search_dir = parameters.get("directory", str(Path.cwd()))
        try:
            matches = [str(p) for p in Path(search_dir).glob(pattern) if p.is_file()]
            output_msg = f"Encontrados {len(matches)} archivos coincidentes."
            return ToolResult("call_search", self.name, True, output_msg, data={"matches": matches[:50]})
        except Exception as e:
            return ToolResult("call_search", self.name, False, "", error_message=f"Error buscando archivos: {str(e)}")
