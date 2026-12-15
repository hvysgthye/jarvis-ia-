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

import atexit
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Dict, FrozenSet, Iterable, List, Mapping, Optional, Sequence, Tuple

try:
    import resource as _posix_resource
except ImportError:  # Windows
    _posix_resource = None  # type: ignore[assignment]

from .contracts import SandboxExecutionRequest, SandboxExecutionResult
from .exceptions import AgentException
import logging

_logger = logging.getLogger(__name__)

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
_FORBIDDEN_GIT_FLAGS: FrozenSet[str] = frozenset(
    {"--no-index", "--ext-diff", "--textconv", "--git-dir", "--work-tree"}
)
_PYTEST_PATH_FLAGS: FrozenSet[str] = frozenset(
    {"--rootdir", "-c", "--confcutdir", "--basetemp"}
)
_PYTEST_VALUE_FLAGS: FrozenSet[str] = frozenset(
    {"-k", "-m", "-p", "-o", "-W", "--tb", "--maxfail", "--durations", "--override-ini", "--log-level"}
)
_WIN_DIR_SWITCH_RE = re.compile(r"^/[a-zA-Z0-9](?::[-a-zA-Z]+)?$")

# Flags de intérprete Python prohibidos en LocalToolSandbox porque permiten evadir
# sitecustomize.py (-S, -I, -E), ejecutar código inline (-c, --command), lanzar
# módulos arbitrarios (-m) o abrir REPL interactivo (-i).
_FORBIDDEN_PYTHON_FLAGS: FrozenSet[str] = frozenset(
    {"-S", "-I", "-E", "-c", "-m", "-i", "--command"}
)
_FORBIDDEN_PYTHON_SHORT_CHARS: FrozenSet[str] = frozenset({"S", "I", "E", "c", "m", "i"})

_TRACKED_HOOK_DIRS_LOCK = threading.Lock()
_TRACKED_HOOK_DIRS: set[str] = set()


def _cleanup_all_tracked_hook_dirs() -> None:
    with _TRACKED_HOOK_DIRS_LOCK:
        dirs = list(_TRACKED_HOOK_DIRS)
        _TRACKED_HOOK_DIRS.clear()
    for d in dirs:
        shutil.rmtree(d, ignore_errors=True)


atexit.register(_cleanup_all_tracked_hook_dirs)

