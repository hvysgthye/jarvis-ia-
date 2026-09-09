"""
Herramientas de Ejecución de Código y Comandos (ExecutePythonTool, ShellCommandTool).

Responsabilidades:
- Implementar la ejecución segura de scripts Python e invocar comandos de consola con aislamiento y confirmación (ADR-002).

Dependencias Permitidas:
- subprocess, sys, tempfile y typing.
- agents (BaseTool, ToolResult).
"""

import sys
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict
from jarvis.agents.tool_registry import BaseTool
from jarvis.agents.contracts import ToolResult


class ExecutePythonTool(BaseTool):
    """Herramienta para ejecutar snippets de código Python en un proceso aislado."""

    def __init__(self):
        super().__init__(
            tool_id="execute_python",
            name="Execute Python Tool",
            description="Ejecuta un snippet de código Python en un subproceso aislado.",
            requires_confirmation=False
        )

    def execute(self, workspace_id: str, parameters: Dict[str, Any]) -> ToolResult:
        code = parameters.get("code", "")
        if not code or not code.strip():
            return ToolResult("call_py", self.name, False, "", error_message="Parámetro 'code' no especificado.")

        try:
            with tempfile.NamedTemporaryFile(suffix=".py", mode="w", encoding="utf-8", delete=False) as tf:
                tf.write(code)
                temp_file = tf.name

            res = subprocess.run(
                [sys.executable, temp_file],
                capture_output=True,
                text=True,
                timeout=10
            )

            Path(temp_file).unlink(missing_ok=True)

            if res.returncode == 0:
                return ToolResult("call_py", self.name, True, res.stdout or "Ejecutado sin salida en stdout.", data={"exit_code": 0})
            else:
                return ToolResult("call_py", self.name, False, res.stderr, error_message=f"Ejecución falló con código {res.returncode}: {res.stderr}")
        except Exception as e:
            return ToolResult("call_py", self.name, False, "", error_message=f"Excepción en subproceso Python: {str(e)}")


class ShellCommandTool(BaseTool):
    """Herramienta para ejecutar comandos de consola en subproceso. Requiere confirmación (ADR-002)."""

    def __init__(self):
        super().__init__(
            tool_id="shell_command",
            name="Shell Command Tool",
            description="Ejecuta un comando de consola en subproceso. Requiere confirmación previa (ADR-002).",
            requires_confirmation=True
        )

    def execute(self, workspace_id: str, parameters: Dict[str, Any]) -> ToolResult:
        command = parameters.get("command", "")
        if not command or not command.strip():
            return ToolResult("call_shell", self.name, False, "", error_message="Parámetro 'command' no especificado.")

        try:
            res = subprocess.run(
                command,
                shell=True,
                capture_output=True,
                text=True,
                timeout=10
            )
            if res.returncode == 0:
                return ToolResult("call_shell", self.name, True, res.stdout or "Comando ejecutado exitosamente.", data={"exit_code": 0})
            else:
                return ToolResult("call_shell", self.name, False, res.stderr, error_message=f"Comando falló con código {res.returncode}")
        except Exception as e:
            return ToolResult("call_shell", self.name, False, "", error_message=f"Error en comando shell: {str(e)}")
