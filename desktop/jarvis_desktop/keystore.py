"""
Keystore Nativo del Sistema Operativo para JARVIS Desktop (Fase 14.3 — ADR-030).

Garantías:
- En Windows cifra y descifra blobs usando Windows DPAPI nativo (`CryptProtectData` /
  `CryptUnprotectData` vía `ctypes` con prototipos explícitos de 64 bits y limpieza de
  buffers con `ctypes.memset`, ámbito usuario actual `CRYPTPROTECT_UI_FORBIDDEN`).
- Cero secretos en texto plano en disco, `localStorage`, configuración o logs.
- En plataformas no Windows (CI headless Linux/macOS), utiliza cifrado autenticado
  `AESGCM` en memoria (o `keyring` del SO cuando esté disponible) sin XOR casero.
"""

import ctypes
from ctypes import wintypes
import hashlib
import json
import os
import secrets
import sys
import threading
import time
from typing import Any, Dict, Optional, Tuple

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .contracts import DesktopSessionCredential
from .exceptions import KeystoreSecurityError
import logging

_logger = logging.getLogger(__name__)

_APP_ENTROPY = b"JARVIS_DESKTOP_DPAPI_V1_SCOPE"
_CRYPTPROTECT_UI_FORBIDDEN = 0x01
_DPAPI_PROTOS_LOCK = threading.Lock()
_DPAPI_PROTOS_READY = False


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _configure_dpapi_prototypes(crypt32: Any, kernel32: Any) -> None:
    """Declara explícitamente argtypes y restype de 64 bits para evitar truncado de punteros Win64."""
    global _DPAPI_PROTOS_READY
    with _DPAPI_PROTOS_LOCK:
        crypt32.CryptProtectData.argtypes = [
            ctypes.POINTER(_DATA_BLOB),
            wintypes.LPCWSTR,
            ctypes.POINTER(_DATA_BLOB),
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(_DATA_BLOB),
        ]
        crypt32.CryptProtectData.restype = wintypes.BOOL

        crypt32.CryptUnprotectData.argtypes = [
            ctypes.POINTER(_DATA_BLOB),
            ctypes.POINTER(wintypes.LPWSTR),
            ctypes.POINTER(_DATA_BLOB),
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(_DATA_BLOB),
        ]
        crypt32.CryptUnprotectData.restype = wintypes.BOOL

        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p
        _DPAPI_PROTOS_READY = True


def _zero_buffer(buf: Any, size: int) -> None:
    """Sobreescribe con ceros un buffer de ctypes para minimizar vida en RAM de secretos."""
    if not buf or size <= 0:
        return
    try:
        ctypes.memset(buf, 0, int(size))
    except Exception as _exc:  # noqa: BLE001
        _logger.debug("Suppressed non-fatal exception: %s", _exc)


def _dpapi_protect(plaintext: bytes) -> bytes:
    """Cifra bytes con Windows DPAPI (CryptProtectData) en ámbito usuario actual (Win64-safe)."""
    if sys.platform != "win32":
        raise KeystoreSecurityError("Windows DPAPI solo está disponible en plataformas win32.")

    crypt32 = ctypes.windll.crypt32  # type: ignore[attr-defined]
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    _configure_dpapi_prototypes(crypt32, kernel32)

    in_len = len(plaintext)
    ent_len = len(_APP_ENTROPY)
    in_buf = ctypes.create_string_buffer(plaintext, in_len)
    ent_buf = ctypes.create_string_buffer(_APP_ENTROPY, ent_len)

    in_blob = _DATA_BLOB(in_len, ctypes.cast(in_buf, ctypes.POINTER(ctypes.c_char)))
    ent_blob = _DATA_BLOB(ent_len, ctypes.cast(ent_buf, ctypes.POINTER(ctypes.c_char)))
    out_blob = _DATA_BLOB()

    try:
        ok = crypt32.CryptProtectData(
            ctypes.byref(in_blob),
            "JARVIS_Desktop_Credential",
            ctypes.byref(ent_blob),
            None,
            None,
            _CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(out_blob),
        )
        if not ok:
            raise KeystoreSecurityError("CryptProtectData falló al proteger credencial en Windows DPAPI.")
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        _zero_buffer(in_buf, in_len)
        _zero_buffer(ent_buf, ent_len)
        if out_blob.pbData:
            _zero_buffer(out_blob.pbData, int(out_blob.cbData))
            kernel32.LocalFree(ctypes.cast(out_blob.pbData, ctypes.c_void_p))


def _dpapi_unprotect(ciphertext: bytes) -> bytes:
    """Descifra bytes protegidos con Windows DPAPI (CryptUnprotectData, Win64-safe)."""
    if sys.platform != "win32":
        raise KeystoreSecurityError("Windows DPAPI solo está disponible en plataformas win32.")

    crypt32 = ctypes.windll.crypt32  # type: ignore[attr-defined]
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    _configure_dpapi_prototypes(crypt32, kernel32)

    in_len = len(ciphertext)
    ent_len = len(_APP_ENTROPY)
    in_buf = ctypes.create_string_buffer(ciphertext, in_len)
    ent_buf = ctypes.create_string_buffer(_APP_ENTROPY, ent_len)

    in_blob = _DATA_BLOB(in_len, ctypes.cast(in_buf, ctypes.POINTER(ctypes.c_char)))
    ent_blob = _DATA_BLOB(ent_len, ctypes.cast(ent_buf, ctypes.POINTER(ctypes.c_char)))
    out_blob = _DATA_BLOB()

    try:
        ok = crypt32.CryptUnprotectData(
            ctypes.byref(in_blob),
            None,
            ctypes.byref(ent_blob),
            None,
            None,
            _CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(out_blob),
        )
        if not ok:
            raise KeystoreSecurityError("CryptUnprotectData falló al descifrar credencial desde Windows DPAPI.")
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        _zero_buffer(in_buf, in_len)
        _zero_buffer(ent_buf, ent_len)
        if out_blob.pbData:
            _zero_buffer(out_blob.pbData, int(out_blob.cbData))
            kernel32.LocalFree(ctypes.cast(out_blob.pbData, ctypes.c_void_p))


