"""
Pruebas de Frontera Arquitectónica, Keystore DPAPI y Ciclo de Vida de JARVIS Desktop (ADR-030 / G19).

Valida:
1. Análisis estático AST sobre todo `desktop/`:
   - 0 imports de SQLite (`sqlite3`, `aiosqlite`, `pysqlite`, `sqlalchemy`, `apsw`).
   - 0 imports del núcleo interno `jarvis.*`.
   - 0 referencias a `.db`, `-wal`, `-shm` ni `PRAGMA` / SQL directo.
   - 100% dataclasses inmutables `@dataclass(frozen=True)` en `contracts.py`.
2. Keystore nativo del SO (Windows DPAPI real): 0 bytes de token en texto plano en disco y redactado en logs.
3. Instancia única, política loopback estricta, hotkeys globales y máquina de estados del overlay de voz.
"""

import ast
from pathlib import Path
import re
import sys

import pytest

_DESKTOP_ROOT = Path(__file__).resolve().parent.parent / "desktop"
if str(_DESKTOP_ROOT) not in sys.path:
    sys.path.insert(0, str(_DESKTOP_ROOT))

from jarvis_desktop import (  # noqa: E402
    DesktopClientConfig,
    DesktopClientError,
    DesktopGatewayClient,
    DesktopKeystore,
    DesktopSessionCredential,
    HotkeyBinding,
    HotkeyRegistry,
    SingleInstanceConflictError,
    SingleInstanceGuard,
    VoiceOverlayController,
    VoiceOverlayState,
    is_loopback_url,
)

_FORBIDDEN_MODULES = frozenset({"sqlite3", "aiosqlite", "pysqlite", "pysqlite3", "sqlalchemy", "apsw"})
_FORBIDDEN_SOURCE_PATTERNS = (
    re.compile(r"\bPRAGMA\b", re.IGNORECASE),
    re.compile(r"\.db\b", re.IGNORECASE),
    re.compile(r"-wal\b", re.IGNORECASE),
    re.compile(r"-shm\b", re.IGNORECASE),
    re.compile(r"\bSELECT\s+.+\s+FROM\b", re.IGNORECASE),
    re.compile(r"\bINSERT\s+INTO\b", re.IGNORECASE),
)


def test_01_static_ast_zero_sqlite_zero_core_imports_and_frozen_contracts() -> None:
    py_files = sorted((_DESKTOP_ROOT / "jarvis_desktop").rglob("*.py"))
    assert len(py_files) >= 6

    sqlite_imports = []
    core_imports = []
    sql_patterns = []

    for py_file in py_files:
        source = py_file.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(py_file))

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".", 1)[0]
                    if root in _FORBIDDEN_MODULES:
                        sqlite_imports.append((py_file.name, alias.name))
                    if root == "jarvis":
                        core_imports.append((py_file.name, alias.name))
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                root = node.module.split(".", 1)[0]
                if root in _FORBIDDEN_MODULES:
                    sqlite_imports.append((py_file.name, node.module))
                if root == "jarvis":
                    core_imports.append((py_file.name, node.module))

        # Eliminar docstrings/comentarios al comprobar patrones SQL/archivos SQLite en código ejecutable
        code_lines = [ln for ln in source.splitlines() if not ln.lstrip().startswith("#")]
        joined_code = "\n".join(code_lines)
        for pat in _FORBIDDEN_SOURCE_PATTERNS:
            if pat.search(joined_code):
                sql_patterns.append((py_file.name, pat.pattern))

    assert sqlite_imports == [], f"Imports SQLite prohibidos en Desktop: {sqlite_imports}"
    assert core_imports == [], f"Imports del núcleo jarvis.* prohibidos en Desktop: {core_imports}"
    assert sql_patterns == [], f"Referencias SQLite/SQL prohibidas en Desktop: {sql_patterns}"

    # Verificar que todas las dataclasses en contracts.py sean frozen=True
    contracts_file = _DESKTOP_ROOT / "jarvis_desktop" / "contracts.py"
    contracts_tree = ast.parse(contracts_file.read_text(encoding="utf-8"), filename=str(contracts_file))
    dc_count = 0
    for node in ast.walk(contracts_tree):
        if not isinstance(node, ast.ClassDef):
            continue
        for dec in node.decorator_list:
            if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Name) and dec.func.id == "dataclass":
                dc_count += 1
                frozen_kw = [kw for kw in dec.keywords if kw.arg == "frozen"]
                assert frozen_kw and isinstance(frozen_kw[0].value, ast.Constant) and frozen_kw[0].value.value is True
    assert dc_count >= 6


