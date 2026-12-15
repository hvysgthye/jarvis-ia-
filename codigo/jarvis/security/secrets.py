"""
Gestor de Secretos (SecretProvider, EnvironmentSecretProvider, EncodedSecretProvider).
Fase III — Programa A / Cifrado Autenticado Fernet Fase B (TASK-B2).
"""

import base64
import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
from abc import ABC, abstractmethod
from typing import Dict, Optional, Tuple, Union
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF


_VAULT_HKDF_SALT = b"jarvis-ia-secret-vault-hkdf-salt-v2"
_VAULT_HKDF_INFO = b"jarvis-secret-vault-fernet-v2"


class SecretProvider(ABC):
    """Interfaz abstracta para proveedores de secretos."""

    @abstractmethod
    def get_secret(self, key: str) -> Optional[str]:
        pass


class EnvironmentSecretProvider(SecretProvider):
    """Proveedor de secretos basado en variables de entorno."""

    def get_secret(self, key: str) -> Optional[str]:
        return os.environ.get(key)


class EncodedSecretProvider(SecretProvider):
    """Proveedor de secretos en memoria protegidos con cifrado autenticado Fernet (HKDF-SHA256 + AES-CBC/HMAC)."""

    def __init__(self, master_key: Optional[Union[bytes, str]] = None):
        self._vault: Dict[str, str] = {}
        self._lock = threading.RLock()
        self._root_key_bytes, self._fernet, self._legacy_fernet = self._build_fernet_pair_with_root(master_key)

    @staticmethod
    def _derive_hkdf_fernet_key(key_bytes: bytes) -> bytes:
        hkdf = HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=_VAULT_HKDF_SALT,
            info=_VAULT_HKDF_INFO,
        )
        return base64.urlsafe_b64encode(hkdf.derive(key_bytes))

    @classmethod
    def _build_fernet_pair_with_root(
        cls, master_key: Optional[Union[bytes, str]]
    ) -> Tuple[bytes, Fernet, Optional[Fernet]]:
        raw_key: Optional[Union[bytes, str]] = master_key
        if raw_key is None:
            raw_key = os.environ.get("JARVIS_SECRET_MASTER_KEY")
        if raw_key is None:
            generated = Fernet.generate_key()
            return generated, Fernet(generated), None

        key_bytes = raw_key.encode("utf-8") if isinstance(raw_key, str) else bytes(raw_key)
        try:
            return key_bytes, Fernet(key_bytes), None
        except (ValueError, TypeError):
            primary = Fernet(cls._derive_hkdf_fernet_key(key_bytes))
            # Clave legacy SHA-256 sin sal únicamente para lectura migratoria transparente
            legacy = Fernet(base64.urlsafe_b64encode(hashlib.sha256(key_bytes).digest()))
            return key_bytes, primary, legacy

    @classmethod
    def _build_fernet_pair(cls, master_key: Optional[Union[bytes, str]]) -> Tuple[Fernet, Optional[Fernet]]:
        _, primary, legacy = cls._build_fernet_pair_with_root(master_key)
        return primary, legacy

    def derive_subkey(self, *, salt: bytes, info: bytes, length: int = 32) -> bytes:
        """Deriva una subclave simétrica separada por dominio (HKDF-SHA256) desde la clave maestra del vault."""
        hkdf = HKDF(
            algorithm=hashes.SHA256(),
            length=int(length),
            salt=salt,
            info=info,
        )
        return hkdf.derive(self._root_key_bytes)

    @classmethod
    def _build_fernet(cls, master_key: Optional[Union[bytes, str]]) -> Fernet:
        primary, _ = cls._build_fernet_pair(master_key)
        return primary

    def set_secret(self, key: str, value_raw: str) -> None:
        encrypted = self._fernet.encrypt(value_raw.encode("utf-8")).decode("utf-8")
        with self._lock:
            self._vault[key] = encrypted

    def get_secret(self, key: str) -> Optional[str]:
        with self._lock:
            encrypted = self._vault.get(key)
        if not encrypted:
            return None
        try:
            return self._fernet.decrypt(encrypted.encode("utf-8")).decode("utf-8")
        except InvalidToken as exc:
            if self._legacy_fernet is not None:
                try:
                    return self._legacy_fernet.decrypt(encrypted.encode("utf-8")).decode("utf-8")
                except InvalidToken:
                    pass
            raise ValueError("Secret decryption failed: invalid key or tampered ciphertext.") from exc

    def delete_secret(self, key: str) -> None:
        with self._lock:
            self._vault.pop(key, None)

    def has_secret(self, key: str) -> bool:
        with self._lock:
            return bool(self._vault.get(key))


