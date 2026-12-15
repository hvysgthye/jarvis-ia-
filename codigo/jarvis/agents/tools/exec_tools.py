"""
Herramientas de Ejecución de Código y Comandos (ExecutePythonTool, ShellCommandTool).

Responsabilidades:
- Enrutar obligatoriamente toda ejecución de Python y comandos permitidos a través de
  `LocalToolSandbox` (ADR-031), eliminando cualquier vía paralela `subprocess.run`.
- Aplicar confirmación ADR-002, aislamiento de workspace, bloqueo de flags peligrosos de Python,
  entorno saneado sin secretos y aislamiento de red/filesystem bajo `SandboxIsolationBackend`.
"""

import os
import shlex
import shutil
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any, Dict, FrozenSet, Optional

from jarvis.agents.contracts import SandboxExecutionRequest, ToolResult
from jarvis.agents.tool_registry import BaseTool
from jarvis.agents.tool_sandbox import LocalToolSandbox, SandboxViolationError, _WIN_DIR_SWITCH_RE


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


class ExecutePythonTool(BaseTool):
    """Herramienta para ejecutar snippets de código Python exclusivamente vía `LocalToolSandbox` (ADR-002 / ADR-031)."""

    def __init__(
        self,
        workspace_root: Optional[str] = None,
        sandbox: Optional[LocalToolSandbox] = None,
    ):
        super().__init__(
            tool_id="execute_python",
            name="Execute Python Tool",
            description="Ejecuta un snippet de código Python en LocalToolSandbox sin secretos del host (ADR-002/ADR-031).",
            requires_confirmation=True,
        )
        self._workspace_root = Path(workspace_root) if workspace_root else None
        self._sandbox: LocalToolSandbox = sandbox or LocalToolSandbox()

    @property
    def sandbox(self) -> LocalToolSandbox:
        return self._sandbox

    def execute(self, workspace_id: str, parameters: Dict[str, Any]) -> ToolResult:
        code = parameters.get("code", "")
        if not code or not isinstance(code, str) or not code.strip():
            return ToolResult("call_py", self.name, False, "", error_message="Parámetro 'code' no especificado.")

        user_id = str(parameters.get("user_id") or "sandbox_exec").strip() or "sandbox_exec"
        privacy_scope = str(parameters.get("privacy_scope") or "LOCAL_ONLY").strip().upper()
        offline_mode = bool(parameters.get("offline_mode", privacy_scope == "LOCAL_ONLY"))

        temp_file: Optional[Path] = None
        try:
            exec_dir = _resolve_exec_workspace(workspace_id, self._workspace_root)
            timeout_s = min(max(float(parameters.get("timeout", 10)), 0.2), 10.0)
            self._sandbox.register_workspace_root(workspace_id, user_id, str(exec_dir))

            with tempfile.NamedTemporaryFile(
                suffix=".py",
                mode="w",
                encoding="utf-8",
                dir=str(exec_dir),
                delete=False,
            ) as tf:
                tf.write(code)
                temp_file = Path(tf.name)

            req = SandboxExecutionRequest(
                request_id=f"py_{uuid.uuid4().hex[:12]}",
                workspace_id=workspace_id,
                user_id=user_id,
                tool_name=self.tool_id,
                argv=(sys.executable, temp_file.name),
                target_path=temp_file.name,
                privacy_scope=privacy_scope,
                offline_mode=offline_mode,
                timeout_s=timeout_s,
            )
            res = self._sandbox.run_whitelisted_command(req)

            if res.allowed and res.exit_code == 0:
                return ToolResult(
                    "call_py",
                    self.name,
                    True,
                    res.stdout or "Ejecutado sin salida en stdout.",
                    data={
                        "exit_code": 0,
                        "sandbox_verdict": res.verdict,
                        "isolation_backend": self._sandbox.isolation_backend.backend_name,
                    },
                )
            err_detail = res.error or res.stderr or f"Bloqueado por sandbox ({res.verdict})"
            return ToolResult(
                "call_py",
                self.name,
                False,
                res.stderr,
                data={
                    "exit_code": res.exit_code,
                    "sandbox_verdict": res.verdict,
                    "isolation_backend": self._sandbox.isolation_backend.backend_name,
                },
                error_message=f"Ejecución falló ({res.verdict}, código {res.exit_code}): {err_detail}",
            )
        except SandboxViolationError as exc:
            return ToolResult(
                "call_py",
                self.name,
                False,
                "",
                data={"sandbox_verdict": exc.verdict},
                error_message=f"Violación de sandbox ({exc.verdict}): {exc}",
            )
        except Exception as exc:
            return ToolResult(
                "call_py",
                self.name,
                False,
                "",
                error_message=f"Excepción en subproceso Python: {exc}",
            )
        finally:
            if temp_file is not None:
                temp_file.unlink(missing_ok=True)


