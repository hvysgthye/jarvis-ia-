"""
Gestor de Secretos (SecretProvider, EnvironmentSecretProvider, EncodedSecretProvider).
Fase III — Programa A / Cifrado Autenticado Fernet Fase B (TASK-B2).
"""

import base64
import hashlib
import os
import threading
from abc import ABC, abstractmethod
from typing import Dict, Optional, Union
from cryptography.fernet import Fernet, InvalidToken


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
    """Proveedor de secretos en memoria protegidos con cifrado autenticado Fernet (AES-CBC + HMAC-SHA256)."""

    def __init__(self, master_key: Optional[Union[bytes, str]] = None):
        self._vault: Dict[str, str] = {}
        self._lock = threading.Lock()
        self._fernet = self._build_fernet(master_key)

    @staticmethod
    def _build_fernet(master_key: Optional[Union[bytes, str]]) -> Fernet:
        raw_key: Optional[Union[bytes, str]] = master_key
        if raw_key is None:
            raw_key = os.environ.get("JARVIS_SECRET_MASTER_KEY")
        if raw_key is None:
            return Fernet(Fernet.generate_key())

        key_bytes = raw_key.encode("utf-8") if isinstance(raw_key, str) else raw_key
        try:
            return Fernet(key_bytes)
        except (ValueError, TypeError):
            derived = base64.urlsafe_b64encode(hashlib.sha256(key_bytes).digest())
            return Fernet(derived)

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
            raise ValueError("Secret decryption failed: invalid key or tampered ciphertext.") from exc
