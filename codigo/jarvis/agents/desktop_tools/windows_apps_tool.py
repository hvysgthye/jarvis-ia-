"""
Herramientas reales para aplicaciones, ventanas, portapapeles, capturas y sistema en Windows (Fase 3).
"""

import base64
import ctypes
from io import BytesIO
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any, Dict, List, Mapping, Optional

try:
    import psutil as _psutil
except ImportError:  # pragma: no cover
    _psutil = None  # type: ignore[assignment]

try:
    from PIL import ImageGrab as _ImageGrab
except ImportError:  # pragma: no cover
    _ImageGrab = None  # type: ignore[assignment]

try:
    import winreg as _winreg
except ImportError:  # pragma: no cover
    _winreg = None  # type: ignore[assignment]

from .contracts import DesktopToolInvocationResult, DesktopToolSpec, RiskLevel


_FRIENDLY_APP_MAP: Dict[str, str] = {
    "calculadora": "calc.exe",
    "calc": "calc.exe",
    "calculator": "calc.exe",
    "bloc de notas": "notepad.exe",
    "notepad": "notepad.exe",
    "explorador": "explorer.exe",
    "explorer": "explorer.exe",
    "archivos": "explorer.exe",
    "vscode": "code",
    "vs code": "code",
    "code": "code",
    "chrome": "chrome.exe",
    "google chrome": "chrome.exe",
    "edge": "msedge.exe",
    "spotify": "spotify:",
    "configuracion": "ms-settings:",
    "configuración": "ms-settings:",
    "settings": "ms-settings:",
    "paint": "mspaint.exe",
    "terminal": "wt.exe",
    "cmd": "cmd.exe",
    "powershell": "powershell.exe",
    "word": "winword.exe",
    "excel": "excel.exe",
    "powerpoint": "powerpnt.exe",
    "outlook": "outlook.exe",
}

_PROTECTED_PROCESSES = frozenset(
    {
        "system",
        "registry",
        "smss.exe",
        "csrss.exe",
        "wininit.exe",
        "services.exe",
        "lsass.exe",
        "svchost.exe",
        "winlogon.exe",
        "dwm.exe",
        "explorer.exe",
    }
)

_SAFE_READONLY_CMD_ALLOWLIST = frozenset(
    {
        "get-date",
        "get-location",
        "get-process",
        "get-service",
        "get-childitem",
        "get-computerinfo",
        "get-netipaddress",
        "get-volume",
        "get-uptime",
        "whoami",
        "hostname",
        "ipconfig",
        "ver",
        "pwd",
        "dir",
        "ls",
        "echo",
        "git status",
        "git log",
        "git branch",
        "systeminfo",
        "tasklist",
    }
)

_CONFIRM_ACTION_CMD_ALLOWLIST = frozenset(
    {
        "start-service",
        "stop-service",
        "restart-service",
        "set-location",
        "new-item",
        "copy-item",
        "move-item",
        "rename-item",
        "netstat",
        "ping",
        "nslookup",
        "tracert",
        "git diff",
        "git fetch",
        "git pull",
        "git checkout",
        "git add",
        "git commit",
        "winget",
        "choco",
        "pip",
        "python",
        "node",
        "npm",
    }
)

_FORBIDDEN_DYNAMIC_OR_CHAIN_RE = re.compile(
    r"[;&|`<>]|\$\(|[\r\n]"
    r"|(?:^|\s)(?:iex|invoke-expression|invoke-command|icm)\b"
    r"|(?:^|\s)-(?:e|en|enc|enco|encod|encode|encoded|encodedcommand)\b",
    re.IGNORECASE,
)

_ALLOWED_OS_ENV_KEYS = frozenset(
    {
        "SYSTEMROOT",
        "PATH",
        "TEMP",
        "TMP",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "SYSTEMDRIVE",
        "COMSPEC",
        "WINDIR",
        "PATHEXT",
    }
)

