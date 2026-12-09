"""
Sandbox de Ejecución Local Estricto (`LocalToolSandbox`) para Swarm 2.0 (Fase 14.4 — ADR-031).

Controles fail-closed:
- Canonicalización estricta con `os.path.realpath` contra raíces registradas por `(workspace_id, user_id)`:
  bloquea *path traversal* (`..`), escapes por enlaces simbólicos (*symlinks*), rutas UNC y dispositivos especiales.
- Ejecución de subprocesos estrictamente sin shell (`shell=False`) sobre ejecutables y subcomandos en lista blanca,
  bloqueando metacaracteres de inyección de shell y `-c`/eval arbitrario por defecto.
- Entorno mínimo saneado (`build_sanitized_env`): 0 propagación de tokens Bearer, API keys, claves E2EE o secretos.
- Timeout estricto con terminación forzada (0 procesos huérfanos) y truncado acotado de `stdout`/`stderr`.
- Aislamiento de red bajo `privacy_scope == "LOCAL_ONLY"` o `offline_mode=True` (bloqueo de comandos de red
  y guardia real de `socket` en subprocesos Python vía `sitecustomize.py` temporal).
"""

import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Dict, FrozenSet, Iterable, Mapping, Optional, Sequence, Tuple

from .contracts import SandboxExecutionRequest, SandboxExecutionResult
from .exceptions import AgentException

_SECRET_PATTERNS: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-~+/=]{6,}"), "Bearer [REDACTED]"),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{10,}"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{12,}"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bAQ\.[0-9A-Za-z._\-]{10,}"), "[REDACTED_API_KEY]"),
    (re.compile(r"(?i)(api[_-]?key\s*[:=]\s*)['\"]?[A-Za-z0-9._\-]{6,}['\"]?"), r"\1[REDACTED]"),
)

_WINDOWS_RESERVED_DEVICES: FrozenSet[str] = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)

_SHELL_INJECTION_RE = re.compile(r"(?:&&|\|\||[;|`<>]|\$\(|[\x00\r\n])")

_NETWORK_COMMANDS: FrozenSet[str] = frozenset(
    {
        "curl",
        "curl.exe",
        "wget",
        "wget.exe",
        "ssh",
        "ssh.exe",
        "scp",
        "sftp",
        "nc",
        "ncat",
        "netcat",
        "telnet",
        "ping",
        "ping.exe",
        "nslookup",
        "nslookup.exe",
        "dig",
        "ftp",
        "invoke-webrequest",
        "invoke-restmethod",
    }
)

_DEFAULT_SAFE_ENV_KEYS: FrozenSet[str] = frozenset(
    {
        "PATH",
        "PATHEXT",
        "SYSTEMROOT",
        "WINDIR",
        "TEMP",
        "TMP",
        "HOME",
        "USERPROFILE",
        "LANG",
        "LC_ALL",
        "PYTHONUTF8",
        "PYTHONIOENCODING",
    }
)

_SENSITIVE_ENV_FRAGMENTS: Tuple[str, ...] = (
    "SECRET",
    "TOKEN",
    "KEY",
    "PASSWORD",
    "PASSWD",
    "CREDENTIAL",
    "AUTH",
    "BEARER",
    "PRIVATE",
    "COOKIE",
    "SESSION",
    "WEK",
    "DEK",
)

_DEFAULT_READONLY_GIT_SUBCOMMANDS: FrozenSet[str] = frozenset(
    {"status", "diff", "log", "rev-parse", "branch", "show"}
)