def test_02_os_keystore_dpapi_zero_plaintext_on_disk_and_redacted_repr(tmp_path: Path) -> None:
    ks_dir = tmp_path / "dpapi_vault"
    ks = DesktopKeystore(str(ks_dir))
    token_witness = "tok_DPAPI_SECRET_WITNESS_884422_XYZ"

    cred = DesktopSessionCredential(
        workspace_id="ws_desktop_01",
        user_id="hector",
        access_token=token_witness,
        issued_at=1_700_000_000.0,
    )
    assert token_witness not in repr(cred)
    assert "[REDACTED]" in repr(cred)

    ks.store_session(cred)
    loaded = ks.load_session("ws_desktop_01", "hector")
    assert loaded is not None
    assert loaded.access_token == token_witness
    assert loaded.workspace_id == "ws_desktop_01"
    assert loaded.user_id == "hector"

    if sys.platform == "win32":
        assert ks.backend_name == "windows_dpapi"
        files = list(ks_dir.glob("*.dpapi.bin"))
        assert len(files) == 1
        raw_bytes = files[0].read_bytes()
        assert token_witness.encode("utf-8") not in raw_bytes
        assert token_witness.encode("utf-16-le") not in raw_bytes
        assert b"ws_desktop_01" not in raw_bytes

    ks.clear_session("ws_desktop_01", "hector")
    assert ks.load_session("ws_desktop_01", "hector") is None
    if sys.platform == "win32":
        assert list(ks_dir.glob("*.dpapi.bin")) == []


def test_03_single_instance_loopback_guard_hotkeys_and_voice_overlay(tmp_path: Path) -> None:
    lock_file = tmp_path / "jarvis_desktop.lock"
    g1 = SingleInstanceGuard(str(lock_file))
    g2 = SingleInstanceGuard(str(lock_file))

    g1.acquire()
    with pytest.raises(SingleInstanceConflictError):
        g2.acquire()
    g1.release()
    g2.acquire()
    g2.release()

    # Política loopback estricta por defecto
    assert is_loopback_url("http://127.0.0.1:8000") is True
    assert is_loopback_url("http://localhost:8000") is True
    assert is_loopback_url("https://api.public-cloud.invalid") is False

    ks = DesktopKeystore(str(tmp_path / "ks"))
    with pytest.raises(DesktopClientError) as exc_non_loop:
        DesktopGatewayClient(
            DesktopClientConfig(
                gateway_base_url="https://api.public-cloud.invalid",
                workspace_id="ws_1",
                user_id="hector",
            ),
            ks,
        )
    assert exc_non_loop.value.reason_code == "NON_LOOPBACK_GATEWAY_BLOCKED"

    # Hotkeys y overlay de voz
    events: list[str] = []
    hotkeys = HotkeyRegistry()
    hotkeys.register(HotkeyBinding("hk_ptt", "Ctrl+Shift+Space", "push_to_talk"), lambda: events.append("ptt"))
    lat_ms = hotkeys.trigger("hk_ptt")
    assert lat_ms >= 0.0 and events == ["ptt"]

    hotkeys.set_enabled("hk_ptt", False)
    hotkeys.trigger("hk_ptt")
    assert events == ["ptt"]

    cancelled_calls = []
    overlay = VoiceOverlayController(on_cancel_turn=lambda: (cancelled_calls.append(1) or 1))
    assert overlay.state == VoiceOverlayState.IDLE
    overlay.set_state(VoiceOverlayState.LISTENING)
    overlay.set_state(VoiceOverlayState.TRANSCRIBING)
    overlay.set_state(VoiceOverlayState.THINKING)
    overlay.set_state(VoiceOverlayState.SPEAKING)
    assert overlay.cancel_turn() == 1
    assert overlay.state == VoiceOverlayState.IDLE
    assert len(cancelled_calls) == 1
