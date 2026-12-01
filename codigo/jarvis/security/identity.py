"""
Gestión de Identidad y Sesiones (IdentityProvider, AuthenticationManager, SessionManager, CredentialStore).
Fase III — Programa A / Endurecimiento Criptográfico Fase B (TASK-B2).
"""

import hashlib
import hmac
import secrets
import threading
import time
from typing import Dict, Optional, Tuple
from .contracts import UserIdentity


class CredentialStore:
    """Almacén seguro de credenciales con hashing scrypt + salt aleatorio y comparación en tiempo constante."""

    SCRYPT_N = 16384
    SCRYPT_R = 8
    SCRYPT_P = 1
    SCRYPT_DKLEN = 32

    def __init__(self):
        self._credentials: Dict[str, str] = {}  # username -> scrypt$n$r$p$salt_hex$dk_hex
        self._lock = threading.Lock()

    def register_user(self, username: str, password_raw: str) -> None:
        if not username or not username.strip():
            raise ValueError("username must not be empty")
        if not password_raw:
            raise ValueError("password must not be empty")

        salt = secrets.token_bytes(16)
        dk = hashlib.scrypt(
            password_raw.encode("utf-8"),
            salt=salt,
            n=self.SCRYPT_N,
            r=self.SCRYPT_R,
            p=self.SCRYPT_P,
            dklen=self.SCRYPT_DKLEN,
        )
        encoded = f"scrypt${self.SCRYPT_N}${self.SCRYPT_R}${self.SCRYPT_P}${salt.hex()}${dk.hex()}"
        with self._lock:
            self._credentials[username] = encoded

    def verify_password(self, username: str, password_raw: str) -> bool:
        with self._lock:
            stored_hash = self._credentials.get(username)
        if not stored_hash or not password_raw:
            return False

        parts = stored_hash.split("$")
        if len(parts) != 6 or parts[0] != "scrypt":
            return False

        try:
            n = int(parts[1])
            r = int(parts[2])
            p = int(parts[3])
            salt = bytes.fromhex(parts[4])
            expected_dk = bytes.fromhex(parts[5])
        except ValueError:
            return False

        computed_dk = hashlib.scrypt(
            password_raw.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            dklen=len(expected_dk),
        )
        return hmac.compare_digest(computed_dk, expected_dk)


class IdentityProvider:
    """Proveedor thread-safe de identidades y roles."""

    def __init__(self):
        self._identities: Dict[str, UserIdentity] = {}
        self._lock = threading.Lock()

    def register_identity(self, identity: UserIdentity) -> None:
        with self._lock:
            self._identities[identity.user_id] = identity

    def get_identity(self, user_id: str) -> Optional[UserIdentity]:
        with self._lock:
            return self._identities.get(user_id)

    def get_identity_by_username(self, username: str) -> Optional[UserIdentity]:
        with self._lock:
            for identity in self._identities.values():
                if hmac.compare_digest(identity.username, username):
                    return identity
        return None


class SessionManager:
    """Gestor thread-safe de sesiones activas con tokens criptográficos, expiración TTL y cota LRU."""

    def __init__(self, default_ttl_seconds: float = 3600.0, max_sessions: int = 10000):
        if default_ttl_seconds <= 0:
            raise ValueError("default_ttl_seconds must be positive")
        self._default_ttl_seconds = float(default_ttl_seconds)
        self._max_sessions = max(16, int(max_sessions))
        self._sessions: Dict[str, Tuple[UserIdentity, float]] = {}  # token -> (identity, expires_at)
        self._lock = threading.Lock()

    def _evict_expired_locked(self, now: float) -> int:
        expired_tokens = [tok for tok, (_, exp) in self._sessions.items() if now > exp]
        for tok in expired_tokens:
            self._sessions.pop(tok, None)
        return len(expired_tokens)

    def create_session(self, identity: UserIdentity, ttl_seconds: Optional[float] = None) -> str:
        effective_ttl = self._default_ttl_seconds if ttl_seconds is None else float(ttl_seconds)
        if effective_ttl <= 0:
            raise ValueError("ttl_seconds must be positive")

        token = f"sess_{secrets.token_urlsafe(32)}"
        now = time.time()
        expires_at = now + effective_ttl
        with self._lock:
            if len(self._sessions) >= self._max_sessions:
                self._evict_expired_locked(now)
            while len(self._sessions) >= self._max_sessions:
                oldest_tok = next(iter(self._sessions))
                self._sessions.pop(oldest_tok, None)
            self._sessions[token] = (identity, expires_at)
        return token

    def validate_session(self, token: str) -> Optional[UserIdentity]:
        if not token:
            return None
        now = time.time()
        with self._lock:
            entry = self._sessions.get(token)
            if not entry:
                return None
            identity, expires_at = entry
            if now > expires_at:
                self._sessions.pop(token, None)
                return None
            return identity

    def revoke_session(self, token: str) -> None:
        with self._lock:
            self._sessions.pop(token, None)

    def cleanup_expired(self) -> int:
        now = time.time()
        with self._lock:
            expired_tokens = [tok for tok, (_, exp) in self._sessions.items() if now > exp]
            for tok in expired_tokens:
                self._sessions.pop(tok, None)
            return len(expired_tokens)


class AuthenticationManager:
    """Manager unificado de autenticación con protección contra account takeover."""

    def __init__(
        self,
        credential_store: CredentialStore,
        identity_provider: IdentityProvider,
        session_manager: SessionManager,
    ):
        self._cred_store = credential_store
        self._id_provider = identity_provider
        self._sess_manager = session_manager

    def authenticate(
        self,
        username: str,
        password_raw: str,
        user_id: Optional[str] = None,
    ) -> Optional[str]:
        if not self._cred_store.verify_password(username, password_raw):
            return None

        if user_id is not None:
            identity = self._id_provider.get_identity(user_id)
            if not identity or not hmac.compare_digest(identity.username, username):
                return None
        else:
            identity = self._id_provider.get_identity_by_username(username)
            if not identity:
                return None

        return self._sess_manager.create_session(identity)