_SANDBOX_SITECUSTOMIZE = """\
import os
import socket
import sys

_NO_NET = os.environ.get("JARVIS_SANDBOX_NO_NETWORK") == "1"
_WS_ROOT_RAW = os.environ.get("JARVIS_SANDBOX_WORKSPACE_ROOT", "").strip()
_BLOCK_SUBPROC = os.environ.get("JARVIS_SANDBOX_NO_SUBPROCESS") == "1"
_LOOPBACK = {"127.0.0.1", "::1", "localhost", ""}

_realpath = os.path.realpath
_abspath = os.path.abspath
_normcase = os.path.normcase
_fsdecode = os.fsdecode
_devnull_norm = _normcase(_realpath(_abspath(os.devnull))) if os.devnull else ""

_WS_ROOT = _normcase(_realpath(_abspath(_WS_ROOT_RAW))) if _WS_ROOT_RAW else ""
_WS_PREFIX = (_WS_ROOT + os.sep) if _WS_ROOT else ""

_ALLOWED_RO_ROOTS = []
for _cand in (
    getattr(sys, "prefix", ""),
    getattr(sys, "base_prefix", ""),
    getattr(sys, "exec_prefix", ""),
    getattr(sys, "base_exec_prefix", ""),
    os.path.dirname(os.__file__),
    os.path.dirname(__file__),
    os.path.dirname(getattr(sys, "executable", "") or ""),
):
    if _cand:
        try:
            _rc = _normcase(_realpath(_abspath(_cand)))
            if _rc and _rc not in _ALLOWED_RO_ROOTS:
                _ALLOWED_RO_ROOTS.append(_rc)
        except Exception:
            pass
_ALLOWED_RO_PREFIXES = tuple(r + os.sep for r in _ALLOWED_RO_ROOTS)
_ALLOWED_RO_SET = frozenset(_ALLOWED_RO_ROOTS)


def _is_loopback_addr(address):
    if isinstance(address, tuple) and address:
        host = str(address[0]).strip().lower()
        return host in _LOOPBACK
    return False


def _is_inside_workspace(norm_path):
    if not _WS_ROOT:
        return True
    return norm_path == _WS_ROOT or norm_path.startswith(_WS_PREFIX)


def _is_allowed_runtime_ro(norm_path):
    if _devnull_norm and norm_path == _devnull_norm:
        return True
    return norm_path in _ALLOWED_RO_SET or norm_path.startswith(_ALLOWED_RO_PREFIXES)


def _normalize_target(raw_path):
    if isinstance(raw_path, int):
        return None
    p = _fsdecode(raw_path)
    if not p:
        return None
    return _normcase(_realpath(_abspath(p)))


_in_audit = False


def _jarvis_sandbox_audit_hook(event, args):
    global _in_audit
    if _in_audit:
        return
    _in_audit = True
    try:
        if _NO_NET:
            if event in ("socket.connect", "socket.sendto"):
                addr = args[1] if len(args) > 1 else None
                if not _is_loopback_addr(addr):
                    raise PermissionError(
                        f"LOCAL_ONLY sandbox blocked outbound network connection to {addr!r}"
                    )
            elif event == "socket.getaddrinfo":
                host = args[0] if args else ""
                host_str = (
                    _fsdecode(host).strip().lower()
                    if isinstance(host, (str, bytes))
                    else str(host or "").strip().lower()
                )
                if host_str and host_str not in _LOOPBACK:
                    raise PermissionError(
                        f"LOCAL_ONLY sandbox blocked outbound network connection (DNS) to {host_str!r}"
                    )

        if _BLOCK_SUBPROC and event in (
            "subprocess.Popen",
            "os.system",
            "os.spawn",
            "os.posix_spawn",
            "os.exec",
        ):
            raise PermissionError(f"Sandbox blocked nested subprocess call ({event})")

        if _WS_ROOT:
            if event == "open":
                raw_path = args[0] if args else None
                mode = args[1] if len(args) > 1 else None
                flags = args[2] if len(args) > 2 else 0
                norm = _normalize_target(raw_path)
                if norm is None or _is_inside_workspace(norm) or (_devnull_norm and norm == _devnull_norm):
                    return
                is_write = False
                if isinstance(mode, str) and any(ch in mode for ch in ("w", "a", "x", "+")):
                    is_write = True
                if isinstance(flags, int) and flags:
                    write_mask = (
                        getattr(os, "O_WRONLY", 1)
                        | getattr(os, "O_RDWR", 2)
                        | getattr(os, "O_CREAT", 0)
                        | getattr(os, "O_TRUNC", 0)
                        | getattr(os, "O_APPEND", 0)
                    )
                    if flags & write_mask:
                        is_write = True
                if not is_write and _is_allowed_runtime_ro(norm):
                    return
                raise PermissionError(
                    f"Sandbox blocked filesystem access outside workspace: {raw_path!r}"
                )
            elif event in ("os.listdir", "os.scandir"):
                raw_path = args[0] if args else "."
                norm = _normalize_target(raw_path)
                if norm is not None and not _is_inside_workspace(norm) and not _is_allowed_runtime_ro(norm):
                    raise PermissionError(
                        f"Sandbox blocked filesystem access outside workspace: {raw_path!r}"
                    )
            elif event in ("os.remove", "os.unlink", "os.rmdir", "os.mkdir", "os.chdir"):
                raw_path = args[0] if args else None
                norm = _normalize_target(raw_path)
                if norm is not None and not _is_inside_workspace(norm):
                    raise PermissionError(
                        f"Sandbox blocked filesystem access outside workspace: {raw_path!r}"
                    )
            elif event == "os.rename":
                for raw_path in args[:2]:
                    norm = _normalize_target(raw_path)
                    if norm is not None and not _is_inside_workspace(norm):
                        raise PermissionError(
                            f"Sandbox blocked filesystem access outside workspace: {raw_path!r}"
                        )
    finally:
        _in_audit = False


if _NO_NET or _WS_ROOT or _BLOCK_SUBPROC:
    sys.addaudithook(_jarvis_sandbox_audit_hook)

if _NO_NET:
    _orig_connect = socket.socket.connect
    _orig_connect_ex = socket.socket.connect_ex
    _orig_create_conn = socket.create_connection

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


class SandboxIsolationBackend:
    """
    Backend de aislamiento a nivel SO para `LocalToolSandbox` (Fase 3 / ADR-031):
    - En Linux/Docker: aplica cuotas `resource.setrlimit` (`RLIMIT_AS`, `RLIMIT_CPU`,
      `RLIMIT_FSIZE`, `RLIMIT_NPROC`) y, cuando `bwrap` o `unshare` con namespaces
      de usuario están disponibles, envuelve el subproceso con aislamiento real de red
      y montaje de solo lectura fuera del workspace.
    - En Windows: activa grupo de procesos aislado (`CREATE_NEW_PROCESS_GROUP`) y
      refuerzo PEP 578 (`sys.addaudithook`) sobre `_socket` y filesystem.
    """

    def __init__(
        self,
        *,
        default_memory_mb: int = 512,
        default_fsize_mb: int = 32,
        default_nproc: int = 64,
        prefer_os_namespaces: bool = True,
    ) -> None:
        self.default_memory_mb = max(64, int(default_memory_mb))
        self.default_fsize_mb = max(1, int(default_fsize_mb))
        self.default_nproc = max(8, int(default_nproc))
        self._prefer_os_namespaces = bool(prefer_os_namespaces)
        self._bwrap_path: Optional[str] = shutil.which("bwrap") if sys.platform.startswith("linux") else None
        self._unshare_path: Optional[str] = shutil.which("unshare") if sys.platform.startswith("linux") else None
        self._namespace_mode: Optional[str] = None
        self._probe_lock = threading.Lock()

    def _detect_linux_namespace_mode(self) -> str:
        if not sys.platform.startswith("linux") or not self._prefer_os_namespaces:
            return "none"
        with self._probe_lock:
            if self._namespace_mode is not None:
                return self._namespace_mode
            if self._bwrap_path:
                try:
                    probe = subprocess.run(
                        [self._bwrap_path, "--ro-bind", "/", "/", "--unshare-net", "--", "/bin/true"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=2.0,
                        check=False,
                    )
                    if probe.returncode == 0:
                        self._namespace_mode = "bwrap"
                        return self._namespace_mode
                except Exception as _exc:
                    _logger.debug("Suppressed non-fatal exception: %s", _exc)
            if self._unshare_path:
                try:
                    probe = subprocess.run(
                        [self._unshare_path, "-rn", "/bin/true"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=2.0,
                        check=False,
                    )
                    if probe.returncode == 0:
                        self._namespace_mode = "unshare"
                        return self._namespace_mode
                except Exception as _exc:
                    _logger.debug("Suppressed non-fatal exception: %s", _exc)
            self._namespace_mode = "rlimit"
            return self._namespace_mode

    @property
    def backend_name(self) -> str:
        if sys.platform.startswith("linux"):
            ns = self._detect_linux_namespace_mode()
            if ns in ("bwrap", "unshare"):
                return f"linux_{ns}_rlimit_audit"
            return "linux_rlimit_audit"
        if os.name == "nt":
            return "windows_audit_hook"
        return "posix_rlimit_audit"

    def wrap_command(
        self,
        argv: Sequence[str],
        *,
        workspace_root: str,
        no_network: bool,
        hook_dir: Optional[str] = None,
    ) -> List[str]:
        """Envuelve argv con `bwrap` / `unshare -rn` en Linux cuando hay soporte de namespaces."""
        cmd = [str(a) for a in argv]
        if not sys.platform.startswith("linux"):
            return cmd
        mode = self._detect_linux_namespace_mode()
        if mode == "bwrap" and self._bwrap_path:
            wrapped: List[str] = [
                self._bwrap_path,
                "--die-with-parent",
                "--ro-bind",
                "/usr",
                "/usr",
                "--proc",
                "/proc",
                "--dev",
                "/dev",
                "--tmpfs",
                "/tmp",
            ]
            for ro_dir in ("/bin", "/lib", "/lib64", "/sbin"):
                if os.path.isdir(ro_dir):
                    wrapped.extend(["--ro-bind", ro_dir, ro_dir])
            for py_dir in (sys.prefix, sys.base_prefix):
                real_py = os.path.realpath(py_dir)
                if os.path.isdir(real_py) and not real_py.startswith("/usr"):
                    wrapped.extend(["--ro-bind", real_py, real_py])
            if hook_dir and os.path.isdir(hook_dir):
                wrapped.extend(["--ro-bind", hook_dir, hook_dir])
            wrapped.extend(["--bind", workspace_root, workspace_root, "--chdir", workspace_root])
            if no_network:
                wrapped.append("--unshare-net")
            wrapped.append("--")
            wrapped.extend(cmd)
            return wrapped
        if mode == "unshare" and self._unshare_path and no_network:
            return [self._unshare_path, "-rn", "--", *cmd]
        return cmd

    def build_preexec_fn(
        self,
        *,
        timeout_s: float,
        max_memory_mb: Optional[int] = None,
    ) -> Optional[Callable[[], None]]:
        """Construye `preexec_fn` POSIX aplicando cuotas `resource.setrlimit` antes de `exec`."""
        if _posix_resource is None or os.name == "nt":
            return None
        mem_bytes = max(64, int(max_memory_mb or self.default_memory_mb)) * 1024 * 1024
        cpu_secs = max(1, int(timeout_s) + 1)
        fsize_bytes = self.default_fsize_mb * 1024 * 1024
        nproc_limit = self.default_nproc

        def _apply_limits() -> None:
            def _safe_set(limit_name: str, soft: int, hard: int) -> None:
                res_id = getattr(_posix_resource, limit_name, None)
                if res_id is None:
                    return
                try:
                    cur_soft, cur_hard = _posix_resource.getrlimit(res_id)
                    eff_hard = hard if cur_hard in (-1, getattr(_posix_resource, "RLIM_INFINITY", -1)) else min(cur_hard, hard)
                    eff_soft = min(soft, eff_hard) if eff_hard >= 0 else soft
                    _posix_resource.setrlimit(res_id, (eff_soft, eff_hard))
                except (ValueError, OSError):
                    pass

            _safe_set("RLIMIT_CPU", cpu_secs, cpu_secs)
            _safe_set("RLIMIT_AS", mem_bytes, mem_bytes)
            _safe_set("RLIMIT_FSIZE", fsize_bytes, fsize_bytes)
            _safe_set("RLIMIT_NPROC", nproc_limit, nproc_limit)

        return _apply_limits

    def describe(self) -> Dict[str, Any]:
        return {
            "backend": self.backend_name,
            "platform": sys.platform,
            "default_memory_mb": self.default_memory_mb,
            "default_fsize_mb": self.default_fsize_mb,
            "default_nproc": self.default_nproc,
            "posix_rlimit_available": _posix_resource is not None,
        }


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
        isolation_backend: Optional[SandboxIsolationBackend] = None,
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
        self._isolation_backend: SandboxIsolationBackend = isolation_backend or SandboxIsolationBackend()

    @property
    def isolation_backend(self) -> SandboxIsolationBackend:
        return self._isolation_backend

    def close(self) -> None:
        """Limpia el directorio temporal de `sitecustomize.py` evitando fugas en `/tmp`."""
        with self._lock:
            hook_dir = self._no_net_dir
            self._no_net_dir = None
        if hook_dir:
            with _TRACKED_HOOK_DIRS_LOCK:
                _TRACKED_HOOK_DIRS.discard(hook_dir)
            shutil.rmtree(hook_dir, ignore_errors=True)

    def __enter__(self) -> "LocalToolSandbox":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def _ensure_no_network_hook_dir(self) -> str:
        with self._lock:
            if self._no_net_dir and os.path.isdir(self._no_net_dir):
                return self._no_net_dir
            hook_dir = tempfile.mkdtemp(prefix="jarvis_sandbox_nonet_")
            hook_file = os.path.join(hook_dir, "sitecustomize.py")
            with open(hook_file, "w", encoding="utf-8") as fh:
                fh.write(_SANDBOX_SITECUSTOMIZE)
            self._no_net_dir = hook_dir
            with _TRACKED_HOOK_DIRS_LOCK:
                _TRACKED_HOOK_DIRS.add(hook_dir)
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
        workspace_root: Optional[str] = None,
        enable_python_audit_hook: bool = False,
        block_nested_subprocess: bool = False,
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
        no_net = (scope_upper == "LOCAL_ONLY") or bool(offline_mode)
        need_hook = no_net or enable_python_audit_hook or bool(workspace_root)
        if need_hook:
            hook_dir = self._ensure_no_network_hook_dir()
            prev_pypath = clean_env.get("PYTHONPATH", "")
            clean_env["PYTHONPATH"] = f"{hook_dir}{os.pathsep}{prev_pypath}" if prev_pypath else hook_dir
        if workspace_root:
            clean_env["JARVIS_SANDBOX_WORKSPACE_ROOT"] = os.path.realpath(os.path.abspath(workspace_root))
        if block_nested_subprocess:
            clean_env["JARVIS_SANDBOX_NO_SUBPROCESS"] = "1"
        if no_net:
            clean_env["JARVIS_SANDBOX_NO_NETWORK"] = "1"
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
            for g_arg in args[1:]:
                g_flag = g_arg.strip().lower().split("=", 1)[0]
                if g_flag in _FORBIDDEN_GIT_FLAGS:
                    raise SandboxViolationError(
                        f"Flag peligroso de git '{g_arg}' bloqueado fail-closed en LocalToolSandbox.",
                        verdict="PATH_TRAVERSAL_BLOCKED",
                        details={"flag": g_arg},
                    )

        if exe_name in ("ls", "dir"):
            for arg in args[1:]:
                stripped = arg.strip()
                if not stripped:
                    continue
                if stripped.startswith("-"):
                    continue
                if exe_name == "dir" and _WIN_DIR_SWITCH_RE.match(stripped):
                    continue
                self.resolve_safe_path(workspace_id, user_id, stripped, must_exist=False)

        if exe_name == "pytest":
            expect_path_val = False
            expect_non_path_val = False
            for arg in args[1:]:
                stripped = arg.strip()
                if not stripped:
                    continue
                if expect_path_val:
                    expect_path_val = False
                    self.resolve_safe_path(workspace_id, user_id, stripped, must_exist=False)
                    continue
                if expect_non_path_val:
                    expect_non_path_val = False
                    continue
                if stripped.startswith("-"):
                    flag_name, has_eq, flag_val = stripped.partition("=")
                    flag_low = flag_name.lower()
                    if flag_low in _PYTEST_PATH_FLAGS:
                        if has_eq:
                            self.resolve_safe_path(workspace_id, user_id, flag_val, must_exist=False)
                        else:
                            expect_path_val = True
                    elif flag_low in _PYTEST_VALUE_FLAGS and not has_eq:
                        expect_non_path_val = True
                    continue
                node_path = stripped.split("::", 1)[0]
                if node_path:
                    self.resolve_safe_path(workspace_id, user_id, node_path, must_exist=False)

        if exe_name in ("python", "python3", _normalize_exe_name(sys.executable)):
            if len(args) < 2:
                raise SandboxViolationError(
                    "Invocación Python interactiva sin script .py verificado bloqueada fail-closed.",
                    verdict="FORBIDDEN_PYTHON_FLAG",
                )
            script_arg: Optional[str] = None
            for idx, arg in enumerate(args[1:], start=1):
                if script_arg is not None:
                    # Argumentos después del script .py pertenecen al propio script (ya sanitizados contra metacaracteres)
                    break
                if arg in ("-c", "--command") or arg.startswith("-c") or arg.startswith("--command="):
                    raise SandboxViolationError(
                        "Ejecución inline 'python -c' bloqueada fail-closed en LocalToolSandbox.",
                        verdict="SHELL_INJECTION_BLOCKED",
                    )
                if arg in _FORBIDDEN_PYTHON_FLAGS:
                    raise SandboxViolationError(
                        f"Flag peligroso de Python '{arg}' bloqueado fail-closed en LocalToolSandbox.",
                        verdict="FORBIDDEN_PYTHON_FLAG",
                        details={"flag": arg},
                    )
                if arg.startswith("-") and not arg.startswith("--") and len(arg) > 1:
                    if any(ch in _FORBIDDEN_PYTHON_SHORT_CHARS for ch in arg[1:]):
                        raise SandboxViolationError(
                            f"Combinación de flags peligrosos de Python '{arg}' bloqueada fail-closed.",
                            verdict="FORBIDDEN_PYTHON_FLAG",
                            details={"flag": arg},
                        )
                    continue
                if arg.startswith("--"):
                    raise SandboxViolationError(
                        f"Flag largo de intérprete Python '{arg}' no permitido antes del script.",
                        verdict="FORBIDDEN_PYTHON_FLAG",
                        details={"flag": arg},
                    )
                script_arg = arg

            if not script_arg or not script_arg.lower().endswith(".py"):
                raise SandboxViolationError(
                    "LocalToolSandbox solo permite ejecutar scripts .py verificados dentro del workspace.",
                    verdict="FORBIDDEN_PYTHON_FLAG",
                    details={"script": script_arg},
                )
            self.resolve_safe_path(workspace_id, user_id, script_arg, must_exist=True)

        return args

    def run_whitelisted_command(
        self,
        request: SandboxExecutionRequest,
        *,
        stdin_data: Optional[str] = None,
    ) -> SandboxExecutionResult:
        """Ejecuta un comando en lista blanca con `shell=False`, aislamiento SO/audit hook, entorno saneado, timeout y truncado."""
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

        # Resolver ruta de ejecutable Python actual (y forzar pytest vía `sys.executable -m pytest`)
        resolved_argv = list(args)
        exe_norm = _normalize_exe_name(resolved_argv[0])
        is_python_exec = exe_norm in ("python", "python3", "pytest", _normalize_exe_name(sys.executable))
        if exe_norm == "pytest":
            resolved_argv = [sys.executable, "-m", "pytest", *resolved_argv[1:]]
        elif exe_norm in ("python", "python3"):
            resolved_argv[0] = sys.executable

        scope_upper = (request.privacy_scope or "PRIVATE").strip().upper()
        no_net = (scope_upper == "LOCAL_ONLY") or bool(request.offline_mode)

        env = self.build_sanitized_env(
            privacy_scope=request.privacy_scope,
            offline_mode=request.offline_mode,
            workspace_root=real_root if is_python_exec else None,
            enable_python_audit_hook=is_python_exec,
            block_nested_subprocess=is_python_exec,
        )

        final_argv = self._isolation_backend.wrap_command(
            resolved_argv,
            workspace_root=real_root,
            no_network=no_net,
            hook_dir=self._no_net_dir,
        )
        popen_kwargs: Dict[str, Any] = {
            "shell": False,
            "cwd": real_root,
            "env": env,
            "stdin": subprocess.PIPE if stdin_data is not None else subprocess.DEVNULL,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
        }
        preexec = self._isolation_backend.build_preexec_fn(
            timeout_s=timeout_s,
            max_memory_mb=request.max_memory_mb,
        )
        if preexec is not None:
            popen_kwargs["preexec_fn"] = preexec
        elif os.name == "nt":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)

        proc = subprocess.Popen(final_argv, **popen_kwargs)
        timed_out = False
        stdin_bytes = stdin_data.encode("utf-8") if stdin_data is not None else None
        try:
            raw_out, raw_err = proc.communicate(input=stdin_bytes, timeout=timeout_s)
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

        combined_diag = f"{stderr_str}\n{stdout_str}"
        if timed_out:
            verdict = "TIMEOUT_KILLED"
            allowed = False
        elif (
            "PermissionError: LOCAL_ONLY sandbox blocked outbound network connection" in combined_diag
            or "LOCAL_ONLY sandbox blocked outbound network connection" in stderr_str
        ):
            verdict = "NETWORK_EGRESS_BLOCKED"
            allowed = False
        elif (
            "PermissionError: Sandbox blocked filesystem access outside workspace" in combined_diag
            or "Sandbox blocked filesystem access outside workspace" in stderr_str
        ):
            verdict = "PATH_TRAVERSAL_BLOCKED"
            allowed = False
        elif (
            "PermissionError: Sandbox blocked nested subprocess call" in combined_diag
            or "Sandbox blocked nested subprocess call" in stderr_str
        ):
            verdict = "SHELL_INJECTION_BLOCKED"
            allowed = False
        elif exit_code == 0:
            verdict = "ALLOWED_OK"
            allowed = True
        else:
            verdict = "EXECUTION_ERROR"
            allowed = True

        err_diag = stderr_str or stdout_str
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
            error=err_diag[:500] if not allowed and err_diag else None,
        )
