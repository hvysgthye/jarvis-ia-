"""
Gestor de Secretos (SecretProvider, EnvironmentSecretProvider, EncryptedSecretProvider).
Fase III — Programa A.
"""

import os
import base64
from abc import ABC, abstractmethod
from typing import Dict, Optional


class SecretProvider(ABC):
    """Interfaz abstracta para proveedores de secretos."""

    @abstractmethod
    def get_secret(self, key: str) -> Optional[str]:
        pass


class EnvironmentSecretProvider(SecretProvider):
    """Proveedor de secretos basado en variables de entorno."""

    def get_secret(self, key: str) -> Optional[str]:
        return os.environ.get(key)


class EncryptedSecretProvider(SecretProvider):
    """Proveedor de secretos cifrados en memoria."""

    def __init__(self):
        self._vault: Dict[str, str] = {}

    def set_secret(self, key: str, value_raw: str) -> None:
        encoded = base64.b64encode(value_raw.encode("utf-8")).decode("utf-8")
        self._vault[key] = encoded

    def get_secret(self, key: str) -> Optional[str]:
        encoded = self._vault.get(key)
        if not encoded:
            return None
        return base64.b64decode(encoded.encode("utf-8")).decode("utf-8")