_NO_NETWORK_SITECUSTOMIZE = """\
import os
import socket

if os.environ.get("JARVIS_SANDBOX_NO_NETWORK") == "1":
    _LOOPBACK = {"127.0.0.1", "::1", "localhost", ""}
    _orig_connect = socket.socket.connect
    _orig_connect_ex = socket.socket.connect_ex
    _orig_create_conn = socket.create_connection

    def _is_loopback_addr(address):
        if isinstance(address, tuple) and address:
            host = str(address[0]).strip().lower()
            return host in _LOOPBACK
        return False

    def _guarded_connect(self, address):
        if not _is_loopback_addr(address):
            raise PermissionError(f"LOCAL_ONLY sandbox blocked outbound network connection to {address!r}")
        return _orig_connect(self, address)

    def _guarded_connect_ex(self, address):
        if not _is_loopback_addr(address):
            raise PermissionError(f"LOCAL_ONLY sandbox blocked outbound network connection to {address!r}")
        return _orig_connect_ex(self, address)

    def _guarded_create_connection(address, *args, **kwargs):
        if not _is_loopback_addr(address):
            raise PermissionError(f"LOCAL_ONLY sandbox blocked outbound network connection to {address!r}")
        return _orig_create_conn(address, *args, **kwargs)

    socket.socket.connect = _guarded_connect
    socket.socket.connect_ex = _guarded_connect_ex
    socket.create_connection = _guarded_create_connection
"""