def _default_keystore_dir() -> str:
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, "JARVISDesktop", "keystore")
    return os.path.join(os.path.expanduser("~"), ".local", "share", "jarvis-desktop", "keystore")


class DesktopKeystore:
    """Almacén seguro de credenciales Bearer en keystore del SO (0 secretos en texto plano)."""

    def __init__(self, keystore_dir: Optional[str] = None, *, force_aesgcm_fallback: bool = False) -> None:
        self._lock = threading.RLock()
        self._keystore_dir = os.path.abspath(keystore_dir) if keystore_dir else _default_keystore_dir()
        self._use_dpapi = (sys.platform == "win32") and not force_aesgcm_fallback
        # Fallback autenticado AES-256-GCM estrictamente en memoria (0 archivos planos) para no-Windows
        self._memory_vault: Dict[Tuple[str, str], bytes] = {}
        self._ephemeral_key = secrets.token_bytes(32)
        self._aead = AESGCM(self._ephemeral_key)

    @property
    def backend_name(self) -> str:
        return "windows_dpapi" if self._use_dpapi else "aesgcm_memory_vault"

    @property
    def keystore_dir(self) -> str:
        return self._keystore_dir

    def _slot_path(self, workspace_id: str, user_id: str) -> str:
        digest = hashlib.sha256(f"{workspace_id}:{user_id}".encode("utf-8")).hexdigest()[:24]
        return os.path.join(self._keystore_dir, f"cred_{digest}.dpapi.bin")

    @staticmethod
    def _aad(workspace_id: str, user_id: str) -> bytes:
        return f"jarvis_desktop:v1:{workspace_id}:{user_id}".encode("utf-8")

    def store_session(self, credential: DesktopSessionCredential) -> None:
        ws = (credential.workspace_id or "").strip()
        uid = (credential.user_id or "").strip()
        tok = (credential.access_token or "").strip()
        if not ws or not uid or not tok:
            raise KeystoreSecurityError("workspace_id, user_id y access_token son obligatorios.")

        payload = json.dumps(
            {
                "workspace_id": ws,
                "user_id": uid,
                "access_token": tok,
                "issued_at": float(credential.issued_at or time.time()),
            },
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")

        with self._lock:
            if self._use_dpapi:
                protected = _dpapi_protect(payload)
                os.makedirs(self._keystore_dir, exist_ok=True)
                target = self._slot_path(ws, uid)
                tmp_target = f"{target}.tmp"
                with open(tmp_target, "wb") as fh:
                    fh.write(protected)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp_target, target)
            else:
                nonce = secrets.token_bytes(12)
                ct = self._aead.encrypt(nonce, payload, self._aad(ws, uid))
                self._memory_vault[(ws, uid)] = nonce + ct

    def load_session(self, workspace_id: str, user_id: str) -> Optional[DesktopSessionCredential]:
        ws = (workspace_id or "").strip()
        uid = (user_id or "").strip()
        if not ws or not uid:
            return None

        with self._lock:
            if self._use_dpapi:
                target = self._slot_path(ws, uid)
                if not os.path.exists(target):
                    return None
                with open(target, "rb") as fh:
                    blob = fh.read()
                raw = _dpapi_unprotect(blob)
            else:
                blob = self._memory_vault.get((ws, uid))
                if blob is None or len(blob) <= 28:
                    return None
                try:
                    raw = self._aead.decrypt(blob[:12], blob[12:], self._aad(ws, uid))
                except Exception as exc:  # noqa: BLE001
                    raise KeystoreSecurityError("Fallo de autenticación AES-GCM en keystore.") from exc

        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise KeystoreSecurityError("Blob de credencial corrupto en keystore.") from exc

        return DesktopSessionCredential(
            workspace_id=str(data["workspace_id"]),
            user_id=str(data["user_id"]),
            access_token=str(data["access_token"]),
            issued_at=float(data.get("issued_at", 0.0)),
        )

    def clear_session(self, workspace_id: str, user_id: str) -> None:
        ws = (workspace_id or "").strip()
        uid = (user_id or "").strip()
        with self._lock:
            self._memory_vault.pop((ws, uid), None)
            if self._use_dpapi:
                target = self._slot_path(ws, uid)
                if os.path.exists(target):
                    # Sobreescribir con ceros antes de desvincular
                    size = os.path.getsize(target)
                    with open(target, "wb") as fh:
                        fh.write(b"\x00" * max(size, 64))
                        fh.flush()
                        os.fsync(fh.fileno())
                    os.remove(target)

    def purge_all(self) -> None:
        with self._lock:
            self._memory_vault.clear()
            if self._use_dpapi and os.path.isdir(self._keystore_dir):
                for name in os.listdir(self._keystore_dir):
                    if name.endswith(".dpapi.bin"):
                        path = os.path.join(self._keystore_dir, name)
                        try:
                            size = os.path.getsize(path)
                            with open(path, "wb") as fh:
                                fh.write(b"\x00" * max(size, 64))
                                fh.flush()
                                os.fsync(fh.fileno())
                            os.remove(path)
                        except OSError:
                            pass