class ShellCommandTool(BaseTool):
    """Herramienta para ejecutar comandos en lista blanca exclusivamente vía `LocalToolSandbox` (ADR-002 / ADR-031)."""

    FORBIDDEN_METACHARS = (";", "&&", "||", "|", "`", "$(", ">", "<", "\n", "\r", "\x00")
    ALLOWED_COMMANDS: FrozenSet[str] = frozenset(
        {"echo", "pwd", "whoami", "hostname", "date", "ls", "dir", "python", "pytest"}
    )

    def __init__(
        self,
        workspace_root: Optional[str] = None,
        allowed_commands: Optional[FrozenSet[str]] = None,
        sandbox: Optional[LocalToolSandbox] = None,
    ):
        super().__init__(
            tool_id="shell_command",
            name="Shell Command Tool",
            description="Ejecuta comandos en lista blanca vía LocalToolSandbox sin shell=True (ADR-002/ADR-031).",
            requires_confirmation=True,
        )
        self._workspace_root = Path(workspace_root) if workspace_root else None
        self._allowed_commands = allowed_commands if allowed_commands is not None else self.ALLOWED_COMMANDS
        if sandbox is not None:
            self._sandbox = sandbox
        else:
            self._sandbox = LocalToolSandbox(
                allowed_executables=set(self._allowed_commands) | {"python", "python3"}
            )

    @property
    def sandbox(self) -> LocalToolSandbox:
        return self._sandbox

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
        except ValueError as exc:
            return ToolResult("call_shell", self.name, False, "", error_message=f"Sintaxis de comando inválida: {exc}")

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

        user_id = str(parameters.get("user_id") or "sandbox_shell").strip() or "sandbox_shell"
        privacy_scope = str(parameters.get("privacy_scope") or "LOCAL_ONLY").strip().upper()
        offline_mode = bool(parameters.get("offline_mode", privacy_scope == "LOCAL_ONLY"))

        try:
            exec_dir = _resolve_exec_workspace(workspace_id, self._workspace_root)
            self._sandbox.register_workspace_root(workspace_id, user_id, str(exec_dir))

            # Manejo portable y sin shell de 'echo' (en Windows no existe echo.exe)
            if cmd_name == "echo":
                out_text = " ".join(argv[1:]) + "\n"
                return ToolResult(
                    "call_shell",
                    self.name,
                    True,
                    out_text,
                    data={"exit_code": 0, "sandbox_verdict": "ALLOWED_OK"},
                )

            if cmd_name in ("ls", "dir"):
                # Validar fail-closed todas las rutas posicionales antes de buscar el binario
                for pos_arg in argv[1:]:
                    stripped = pos_arg.strip()
                    if not stripped or stripped.startswith("-"):
                        continue
                    if cmd_name == "dir" and _WIN_DIR_SWITCH_RE.match(stripped):
                        continue
                    self._sandbox.resolve_safe_path(workspace_id, user_id, stripped, must_exist=False)

            if cmd_name in ("python", "python3"):
                resolved_argv = (sys.executable, *argv[1:])
            elif cmd_name == "pytest":
                # LocalToolSandbox forzará `[sys.executable, "-m", "pytest", ...]` con audit hook activo
                resolved_argv = ("pytest", *argv[1:])
            else:
                resolved_bin = shutil.which(raw_bin)
                if not resolved_bin:
                    return ToolResult(
                        "call_shell",
                        self.name,
                        False,
                        "",
                        error_message=f"Ejecutable permitido '{raw_bin}' no encontrado en el sistema.",
                    )
                resolved_argv = (resolved_bin, *argv[1:])

            req = SandboxExecutionRequest(
                request_id=f"sh_{uuid.uuid4().hex[:12]}",
                workspace_id=workspace_id,
                user_id=user_id,
                tool_name=self.tool_id,
                argv=resolved_argv,
                privacy_scope=privacy_scope,
                offline_mode=offline_mode,
                timeout_s=min(max(float(parameters.get("timeout", 10)), 0.2), 10.0),
            )
            res = self._sandbox.run_whitelisted_command(req)
            if res.allowed and res.exit_code == 0:
                return ToolResult(
                    "call_shell",
                    self.name,
                    True,
                    res.stdout or "Comando ejecutado exitosamente.",
                    data={
                        "exit_code": 0,
                        "sandbox_verdict": res.verdict,
                        "isolation_backend": self._sandbox.isolation_backend.backend_name,
                    },
                )
            return ToolResult(
                "call_shell",
                self.name,
                False,
                res.stderr,
                data={
                    "exit_code": res.exit_code,
                    "sandbox_verdict": res.verdict,
                    "isolation_backend": self._sandbox.isolation_backend.backend_name,
                },
                error_message=f"Comando falló ({res.verdict}, código {res.exit_code})",
            )
        except SandboxViolationError as exc:
            return ToolResult(
                "call_shell",
                self.name,
                False,
                "",
                data={"sandbox_verdict": exc.verdict},
                error_message=f"Violación de sandbox ({exc.verdict}): {exc}",
            )
        except Exception as exc:
            return ToolResult("call_shell", self.name, False, "", error_message=f"Error en comando shell: {exc}")