class SandboxViolationError(AgentException):
    """Error fail-closed ante escape de directorio, symlink, inyección de shell o egreso de red."""

    def __init__(
        self,
        message: str,
        *,
        verdict: str,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        merged = dict(details or {})
        merged["verdict"] = verdict
        super().__init__(message, code="SANDBOX_VIOLATION", details=merged)
        self.verdict = verdict


def sanitize_tool_text(text: str, extra_secrets: Sequence[str] = ()) -> str:
    """Sanitiza tokens Bearer, API keys y secretos en salidas o trazas de herramientas."""
    cleaned = text or ""
    for secret in extra_secrets:
        if secret and len(secret) >= 4:
            cleaned = cleaned.replace(secret, "[REDACTED_SECRET]")
    for pattern, repl in _SECRET_PATTERNS:
        cleaned = pattern.sub(repl, cleaned)
    return cleaned


def sanitize_tool_value(value: Any, extra_secrets: Sequence[str] = ()) -> Any:
    """Sanitiza recursivamente argumentos o estructuras de datos antes de persistir trazas."""
    if isinstance(value, str):
        return sanitize_tool_text(value, extra_secrets)
    if isinstance(value, Mapping):
        sanitized: Dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            key_upper = key_str.upper()
            if any(frag in key_upper for frag in _SENSITIVE_ENV_FRAGMENTS):
                sanitized[key_str] = "[REDACTED]"
            else:
                sanitized[key_str] = sanitize_tool_value(v, extra_secrets)
        return sanitized
    if isinstance(value, (list, tuple)):
        return [sanitize_tool_value(item, extra_secrets) for item in value]
    return value


def _validate_scope(workspace_id: str, user_id: str) -> Tuple[str, str]:
    ws = workspace_id.strip() if isinstance(workspace_id, str) else ""
    uid = user_id.strip() if isinstance(user_id, str) else ""
    if not ws or not uid:
        raise SandboxViolationError(
            "workspace_id y user_id son obligatorios para LocalToolSandbox.",
            verdict="INVALID_SCOPE",
        )
    if any(ord(c) < 32 for c in ws) or any(ord(c) < 32 for c in uid):
        raise SandboxViolationError(
            "workspace_id y user_id no pueden contener caracteres de control.",
            verdict="INVALID_SCOPE",
        )
    return ws, uid


def _normalize_exe_name(executable: str) -> str:
    base = os.path.basename(executable.strip()).lower()
    if base.endswith(".exe"):
        return base[:-4]
    return base


class LocalToolSandbox:
    """Sandbox fail-closed para operaciones de filesystem y subprocesos locales acotados (ADR-031)."""

    def __init__(
        self,
        *,
        allowed_executables: Optional[Iterable[str]] = None,
        readonly_git_subcommands: Optional[Iterable[str]] = None,
        default_timeout_s: float = 5.0,
        default_max_output_bytes: int = 32_768,
    ) -> None:
        self._lock = threading.RLock()
        self._workspace_roots: Dict[Tuple[str, str], str] = {}
        default_exes = {"python", "python3", "git", "ruff", "pytest", _normalize_exe_name(sys.executable)}
        if allowed_executables is not None:
            self._allowed_executables: FrozenSet[str] = frozenset(
                _normalize_exe_name(e) for e in allowed_executables if str(e).strip()
            )
        else:
            self._allowed_executables = frozenset(default_exes)
        self._readonly_git_subcommands: FrozenSet[str] = (
            frozenset(s.strip().lower() for s in readonly_git_subcommands)
            if readonly_git_subcommands is not None
            else _DEFAULT_READONLY_GIT_SUBCOMMANDS
        )
        self._default_timeout_s = max(0.1, float(default_timeout_s))
        self._default_max_output_bytes = max(256, int(default_max_output_bytes))
        self._no_net_dir: Optional[str] = None

    def _ensure_no_network_hook_dir(self) -> str:
        with self._lock:
            if self._no_net_dir and os.path.isdir(self._no_net_dir):
                return self._no_net_dir
            hook_dir = tempfile.mkdtemp(prefix="jarvis_sandbox_nonet_")
            hook_file = os.path.join(hook_dir, "sitecustomize.py")
            with open(hook_file, "w", encoding="utf-8") as fh:
                fh.write(_NO_NETWORK_SITECUSTOMIZE)
            self._no_net_dir = hook_dir
            return hook_dir

    def register_workspace_root(self, workspace_id: str, user_id: str, root_path: str) -> str:
        """Registra la raíz canónica permitida para un par `(workspace_id, user_id)`."""
        ws, uid = _validate_scope(workspace_id, user_id)
        if not root_path or not isinstance(root_path, str):
            raise ValueError("root_path es obligatorio.")
        real_root = os.path.realpath(os.path.abspath(root_path))
        if not os.path.isdir(real_root):
            raise ValueError(f"La raíz del workspace no existe o no es un directorio: {real_root}")
        with self._lock:
            self._workspace_roots[(ws, uid)] = real_root
        return real_root

    def get_workspace_root(self, workspace_id: str, user_id: str) -> str:
        ws, uid = _validate_scope(workspace_id, user_id)
        with self._lock:
            root = self._workspace_roots.get((ws, uid))
        if root is None:
            raise SandboxViolationError(
                f"No existe raíz autorizada en LocalToolSandbox para ({ws}, {uid}).",
                verdict="SCOPE_UNREGISTERED",
                details={"workspace_id": ws, "user_id": uid},
            )
        return root

    def resolve_safe_path(
        self,
        workspace_id: str,
        user_id: str,
        candidate_path: str,
        *,
        must_exist: bool = False,
    ) -> str:
        """
        Resuelve y valida una ruta contra la raíz canónica de `(workspace_id, user_id)`.
        Rechaza `..`, symlinks que escapen de la raíz, rutas UNC y dispositivos especiales.
        """
        real_root = self.get_workspace_root(workspace_id, user_id)
        if not isinstance(candidate_path, str) or not candidate_path.strip():
            raise SandboxViolationError("Ruta objetivo vacía.", verdict="PATH_TRAVERSAL_BLOCKED")

        raw = candidate_path.strip()
        if "\x00" in raw or "\n" in raw or "\r" in raw:
            raise SandboxViolationError("Caracteres de control en ruta.", verdict="PATH_TRAVERSAL_BLOCKED")
        if raw.startswith("\\\\") or raw.startswith("//"):
            raise SandboxViolationError("Rutas UNC prohibidas en sandbox.", verdict="PATH_TRAVERSAL_BLOCKED")

        # Rechazar dispositivos reservados de Windows en cualquier segmento
        segments = re.split(r"[\\/]+", raw)
        for seg in segments:
            stem = seg.split(".", 1)[0].upper()
            if stem in _WINDOWS_RESERVED_DEVICES:
                raise SandboxViolationError(
                    f"Dispositivo especial prohibido en ruta: {seg!r}.",
                    verdict="PATH_TRAVERSAL_BLOCKED",
                )

        joined = raw if os.path.isabs(raw) else os.path.join(real_root, raw)

        # Detectar si algún segmento de la ruta dentro de la raíz es un symlink
        symlink_involved = False
        if not os.path.isabs(raw):
            probe = real_root
            for seg in segments:
                if not seg or seg == ".":
                    continue
                if seg == "..":
                    break
                probe = os.path.join(probe, seg)
                if os.path.islink(probe):
                    symlink_involved = True
                    break
        elif os.path.islink(joined):
            symlink_involved = True

        real_target = os.path.realpath(joined)
        try:
            common = os.path.commonpath([real_root, real_target])
        except ValueError as exc:
            raise SandboxViolationError(
                f"Escape de unidad/raíz bloqueado para {candidate_path!r}.",
                verdict="SYMLINK_ESCAPE_BLOCKED" if symlink_involved else "PATH_TRAVERSAL_BLOCKED",
            ) from exc

        if os.path.normcase(common) != os.path.normcase(real_root):
            verdict = "SYMLINK_ESCAPE_BLOCKED" if symlink_involved else "PATH_TRAVERSAL_BLOCKED"
            raise SandboxViolationError(
                f"Escape fuera de la raíz autorizada bloqueado ({verdict}): {candidate_path!r}.",
                verdict=verdict,
                details={"workspace_id": workspace_id, "candidate_path": candidate_path},
            )

        if must_exist and not os.path.exists(real_target):
            raise FileNotFoundError(f"Ruta no encontrada dentro del workspace: {candidate_path}")

        return real_target

    def build_sanitized_env(
        self,
        *,
        privacy_scope: str = "PRIVATE",
        offline_mode: bool = False,
        extra_env: Optional[Mapping[str, str]] = None,
    ) -> Dict[str, str]:
        """Construye un entorno mínimo saneado eliminando todos los secretos del proceso anfitrión."""
        clean_env: Dict[str, str] = {}
        for key in _DEFAULT_SAFE_ENV_KEYS:
            val = os.environ.get(key)
            if val is not None:
                clean_env[key] = val

        clean_env["PYTHONNOUSERSITE"] = "1"
        clean_env["PYTHONUTF8"] = "1"

        if extra_env:
            for k, v in extra_env.items():
                k_up = str(k).upper()
                if any(frag in k_up for frag in _SENSITIVE_ENV_FRAGMENTS):
                    continue
                clean_env[str(k)] = str(v)

        scope_upper = (privacy_scope or "PRIVATE").strip().upper()
        if scope_upper == "LOCAL_ONLY" or offline_mode:
            clean_env["JARVIS_SANDBOX_NO_NETWORK"] = "1"
            hook_dir = self._ensure_no_network_hook_dir()
            prev_pypath = clean_env.get("PYTHONPATH", "")
            clean_env["PYTHONPATH"] = f"{hook_dir}{os.pathsep}{prev_pypath}" if prev_pypath else hook_dir
            # Bloquear proxies ambientales para evitar fugas indirectas
            for proxy_var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
                clean_env.pop(proxy_var, None)

        return clean_env

    def _validate_argv(
        self,
        argv: Sequence[str],
        *,
        workspace_id: str,
        user_id: str,
        privacy_scope: str,
        offline_mode: bool,
    ) -> Tuple[str, ...]:
        if not argv or not isinstance(argv, (list, tuple)):
            raise SandboxViolationError("argv debe ser una secuencia no vacía.", verdict="COMMAND_NOT_WHITELISTED")

        args = tuple(str(a) for a in argv)
        exe_raw = args[0].strip()
        if not exe_raw:
            raise SandboxViolationError("Ejecutable vacío.", verdict="COMMAND_NOT_WHITELISTED")

        exe_name = _normalize_exe_name(exe_raw)
        scope_upper = (privacy_scope or "PRIVATE").strip().upper()
        no_net = (scope_upper == "LOCAL_ONLY") or bool(offline_mode)

        if exe_name in _NETWORK_COMMANDS or exe_raw.lower() in _NETWORK_COMMANDS:
            raise SandboxViolationError(
                f"Utilidad de red bloqueada en sandbox: {exe_raw!r}.",
                verdict="NETWORK_EGRESS_BLOCKED" if no_net else "COMMAND_NOT_WHITELISTED",
            )

        if exe_name not in self._allowed_executables:
            raise SandboxViolationError(
                f"Ejecutable no permitido en lista blanca del sandbox: {exe_raw!r}.",
                verdict="COMMAND_NOT_WHITELISTED",
                details={"executable": exe_raw},
            )

        for arg in args[1:]:
            if _SHELL_INJECTION_RE.search(arg):
                raise SandboxViolationError(
                    f"Metacaracteres de inyección de shell bloqueados en argumento: {arg!r}.",
                    verdict="SHELL_INJECTION_BLOCKED",
                )

        # Reglas específicas por ejecutable en lista blanca
        if exe_name == "git":
            if len(args) < 2 or args[1].strip().lower() not in self._readonly_git_subcommands:
                raise SandboxViolationError(
                    f"Subcomando git fuera de la lista blanca read_only: {args[1:]!r}.",
                    verdict="COMMAND_NOT_WHITELISTED",
                )

        if exe_name in ("python", "python3", _normalize_exe_name(sys.executable)):
            for arg in args[1:]:
                if arg in ("-c", "--command"):
                    raise SandboxViolationError(
                        "Ejecución inline 'python -c' bloqueada fail-closed en LocalToolSandbox.",
                        verdict="SHELL_INJECTION_BLOCKED",
                    )
            # Si invoca un archivo .py, debe residir dentro del workspace autorizado
            if len(args) >= 2 and not args[1].startswith("-"):
                self.resolve_safe_path(workspace_id, user_id, args[1], must_exist=True)

        return args

    def run_whitelisted_command(self, request: SandboxExecutionRequest) -> SandboxExecutionResult:
        """Ejecuta un comando en lista blanca con `shell=False`, entorno saneado, timeout y truncado."""
        t0 = time.perf_counter()
        real_root = self.get_workspace_root(request.workspace_id, request.user_id)
        timeout_s = max(0.05, float(request.timeout_s or self._default_timeout_s))
        max_bytes = max(64, int(request.max_output_bytes or self._default_max_output_bytes))

        args = self._validate_argv(
            request.argv,
            workspace_id=request.workspace_id,
            user_id=request.user_id,
            privacy_scope=request.privacy_scope,
            offline_mode=request.offline_mode,
        )

        # Resolver ruta de ejecutable Python actual cuando se invoque "python" / "python3"
        resolved_argv = list(args)
        if _normalize_exe_name(resolved_argv[0]) in ("python", "python3"):
            resolved_argv[0] = sys.executable

        env = self.build_sanitized_env(
            privacy_scope=request.privacy_scope,
            offline_mode=request.offline_mode,
        )

        proc = subprocess.Popen(
            resolved_argv,
            shell=False,
            cwd=real_root,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        timed_out = False
        try:
            raw_out, raw_err = proc.communicate(timeout=timeout_s)
            exit_code = int(proc.returncode if proc.returncode is not None else 0)
        except subprocess.TimeoutExpired:
            timed_out = True
            proc.kill()
            raw_out, raw_err = proc.communicate()
            exit_code = -9

        truncated = False
        if len(raw_out) > max_bytes:
            raw_out = raw_out[:max_bytes]
            truncated = True
        if len(raw_err) > max_bytes:
            raw_err = raw_err[:max_bytes]
            truncated = True

        stdout_str = sanitize_tool_text(raw_out.decode("utf-8", errors="replace"))
        stderr_str = sanitize_tool_text(raw_err.decode("utf-8", errors="replace"))
        duration_ms = round((time.perf_counter() - t0) * 1000.0, 3)

        if timed_out:
            verdict = "TIMEOUT_KILLED"
            allowed = False
        elif "LOCAL_ONLY sandbox blocked outbound network connection" in stderr_str:
            verdict = "NETWORK_EGRESS_BLOCKED"
            allowed = False
        elif exit_code == 0:
            verdict = "ALLOWED_OK"
            allowed = True
        else:
            verdict = "EXECUTION_ERROR"
            allowed = True

        return SandboxExecutionResult(
            request_id=request.request_id,
            allowed=allowed,
            verdict=verdict,
            exit_code=exit_code,
            stdout=stdout_str,
            stderr=stderr_str,
            truncated=truncated,
            timed_out=timed_out,
            duration_ms=duration_ms,
            resolved_path=real_root,
            error=stderr_str[:500] if not allowed and stderr_str else None,
        )