_BLOCKED_ENV_PREFIXES = (
    "JARVIS_",
    "GEMINI_",
    "OPENAI_",
    "ANTHROPIC_",
    "AWS_",
    "AZURE_",
    "GOOGLE_",
    "DATABASE_",
)

_BLOCKED_ENV_TOKENS = ("TOKEN", "SECRET", "PASSWORD", "KEY")


def build_sanitized_powershell_env(source_env: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    """Construye un entorno mínimo del SO para subprocesos PowerShell sin secretos ni variables sensibles."""
    raw_env = os.environ if source_env is None else source_env
    safe_env: Dict[str, str] = {}
    for key, value in raw_env.items():
        upper_key = str(key).upper()
        if upper_key not in _ALLOWED_OS_ENV_KEYS:
            continue
        if upper_key.startswith(_BLOCKED_ENV_PREFIXES):
            continue
        if any(tok in upper_key for tok in _BLOCKED_ENV_TOKENS):
            continue
        safe_env[str(key)] = str(value)
    return safe_env


def evaluate_command_risk(command: str) -> RiskLevel:
    """Evalúa mediante allowlist estricta si un comando es SAFE (solo lectura), CONFIRM o BLOCKED."""
    clean = (command or "").strip()
    if not clean:
        return RiskLevel.BLOCKED
    if _FORBIDDEN_DYNAMIC_OR_CHAIN_RE.search(clean):
        return RiskLevel.BLOCKED
    tokens = clean.split()
    if not tokens:
        return RiskLevel.BLOCKED
    first = tokens[0].lower()
    first_two = f"{first} {tokens[1].lower()}" if len(tokens) >= 2 else first
    if first_two in _SAFE_READONLY_CMD_ALLOWLIST or first in _SAFE_READONLY_CMD_ALLOWLIST:
        return RiskLevel.SAFE
    if first_two in _CONFIRM_ACTION_CMD_ALLOWLIST or first in _CONFIRM_ACTION_CMD_ALLOWLIST:
        return RiskLevel.CONFIRM
    return RiskLevel.BLOCKED


def _lookup_app_paths_registry(exe_name: str) -> Optional[str]:
    if _winreg is None or not exe_name:
        return None
    candidates = [exe_name]
    if not exe_name.lower().endswith(".exe"):
        candidates.append(f"{exe_name}.exe")
    for hive in (_winreg.HKEY_CURRENT_USER, _winreg.HKEY_LOCAL_MACHINE):
        for cand in candidates:
            subkey = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{cand}"
            try:
                with _winreg.OpenKey(hive, subkey) as key:
                    val, _ = _winreg.QueryValueEx(key, "")
                    if val and os.path.exists(str(val).strip('"')):
                        return str(val).strip('"')
            except OSError:
                continue
    return None


def _find_start_menu_shortcut(query: str) -> Optional[str]:
    clean_q = query.strip().lower()
    if not clean_q:
        return None
    roots = [
        Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
        Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
    ]
    for root in roots:
        if not root.is_dir():
            continue
        for dirpath, _dirnames, filenames in os.walk(root):
            for fname in filenames:
                if fname.lower().endswith(".lnk"):
                    stem = fname[:-4].lower()
                    if stem == clean_q or clean_q in stem:
                        return str(Path(dirpath) / fname)
    return None


def _enum_visible_windows() -> List[Dict[str, Any]]:
    windll = getattr(ctypes, "windll", None)
    if windll is None:
        return []
    user32 = windll.user32
    windows: List[Dict[str, Any]] = []
    proc_enum = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if not title:
            return True
        pid = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        proc_name = ""
        if _psutil is not None and pid.value:
            try:
                proc_name = _psutil.Process(pid.value).name()
            except Exception:  # noqa: BLE001
                proc_name = ""
        windows.append(
            {
                "hwnd": int(hwnd),
                "title": title,
                "pid": int(pid.value),
                "process": proc_name,
            }
        )
        return True

    user32.EnumWindows(proc_enum(_cb), 0)
    return windows


class WindowsAppsToolkit:
    """Control real de aplicaciones instaladas, ventanas, portapapeles, capturas y comandos Windows."""

    def get_specs(self) -> List[DesktopToolSpec]:
        return [
            DesktopToolSpec(
                name="apps_open",
                description="Abre una aplicación de Windows, URI del sistema o acceso directo (ej. calculadora, notepad, code, chrome, spotify:).",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "app_name_or_path": {"type": "string", "description": "Nombre de la app, ruta o URI."},
                        "args": {"type": "string", "description": "Argumentos opcionales.", "default": ""},
                    },
                    "required": ["app_name_or_path"],
                },
                risk_level=RiskLevel.SAFE,
                summary_template="Abrir aplicación {app_name_or_path}",
            ),
            DesktopToolSpec(
                name="apps_list_windows",
                description="Lista las ventanas visibles abiertas en Windows y procesos activos relevantes.",
                parameters_schema={"type": "object", "properties": {}},
                risk_level=RiskLevel.SAFE,
                summary_template="Listar ventanas y procesos activos",
            ),
            DesktopToolSpec(
                name="apps_focus_window",
                description="Trae al frente una ventana abierta buscando por título.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "title_query": {"type": "string", "description": "Texto contenido en el título de la ventana."},
                    },
                    "required": ["title_query"],
                },
                risk_level=RiskLevel.SAFE,
                summary_template="Enfocar ventana '{title_query}'",
            ),
            DesktopToolSpec(
                name="apps_close_window",
                description="Cierra una ventana o proceso de aplicación por título o nombre de proceso (requiere confirmación).",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "title_or_process": {"type": "string", "description": "Título de ventana o nombre del ejecutable (ej. notepad.exe)."},
                    },
                    "required": ["title_or_process"],
                },
                risk_level=RiskLevel.CONFIRM,
                summary_template="Cerrar aplicación '{title_or_process}'",
            ),
            DesktopToolSpec(
                name="system_clipboard_read",
                description="Lee el texto actual del portapapeles de Windows.",
                parameters_schema={"type": "object", "properties": {}},
                risk_level=RiskLevel.SAFE,
                summary_template="Leer portapapeles",
            ),
            DesktopToolSpec(
                name="system_clipboard_write",
                description="Copia texto al portapapeles de Windows.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "description": "Texto a copiar en el portapapeles."},
                    },
                    "required": ["text"],
                },
                risk_level=RiskLevel.SAFE,
                summary_template="Copiar texto al portapapeles",
            ),
            DesktopToolSpec(
                name="system_screenshot",
                description="Toma una captura de la pantalla actual de Windows para inspección visual.",
                parameters_schema={"type": "object", "properties": {}},
                risk_level=RiskLevel.SAFE,
                summary_template="Tomar captura de pantalla",
            ),
            DesktopToolSpec(
                name="system_status",
                description="Obtiene estado actual del equipo: CPU, RAM, disco y batería.",
                parameters_schema={"type": "object", "properties": {}},
                risk_level=RiskLevel.SAFE,
                summary_template="Consultar estado del sistema",
            ),
            DesktopToolSpec(
                name="system_run_command",
                description="Ejecuta un comando PowerShell en Windows (solo lectura es automático; cambios requieren confirmación).",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "command": {"type": "string", "description": "Comando PowerShell a ejecutar."},
                    },
                    "required": ["command"],
                },
                risk_level=RiskLevel.CONFIRM,
                summary_template="Ejecutar comando: {command}",
            ),
        ]

    @staticmethod
    def evaluate_risk(name: str, arguments: Mapping[str, Any]) -> Optional[RiskLevel]:
        if name == "system_run_command":
            return evaluate_command_risk(str((arguments or {}).get("command") or ""))
        return None

    def execute(
        self,
        name: str,
        arguments: Mapping[str, Any],
        *,
        confirmed: bool = False,
    ) -> DesktopToolInvocationResult:
        args = dict(arguments or {})
        try:
            if name == "apps_open":
                return self._apps_open(str(args.get("app_name_or_path") or ""), str(args.get("args") or ""))
            if name == "apps_list_windows":
                return self._apps_list_windows()
            if name == "apps_focus_window":
                return self._apps_focus_window(str(args.get("title_query") or ""))
            if name == "apps_close_window":
                return self._apps_close_window(str(args.get("title_or_process") or ""))
            if name == "system_clipboard_read":
                return self._clipboard_read()
            if name == "system_clipboard_write":
                return self._clipboard_write(str(args.get("text") or ""))
            if name == "system_screenshot":
                return self._screenshot()
            if name == "system_status":
                return self._system_status()
            if name == "system_run_command":
                return self._run_command(str(args.get("command") or ""), confirmed=bool(confirmed))
            return DesktopToolInvocationResult(ok=False, output_text="", error=f"Herramienta desconocida: {name}")
        except Exception as exc:  # noqa: BLE001
            return DesktopToolInvocationResult(ok=False, output_text="", error=f"Error en {name}: {exc}")

    def _apps_open(self, app_name_or_path: str, args: str = "") -> DesktopToolInvocationResult:
        raw = app_name_or_path.strip()
        if not raw:
            return DesktopToolInvocationResult(ok=False, output_text="", error="El nombre de aplicación es obligatorio.")

        mapped = _FRIENDLY_APP_MAP.get(raw.lower(), raw)
        if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:$", mapped) or mapped.startswith(("ms-settings:", "spotify:")):
            startfile = getattr(os, "startfile", None)
            if callable(startfile):
                startfile(mapped)
                return DesktopToolInvocationResult(ok=True, output_text=f"URI abierta: {mapped}", data={"target": mapped})

        resolved: Optional[str] = None
        if os.path.exists(mapped):
            resolved = mapped
        else:
            resolved = (
                shutil.which(mapped)
                or _lookup_app_paths_registry(mapped)
                or _find_start_menu_shortcut(raw)
            )

        if not resolved:
            return DesktopToolInvocationResult(
                ok=False,
                output_text="",
                error=f"No se encontró la aplicación '{raw}'.",
            )

        if resolved.lower().endswith(".lnk") or not args.strip():
            startfile = getattr(os, "startfile", None)
            if callable(startfile) and resolved.lower().endswith(".lnk"):
                startfile(resolved)
                return DesktopToolInvocationResult(
                    ok=True,
                    output_text=f"Aplicación iniciada: {resolved}",
                    data={"target": resolved},
                )

        cmd = [resolved]
        if args.strip():
            cmd.extend(args.strip().split())
        proc = subprocess.Popen(cmd, shell=False)
        return DesktopToolInvocationResult(
            ok=True,
            output_text=f"Aplicación iniciada: {resolved} (PID {proc.pid})",
            data={"target": resolved, "pid": int(proc.pid)},
        )

    def _apps_list_windows(self) -> DesktopToolInvocationResult:
        windows = _enum_visible_windows()
        procs: List[Dict[str, Any]] = []
        if _psutil is not None:
            for p in _psutil.process_iter(["pid", "name", "memory_info"]):
                try:
                    info = p.info
                    mem_mb = round((info["memory_info"].rss if info.get("memory_info") else 0) / (1024 * 1024), 1)
                    procs.append({"pid": int(info["pid"]), "name": str(info.get("name") or ""), "ram_mb": mem_mb})
                except Exception:  # noqa: BLE001
                    continue
            procs.sort(key=lambda item: item["ram_mb"], reverse=True)

        win_lines = [f"- [{w['pid']}] {w['title']} ({w['process'] or 'win'})" for w in windows[:40]]
        text = (
            f"Ventanas visibles ({len(windows)}):\n"
            + ("\n".join(win_lines) if win_lines else "(ninguna)")
        )
        return DesktopToolInvocationResult(
            ok=True,
            output_text=text,
            data={"windows": windows[:40], "top_processes": procs[:20]},
        )

    def _apps_focus_window(self, title_query: str) -> DesktopToolInvocationResult:
        q = title_query.strip().lower()
        if not q:
            return DesktopToolInvocationResult(ok=False, output_text="", error="title_query obligatorio.")
        windll = getattr(ctypes, "windll", None)
        if windll is None:
            return DesktopToolInvocationResult(ok=False, output_text="", error="Win32 user32 no disponible.")
        for win in _enum_visible_windows():
            if q in win["title"].lower():
                hwnd = int(win["hwnd"])
                windll.user32.ShowWindow(hwnd, 9)
                windll.user32.SetForegroundWindow(hwnd)
                return DesktopToolInvocationResult(
                    ok=True,
                    output_text=f"Ventana enfocada: {win['title']}",
                    data=win,
                )
        return DesktopToolInvocationResult(ok=False, output_text="", error=f"No se encontró ventana con '{title_query}'.")

    def _apps_close_window(self, title_or_process: str) -> DesktopToolInvocationResult:
        q = title_or_process.strip().lower()
        if not q:
            return DesktopToolInvocationResult(ok=False, output_text="", error="title_or_process obligatorio.")
        if q in _PROTECTED_PROCESSES or f"{q}.exe" in _PROTECTED_PROCESSES:
            return DesktopToolInvocationResult(
                ok=False,
                output_text="",
                error=f"BLOCKED: '{title_or_process}' es un proceso crítico de Windows.",
            )

        windll = getattr(ctypes, "windll", None)
        closed_windows: List[str] = []
        if windll is not None:
            for win in _enum_visible_windows():
                if q in win["title"].lower() or q == win["process"].lower():
                    if win["process"].lower() in _PROTECTED_PROCESSES:
                        continue
                    windll.user32.PostMessageW(int(win["hwnd"]), 0x0010, 0, 0)  # WM_CLOSE
                    closed_windows.append(win["title"])

        terminated_pids: List[int] = []
        if not closed_windows and _psutil is not None:
            for p in _psutil.process_iter(["pid", "name"]):
                try:
                    pname = str(p.info.get("name") or "").lower()
                    if pname == q or pname == f"{q}.exe":
                        if pname in _PROTECTED_PROCESSES:
                            continue
                        p.terminate()
                        terminated_pids.append(int(p.info["pid"]))
                except Exception:  # noqa: BLE001
                    continue

        if not closed_windows and not terminated_pids:
            return DesktopToolInvocationResult(ok=False, output_text="", error=f"No se encontró ventana o proceso '{title_or_process}'.")
        return DesktopToolInvocationResult(
            ok=True,
            output_text=f"Cierre enviado a '{title_or_process}' (ventanas={len(closed_windows)}, procesos={len(terminated_pids)}).",
            data={"closed_windows": closed_windows, "terminated_pids": terminated_pids},
        )

    def _clipboard_read(self) -> DesktopToolInvocationResult:
        res = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", "Get-Clipboard -Raw"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if res.returncode != 0:
            return DesktopToolInvocationResult(ok=False, output_text="", error=res.stderr.strip() or "No se pudo leer portapapeles.")
        text = res.stdout or ""
        return DesktopToolInvocationResult(ok=True, output_text=text, data={"chars": len(text)})

    def _clipboard_write(self, text: str) -> DesktopToolInvocationResult:
        res = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", "Set-Clipboard -Value ([Console]::In.ReadToEnd())"],
            input=text,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if res.returncode != 0:
            return DesktopToolInvocationResult(ok=False, output_text="", error=res.stderr.strip() or "No se pudo escribir en portapapeles.")
        return DesktopToolInvocationResult(
            ok=True,
            output_text=f"Texto copiado al portapapeles ({len(text)} caracteres).",
            data={"chars": len(text)},
        )

    def _screenshot(self) -> DesktopToolInvocationResult:
        if _ImageGrab is None:
            return DesktopToolInvocationResult(ok=False, output_text="", error="Pillow ImageGrab no disponible.")
        img = _ImageGrab.grab()
        width, height = img.size
        if width > 1600:
            ratio = 1600.0 / float(width)
            img = img.resize((1600, max(1, int(height * ratio))))
        buf = BytesIO()
        img.save(buf, format="PNG")
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return DesktopToolInvocationResult(
            ok=True,
            output_text=f"Captura de pantalla tomada ({img.size[0]}x{img.size[1]} PNG).",
            data={"width": img.size[0], "height": img.size[1]},
            image_base64=b64,
            image_mime_type="image/png",
        )

    def _system_status(self) -> DesktopToolInvocationResult:
        if _psutil is None:
            return DesktopToolInvocationResult(ok=False, output_text="", error="psutil no instalado.")
        cpu_pct = _psutil.cpu_percent(interval=0.1)
        mem = _psutil.virtual_memory()
        disk_root = os.path.splitdrive(os.getcwd())[0] + os.sep
        disk = _psutil.disk_usage(disk_root)
        battery = _psutil.sensors_battery() if hasattr(_psutil, "sensors_battery") else None
        batt_info: Optional[Dict[str, Any]] = None
        if battery is not None:
            batt_info = {
                "percent": round(float(battery.percent), 1),
                "plugged_in": bool(battery.power_plugged),
            }
        ram_used_gb = round((mem.total - mem.available) / (1024**3), 2)
        ram_total_gb = round(mem.total / (1024**3), 2)
        disk_free_gb = round(disk.free / (1024**3), 1)
        disk_total_gb = round(disk.total / (1024**3), 1)
        summary = (
            f"CPU: {cpu_pct:.1f}% | RAM: {ram_used_gb}/{ram_total_gb} GB ({mem.percent:.1f}%) | "
            f"Disco {disk_root}: {disk_free_gb} GB libres de {disk_total_gb} GB"
        )
        if batt_info:
            summary += f" | Batería: {batt_info['percent']}% ({'conectada' if batt_info['plugged_in'] else 'batería'})"
        return DesktopToolInvocationResult(
            ok=True,
            output_text=summary,
            data={
                "cpu_percent": cpu_pct,
                "ram_used_gb": ram_used_gb,
                "ram_total_gb": ram_total_gb,
                "ram_percent": mem.percent,
                "disk_free_gb": disk_free_gb,
                "disk_total_gb": disk_total_gb,
                "battery": batt_info,
            },
        )

    def _run_command(self, command: str, *, confirmed: bool = False) -> DesktopToolInvocationResult:
        risk = evaluate_command_risk(command)
        if risk == RiskLevel.BLOCKED:
            return DesktopToolInvocationResult(
                ok=False,
                output_text="",
                error=f"BLOCKED: el comando '{command}' no está permitido por la allowlist de seguridad.",
            )
        if risk == RiskLevel.CONFIRM and not confirmed:
            return DesktopToolInvocationResult(
                ok=False,
                output_text="",
                error=f"CONFIRMATION_REQUIRED: el comando '{command}' requiere aprobación explícita verificada fuera del modelo.",
            )
        safe_env = build_sanitized_powershell_env()
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
            env=safe_env,
        )
        stdout = (proc.stdout or "").strip()
        stderr = (proc.stderr or "").strip()
        combined = stdout if stdout else stderr
        return DesktopToolInvocationResult(
            ok=proc.returncode == 0,
            output_text=combined[:6000] or f"Comando finalizado (exit {proc.returncode}).",
            data={"exit_code": proc.returncode, "stderr": stderr[:1000]},
            error=stderr[:1000] if proc.returncode != 0 else None,
        )
