"""
Herramientas de Procesamiento de Datos (JsonTool, MarkdownTool).

Responsabilidades:
- Implementar validación y manipulación determinista de JSON y Markdown.

Dependencias Permitidas:
- json, re y typing.
- agents (BaseTool, ToolResult).
"""

import json
import re
from typing import Any, Dict
from jarvis.agents.tool_registry import BaseTool
from jarvis.agents.contracts import ToolResult


class JsonTool(BaseTool):
    """Herramienta para parsear, formatear y validar estructuras JSON."""

    def __init__(self):
        super().__init__(
            tool_id="json_tool",
            name="JSON Processing Tool",
            description="Parsea, valida y formatea cadenas JSON de forma determinista.",
            requires_confirmation=False
        )

    def execute(self, workspace_id: str, parameters: Dict[str, Any]) -> ToolResult:
        action = parameters.get("action", "parse")
        json_str = parameters.get("json_string", "")

        if not json_str:
            return ToolResult("call_json", self.name, False, "", error_message="Parámetro 'json_string' no especificado.")

        try:
            parsed = json.loads(json_str)
            if action == "format":
                formatted = json.dumps(parsed, indent=2, ensure_ascii=False)
                return ToolResult("call_json", self.name, True, formatted, data={"parsed": parsed})
            else:
                return ToolResult("call_json", self.name, True, "JSON válido parseado exitosamente.", data={"parsed": parsed})
        except Exception as e:
            return ToolResult("call_json", self.name, False, "", error_message=f"Error parseando JSON: {str(e)}")


class MarkdownTool(BaseTool):
    """Herramienta para procesar y estructurar textos en formato Markdown."""

    def __init__(self):
        super().__init__(
            tool_id="markdown_tool",
            name="Markdown Processing Tool",
            description="Extrae secciones, títulos y estructuración de texto Markdown.",
            requires_confirmation=False
        )

    def execute(self, workspace_id: str, parameters: Dict[str, Any]) -> ToolResult:
        content = parameters.get("content", "")
        if not content:
            return ToolResult("call_md", self.name, False, "", error_message="Parámetro 'content' no especificado.")

        headers = re.findall(r"^(#+\s+.*)$", content, flags=re.MULTILINE)
        output_msg = f"Markdown procesado. Encontrados {len(headers)} encabezados."
        return ToolResult("call_md", self.name, True, output_msg, data={"headers": headers})