class FileBackedSecretProvider(EncodedSecretProvider):
    """Bóveda persistente cifrada con Fernet en JSON atómico. En producción prohíbe .vault_key co-ubicado."""

    def __init__(
        self,
        vault_path: Union[str, Path] = "data/oauth_vault.json",
        master_key: Optional[Union[bytes, str]] = None,
    ):
        self._vault_path = Path(vault_path)
        self._vault_dir = self._vault_path.parent
        self._vault_dir.mkdir(parents=True, exist_ok=True)
        resolved_key = self._resolve_or_persist_master_key(master_key)
        super().__init__(master_key=resolved_key)
        self._load_vault()

    def _resolve_or_persist_master_key(
        self,
        master_key: Optional[Union[bytes, str]],
    ) -> Union[bytes, str]:
        if master_key is not None:
            return master_key
        env_key = os.environ.get("JARVIS_SECRET_MASTER_KEY", "").strip()
        if env_key:
            return env_key
        env_key_file = os.environ.get("JARVIS_SECRET_MASTER_KEY_FILE", "").strip()
        if env_key_file:
            key_file_path = Path(env_key_file)
            if key_file_path.is_file():
                file_key = key_file_path.read_bytes().strip()
                if file_key:
                    return file_key

        is_production = os.environ.get("JARVIS_ENV", "test").strip().lower() == "production"
        if is_production:
            raise ValueError(
                "JARVIS_SECRET_MASTER_KEY is required in production; co-located .vault_key inside data directory is forbidden."
            )

        key_path = self._vault_dir / ".vault_key"
        if key_path.is_file():
            existing = key_path.read_bytes().strip()
            if existing:
                return existing

        generated = Fernet.generate_key()
        self._atomic_write_bytes(key_path, generated)
        try:
            os.chmod(key_path, 0o600)
        except OSError:
            pass
        return generated

    @staticmethod
    def _atomic_write_bytes(target_path: Path, data: bytes) -> None:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{target_path.name}.",
            suffix=".tmp",
            dir=str(target_path.parent),
        )
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, target_path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    def _load_vault(self) -> None:
        if not self._vault_path.is_file():
            return
        raw_text = self._vault_path.read_text(encoding="utf-8").strip()
        if not raw_text:
            return
        payload = json.loads(raw_text)
        if not isinstance(payload, dict):
            return
        entries = payload.get("secrets") if isinstance(payload.get("secrets"), dict) else payload
        with self._lock:
            for k, v in entries.items():
                if isinstance(k, str) and isinstance(v, str) and v:
                    self._vault[k] = v

    def _persist_locked(self) -> None:
        serialized = json.dumps(dict(self._vault), indent=2, sort_keys=True).encode("utf-8")
        self._atomic_write_bytes(self._vault_path, serialized)

    def set_secret(self, key: str, value_raw: str) -> None:
        encrypted = self._fernet.encrypt(value_raw.encode("utf-8")).decode("utf-8")
        with self._lock:
            self._vault[key] = encrypted
            self._persist_locked()

    def delete_secret(self, key: str) -> None:
        with self._lock:
            existed = key in self._vault
            self._vault.pop(key, None)
            if existed:
                self._persist_locked()


def derive_vault_subkey(
    vault_dir: Union[str, Path],
    *,
    salt: bytes,
    info: bytes,
    length: int = 32,
    secret_vault: Optional[EncodedSecretProvider] = None,
) -> bytes:
    """
    Deriva una subclave simétrica persistente (HKDF-SHA256) desde el material raíz del vault
    sin modificar `oauth_vault.json`:
      1. `secret_vault.derive_subkey(...)` si se inyectó `FileBackedSecretProvider` o vault con clave persistente.
      2. `JARVIS_SECRET_MASTER_KEY` / `JARVIS_SECRET_MASTER_KEY_FILE`.
      3. En entornos no productivos: `.vault_key` persistente en `vault_dir` (creado atómicamente con 0o600).
      4. En producción sin clave externa: fallo fail-closed (`ValueError`).
    """
    if isinstance(secret_vault, FileBackedSecretProvider):
        return secret_vault.derive_subkey(salt=salt, info=info, length=length)

    env_key = os.environ.get("JARVIS_SECRET_MASTER_KEY", "").strip()
    root_bytes: Optional[bytes] = env_key.encode("utf-8") if env_key else None

    if root_bytes is None:
        env_key_file = os.environ.get("JARVIS_SECRET_MASTER_KEY_FILE", "").strip()
        if env_key_file:
            kf = Path(env_key_file)
            if kf.is_file():
                file_bytes = kf.read_bytes().strip()
                if file_bytes:
                    root_bytes = file_bytes

    if root_bytes is None:
        is_production = os.environ.get("JARVIS_ENV", "test").strip().lower() == "production"
        if is_production:
            raise ValueError(
                "JARVIS_SECRET_MASTER_KEY is required in production; co-located .vault_key inside data directory is forbidden."
            )
        vdir = Path(vault_dir)
        vdir.mkdir(parents=True, exist_ok=True)
        key_path = vdir / ".vault_key"
        if key_path.is_file():
            existing = key_path.read_bytes().strip()
            if existing:
                root_bytes = existing
        if root_bytes is None:
            generated = Fernet.generate_key()
            FileBackedSecretProvider._atomic_write_bytes(key_path, generated)
            try:
                os.chmod(key_path, 0o600)
            except OSError:
                pass
            root_bytes = generated

    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=int(length),
        salt=salt,
        info=info,
    )
    return hkdf.derive(root_bytes)
