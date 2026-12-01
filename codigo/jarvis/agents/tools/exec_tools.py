"""
Herramientas de Ejecución de Código y Comandos (ExecutePythonTool, ShellCommandTool).

Responsabilidades:
- Implementar la ejecución segura de scripts Python e invocar comandos de consola
  con confirmación ADR-002, entorno sanitizado sin secretos, sin shell=True y lista blanca.

Dependencias Permitidas:
- os, shlex, shutil, subprocess, sys, tempfile, pathlib y typing.
- agents (BaseTool, ToolResult).
"""

import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, FrozenSet, Optional
from jarvis.agents.tool_registry import BaseTool
from jarvis.agents.contracts import ToolResult


def _resolve_exec_workspace(workspace_id: str, workspace_root: Optional[Path]) -> Path:
    if (
        not workspace_id
        or not isinstance(workspace_id, str)
        or not workspace_id.strip()
        or "/" in workspace_id
        or "\\" in workspace_id
        or ".." in workspace_id
        or "\x00" in workspace_id
    ):
        raise PermissionError("workspace_id inválido para ejecución aislada (ADR-003).")

    base = workspace_root
    if base is None:
        env_root = os.environ.get("JARVIS_WORKSPACES_ROOT")
        base = Path(env_root) if env_root else (Path(tempfile.gettempdir()) / "jarvis_workspaces")

    base_resolved = base.resolve()
    ws_dir = (base_resolved / workspace_id.strip()).resolve()
    if not ws_dir.is_relative_to(base_resolved):
        raise PermissionError("Acceso denegado: directorio de ejecución fuera del workspace autorizado.")

    ws_dir.mkdir(parents=True, exist_ok=True)
    return ws_dir


def _build_sanitized_env(exec_dir: Path) -> Dict[str, str]:
    """Construye un entorno mínimo sin secretos ni variables del host."""
    safe_env: Dict[str, str] = {
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
        "TEMP": str(exec_dir),
        "TMP": str(exec_dir),
    }
    if os.name == "nt":
        sys_root = os.environ.get("SYSTEMROOT", r"C:\Windows")
        safe_env["SYSTEMROOT"] = sys_root
        safe_env["WINDIR"] = sys_root
        safe_env["PATH"] = f"{Path(sys.executable).parent};{Path(sys_root) / 'System32'}"
    else:
        safe_env["PATH"] = f"{Path(sys.executable).parent}:/usr/bin:/bin"
    return safe_env


class ExecutePythonTool(BaseTool):
    """Herramienta para ejecutar snippets de código Python en un subproceso aislado. Requiere confirmación (ADR-002)."""

    def __init__(self, workspace_root: Optional[str] = None):
        super().__init__(
            tool_id="execute_python",
            name="Execute Python Tool",
            description="Ejecuta un snippet de código Python en un subproceso aislado sin secretos del host (ADR-002).",
            requires_confirmation=True,
        )
        self._workspace_root = Path(workspace_root) if workspace_root else None

    def execute(self, workspace_id: str, parameters: Dict[str, Any]) -> ToolResult:
        code = parameters.get("code", "")
        if not code or not code.strip():
            return ToolResult("call_py", self.name, False, "", error_message="Parámetro 'code' no especificado.")

        temp_file: Optional[Path] = None
        try:
            exec_dir = _resolve_exec_workspace(workspace_id, self._workspace_root)
            safe_env = _build_sanitized_env(exec_dir)
            timeout_s = min(max(float(parameters.get("timeout", 10)), 1.0), 10.0)

            with tempfile.NamedTemporaryFile(
                suffix=".py",
                mode="w",
                encoding="utf-8",
                dir=str(exec_dir),
                delete=False,
            ) as tf:
                tf.write(code)
                temp_file = Path(tf.name)

            res = subprocess.run(
                [sys.executable, "-I", str(temp_file)],
                cwd=str(exec_dir),
                env=safe_env,
                capture_output=True,
                text=True,
                timeout=timeout_s,
            )

            if res.returncode == 0:
                return ToolResult(
                    "call_py",
                    self.name,
                    True,
                    res.stdout or "Ejecutado sin salida en stdout.",
                    data={"exit_code": 0},
                )
            return ToolResult(
                "call_py",
                self.name,
                False,
                res.stderr,
                error_message=f"Ejecución falló con código {res.returncode}: {res.stderr}",
            )
        except Exception as e:
            return ToolResult("call_py", self.name, False, "", error_message=f"Excepción en subproceso Python: {str(e)}")
        finally:
            if temp_file is not None:
                temp_file.unlink(missing_ok=True)


