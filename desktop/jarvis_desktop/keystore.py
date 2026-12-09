"""
Keystore Nativo del Sistema Operativo para JARVIS Desktop (Fase 14.3 — ADR-030).

Garantías:
- En Windows cifra y descifra blobs usando Windows DPAPI nativo (`CryptProtectData` /
  `CryptUnprotectData` vía `ctypes`, ámbito usuario actual `CRYPTPROTECT_UI_FORBIDDEN`)
  con entropía específica de aplicación.
- Cero secretos en texto plano en disco, `localStorage`, configuración o logs.
- En plataformas no Windows (CI headless Linux/macOS), utiliza almacenamiento cifrado
  con clave efímera protegida por proceso y nunca escribe tokens en claro a disco.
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
from typing import Dict, Optional, Tuple

from .contracts import DesktopSessionCredential
from .exceptions import KeystoreSecurityError

_APP_ENTROPY = b"JARVIS_DESKTOP_DPAPI_V1_SCOPE"
_CRYPTPROTECT_UI_FORBIDDEN = 0x01


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _dpapi_protect(plaintext: bytes) -> bytes:
    """Cifra bytes con Windows DPAPI (CryptProtectData) en ámbito usuario actual."""
    if sys.platform != "win32":
        raise KeystoreSecurityError("Windows DPAPI solo está disponible en plataformas win32.")

    crypt32 = ctypes.windll.crypt32  # type: ignore[attr-defined]
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]

    in_buf = ctypes.create_string_buffer(plaintext, len(plaintext))
    ent_buf = ctypes.create_string_buffer(_APP_ENTROPY, len(_APP_ENTROPY))

    in_blob = _DATA_BLOB(len(plaintext), ctypes.cast(in_buf, ctypes.POINTER(ctypes.c_char)))
    ent_blob = _DATA_BLOB(len(_APP_ENTROPY), ctypes.cast(ent_buf, ctypes.POINTER(ctypes.c_char)))
    out_blob = _DATA_BLOB()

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
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(ciphertext: bytes) -> bytes:
    """Descifra bytes protegidos con Windows DPAPI (CryptUnprotectData)."""
    if sys.platform != "win32":
        raise KeystoreSecurityError("Windows DPAPI solo está disponible en plataformas win32.")

    crypt32 = ctypes.windll.crypt32  # type: ignore[attr-defined]
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]

    in_buf = ctypes.create_string_buffer(ciphertext, len(ciphertext))
    ent_buf = ctypes.create_string_buffer(_APP_ENTROPY, len(_APP_ENTROPY))

    in_blob = _DATA_BLOB(len(ciphertext), ctypes.cast(in_buf, ctypes.POINTER(ctypes.c_char)))
    ent_blob = _DATA_BLOB(len(_APP_ENTROPY), ctypes.cast(ent_buf, ctypes.POINTER(ctypes.c_char)))
    out_blob = _DATA_BLOB()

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
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _default_keystore_dir() -> str:
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, "JARVISDesktop", "keystore")
    return os.path.join(os.path.expanduser("~"), ".local", "share", "jarvis-desktop", "keystore")


class DesktopKeystore:
    """Almacén seguro de credenciales Bearer en keystore del SO (0 secretos en texto plano)."""

    def __init__(self, keystore_dir: Optional[str] = None) -> None:
        self._lock = threading.RLock()
        self._keystore_dir = os.path.abspath(keystore_dir) if keystore_dir else _default_keystore_dir()
        self._use_dpapi = sys.platform == "win32"
        # Fallback estrictamente en memoria (0 archivos planos) para entornos headless no-Windows
        self._memory_vault: Dict[Tuple[str, str], bytes] = {}
        self._ephemeral_key = secrets.token_bytes(32)

    @property
    def backend_name(self) -> str:
        return "windows_dpapi" if self._use_dpapi else "ephemeral_memory_vault"

    @property
    def keystore_dir(self) -> str:
        return self._keystore_dir

    def _slot_path(self, workspace_id: str, user_id: str) -> str:
        digest = hashlib.sha256(f"{workspace_id}:{user_id}".encode("utf-8")).hexdigest()[:24]
        return os.path.join(self._keystore_dir, f"cred_{digest}.dpapi.bin")

    def _xor_stream(self, data: bytes, nonce: bytes) -> bytes:
        out = bytearray(len(data))
        counter = 0
        pos = 0
        while pos < len(data):
            block = hashlib.sha256(self._ephemeral_key + nonce + counter.to_bytes(4, "big")).digest()
            take = min(len(block), len(data) - pos)
            for i in range(take):
                out[pos + i] = data[pos + i] ^ block[i]
            pos += take
            counter += 1
        return bytes(out)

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
                nonce = secrets.token_bytes(16)
                self._memory_vault[(ws, uid)] = nonce + self._xor_stream(payload, nonce)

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
                if blob is None or len(blob) <= 16:
                    return None
                raw = self._xor_stream(blob[16:], blob[:16])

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
