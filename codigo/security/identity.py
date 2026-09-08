"""
Gestión de Identidad y Sesiones (IdentityProvider, AuthenticationManager, SessionManager, CredentialStore).
Fase III — Programa A.
"""

import time
import uuid
import hashlib
from typing import Dict, Optional, List
from .contracts import Role, UserIdentity


class CredentialStore:
    """Almacén seguro de credenciales cifradas/hasheadas."""

    def __init__(self):
        self._credentials: Dict[str, str] = {}  # username -> password_hash

    def register_user(self, username: str, password_raw: str) -> None:
        pass_hash = hashlib.sha256(password_raw.encode("utf-8")).hexdigest()
        self._credentials[username] = pass_hash

    def verify_password(self, username: str, password_raw: str) -> bool:
        stored_hash = self._credentials.get(username)
        if not stored_hash:
            return False
        pass_hash = hashlib.sha256(password_raw.encode("utf-8")).hexdigest()
        return stored_hash == pass_hash


class IdentityProvider:
    """Proveedor de identidades y roles."""

    def __init__(self):
        self._identities: Dict[str, UserIdentity] = {}

    def register_identity(self, identity: UserIdentity) -> None:
        self._identities[identity.user_id] = identity

    def get_identity(self, user_id: str) -> Optional[UserIdentity]:
        return self._identities.get(user_id)


class SessionManager:
    """Gestor de sesiones activas."""

    def __init__(self):
        self._sessions: Dict[str, UserIdentity] = {}  # token -> identity

    def create_session(self, identity: UserIdentity) -> str:
        token = f"sess_{uuid.uuid4().hex}"
        self._sessions[token] = identity
        return token

    def validate_session(self, token: str) -> Optional[UserIdentity]:
        return self._sessions.get(token)

    def revoke_session(self, token: str) -> None:
        self._sessions.pop(token, None)


class AuthenticationManager:
    """Manager unificado de autenticación."""

    def __init__(self, credential_store: CredentialStore, identity_provider: IdentityProvider, session_manager: SessionManager):
        self._cred_store = credential_store
        self._id_provider = identity_provider
        self._sess_manager = session_manager

    def authenticate(self, username: str, password_raw: str, user_id: str) -> Optional[str]:
        if not self._cred_store.verify_password(username, password_raw):
            return None
        identity = self._id_provider.get_identity(user_id)
        if not identity:
            return None
        return self._sess_manager.create_session(identity)