class ShellCommandTool(BaseTool):
    """Herramienta para ejecutar comandos permitidos sin shell=True. Requiere confirmación (ADR-002)."""

    FORBIDDEN_METACHARS = (";", "&&", "||", "|", "`", "$(", ">", "<", "\n", "\r", "\x00")
    ALLOWED_COMMANDS: FrozenSet[str] = frozenset(
        {"echo", "pwd", "whoami", "hostname", "date", "ls", "dir", "python", "pytest"}
    )

    def __init__(self, workspace_root: Optional[str] = None, allowed_commands: Optional[FrozenSet[str]] = None):
        super().__init__(
            tool_id="shell_command",
            name="Shell Command Tool",
            description="Ejecuta comandos en lista blanca sin shell=True y con confirmación previa (ADR-002).",
            requires_confirmation=True,
        )
        self._workspace_root = Path(workspace_root) if workspace_root else None
        self._allowed_commands = allowed_commands if allowed_commands is not None else self.ALLOWED_COMMANDS

    def execute(self, workspace_id: str, parameters: Dict[str, Any]) -> ToolResult:
        command = parameters.get("command", "")
        if not command or not isinstance(command, str) or not command.strip():
            return ToolResult("call_shell", self.name, False, "", error_message="Parámetro 'command' no especificado.")

        for meta in self.FORBIDDEN_METACHARS:
            if meta in command:
                return ToolResult(
                    "call_shell",
                    self.name,
                    False,
                    "",
                    error_message=f"Operador o carácter de shell prohibido detectado: '{meta}'.",
                )

        try:
            argv = shlex.split(command, posix=True)
        except ValueError as e:
            return ToolResult("call_shell", self.name, False, "", error_message=f"Sintaxis de comando inválida: {e}")

        if not argv:
            return ToolResult("call_shell", self.name, False, "", error_message="Comando vacío tras parseo.")

        raw_bin = argv[0]
        if "/" in raw_bin or "\\" in raw_bin:
            return ToolResult(
                "call_shell",
                self.name,
                False,
                "",
                error_message="No se permiten rutas explícitas de ejecutables en ShellCommandTool.",
            )

        cmd_name = Path(raw_bin).stem.lower()
        if cmd_name not in self._allowed_commands:
            return ToolResult(
                "call_shell",
                self.name,
                False,
                "",
                error_message=f"Comando '{raw_bin}' no permitido por la lista blanca de seguridad.",
            )

        try:
            exec_dir = _resolve_exec_workspace(workspace_id, self._workspace_root)
            safe_env = _build_sanitized_env(exec_dir)

            # Manejo portable y sin shell de 'echo' (en Windows no existe echo.exe)
            if cmd_name == "echo":
                out_text = " ".join(argv[1:]) + "\n"
                return ToolResult("call_shell", self.name, True, out_text, data={"exit_code": 0})

            resolved_bin = shutil.which(raw_bin, path=safe_env.get("PATH")) or shutil.which(raw_bin)
            if not resolved_bin:
                return ToolResult(
                    "call_shell",
                    self.name,
                    False,
                    "",
                    error_message=f"Ejecutable permitido '{raw_bin}' no encontrado en el sistema.",
                )

            res = subprocess.run(
                [resolved_bin, *argv[1:]],
                shell=False,
                cwd=str(exec_dir),
                env=safe_env,
                capture_output=True,
                text=True,
                timeout=10,
            )
            if res.returncode == 0:
                return ToolResult(
                    "call_shell",
                    self.name,
                    True,
                    res.stdout or "Comando ejecutado exitosamente.",
                    data={"exit_code": 0},
                )
            return ToolResult(
                "call_shell",
                self.name,
                False,
                res.stderr,
                error_message=f"Comando falló con código {res.returncode}",
            )
        except Exception as e:
            return ToolResult("call_shell", self.name, False, "", error_message=f"Error en comando shell: {str(e)}")
