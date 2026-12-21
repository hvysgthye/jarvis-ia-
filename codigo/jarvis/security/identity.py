"""
Gestión de Identidad y Sesiones (IdentityProvider, AuthenticationManager, SessionManager, CredentialStore).
Fase III — Programa A / Endurecimiento Criptográfico Fase B (TASK-B2).
"""

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time
from typing import Dict, Optional, Tuple
from .contracts import Role, UserIdentity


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
    """Gestor thread-safe de sesiones activas con tokens criptográficos, expiración TTL, cota LRU y persistencia opcional SQLite."""

    def __init__(self, default_ttl_seconds: float = 2592000.0, max_sessions: int = 10000, db_path: Optional[str] = None):
        if default_ttl_seconds <= 0:
            raise ValueError("default_ttl_seconds must be positive")
        self._default_ttl_seconds = float(default_ttl_seconds)
        self._max_sessions = max(16, int(max_sessions))
        self._db_path = db_path if (db_path and db_path != ":memory:") else None
        self._sessions: Dict[str, Tuple[UserIdentity, float]] = {}  # token -> (identity, expires_at)
        self._csrf_tokens: Dict[str, str] = {}  # token_hash -> csrf_token
        self._lock = threading.Lock()
        if self._db_path:
            self._ensure_schema()

    @staticmethod
    def _hash_token(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def _ensure_schema(self) -> None:
        assert self._db_path is not None
        parent = os.path.dirname(os.path.abspath(self._db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        conn = sqlite3.connect(self._db_path, timeout=5.0)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS auth_sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    username TEXT NOT NULL,
                    role TEXT NOT NULL,
                    permissions_json TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    expires_at REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS auth_csrf_tokens (
                    token_hash TEXT PRIMARY KEY,
                    csrf_token TEXT NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            conn.commit()
        finally:
            conn.close()

    def _persist_token(self, token: str, identity: UserIdentity, expires_at: float) -> None:
        if not self._db_path:
            return
        token_hash = self._hash_token(token)
        conn = sqlite3.connect(self._db_path, timeout=5.0)
        try:
            conn.execute(
                """
                INSERT OR REPLACE INTO auth_sessions
                (token_hash, user_id, username, role, permissions_json, metadata_json, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    token_hash,
                    identity.user_id,
                    identity.username,
                    identity.role.value,
                    json.dumps(list(identity.permissions or [])),
                    json.dumps(dict(identity.metadata or {})),
                    expires_at,
                ),
            )
            conn.commit()
        finally:
            conn.close()

    def _load_persisted_token(self, token: str, now: float) -> Optional[Tuple[UserIdentity, float]]:
        if not self._db_path:
            return None
        token_hash = self._hash_token(token)
        conn = sqlite3.connect(self._db_path, timeout=5.0)
        try:
            row = conn.execute(
                "SELECT user_id, username, role, permissions_json, metadata_json, expires_at FROM auth_sessions WHERE token_hash = ?",
                (token_hash,),
            ).fetchone()
            if not row:
                return None
            user_id, username, role_val, perms_json, meta_json, expires_at = row
            if now > float(expires_at):
                conn.execute("DELETE FROM auth_sessions WHERE token_hash = ?", (token_hash,))
                conn.commit()
                return None
            identity = UserIdentity(
                user_id=user_id,
                username=username,
                role=Role(role_val),
                permissions=list(json.loads(perms_json)),
                metadata=dict(json.loads(meta_json)),
            )
            return identity, float(expires_at)
        finally:
            conn.close()

    def _delete_persisted_token(self, token: str) -> None:
        if not self._db_path:
            return
        token_hash = self._hash_token(token)
        conn = sqlite3.connect(self._db_path, timeout=5.0)
        try:
            conn.execute("DELETE FROM auth_sessions WHERE token_hash = ?", (token_hash,))
            conn.commit()
        finally:
            conn.close()

    def _evict_expired_locked(self, now: float) -> int:
        expired_tokens = [tok for tok, (_, exp) in self._sessions.items() if now > exp]
        for tok in expired_tokens:
            self._sessions.pop(tok, None)
        return len(expired_tokens)

    def register_token(self, token: str, identity: UserIdentity, ttl_seconds: Optional[float] = None) -> str:
        """Registra explícitamente un token preacordado (p.ej. JARVIS_API_TOKEN bootstrap)."""
        cleaned = (token or "").strip()
        if len(cleaned) < 16:
            raise ValueError("bootstrap token must be at least 16 characters")
        effective_ttl = self._default_ttl_seconds if ttl_seconds is None else float(ttl_seconds)
        if effective_ttl <= 0:
            raise ValueError("ttl_seconds must be positive")
        expires_at = time.time() + effective_ttl
        with self._lock:
            now = time.time()
            if len(self._sessions) >= self._max_sessions:
                self._evict_expired_locked(now)
            while len(self._sessions) >= self._max_sessions:
                oldest_tok = next(iter(self._sessions))
                self._sessions.pop(oldest_tok, None)
            self._sessions[cleaned] = (identity, expires_at)
        self._persist_token(cleaned, identity, expires_at)
        return cleaned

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
        self._persist_token(token, identity, expires_at)
        return token

    def validate_session(self, token: str) -> Optional[UserIdentity]:
        if not token:
            return None
        now = time.time()
        if self._db_path:
            persisted = self._load_persisted_token(token, now)
            if persisted is None:
                with self._lock:
                    self._sessions.pop(token, None)
                return None
            identity, expires_at = persisted
            with self._lock:
                self._sessions[token] = (identity, expires_at)
            return identity

        with self._lock:
            entry = self._sessions.get(token)
            if entry is not None:
                identity, expires_at = entry
                if now > expires_at:
                    self._sessions.pop(token, None)
                else:
                    return identity
        return None

    def issue_csrf_token(self, session_token: str) -> str:
        tok_hash = self._hash_token(session_token)
        csrf_tok = secrets.token_urlsafe(32)
        now = time.time()
        with self._lock:
            self._csrf_tokens[tok_hash] = csrf_tok
            if len(self._csrf_tokens) > self._max_sessions:
                oldest_hash = next(iter(self._csrf_tokens))
                self._csrf_tokens.pop(oldest_hash, None)
        if self._db_path:
            conn = sqlite3.connect(self._db_path, timeout=5.0)
            try:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO auth_csrf_tokens (token_hash, csrf_token, updated_at)
                    VALUES (?, ?, ?)
                    """,
                    (tok_hash, csrf_tok, now),
                )
                conn.commit()
            finally:
                conn.close()
        return csrf_tok

    def get_csrf_token(self, session_token: str) -> Optional[str]:
        if not session_token:
            return None
        tok_hash = self._hash_token(session_token)
        with self._lock:
            cached = self._csrf_tokens.get(tok_hash)
            if cached:
                return cached
        if self._db_path:
            conn = sqlite3.connect(self._db_path, timeout=5.0)
            try:
                row = conn.execute(
                    "SELECT csrf_token FROM auth_csrf_tokens WHERE token_hash = ?",
                    (tok_hash,),
                ).fetchone()
                if row and row[0]:
                    csrf_tok = str(row[0])
                    with self._lock:
                        self._csrf_tokens[tok_hash] = csrf_tok
                    return csrf_tok
            finally:
                conn.close()
        return None

    def revoke_csrf_token(self, session_token: str) -> None:
        if not session_token:
            return
        tok_hash = self._hash_token(session_token)
        with self._lock:
            self._csrf_tokens.pop(tok_hash, None)
        if self._db_path:
            conn = sqlite3.connect(self._db_path, timeout=5.0)
            try:
                conn.execute("DELETE FROM auth_csrf_tokens WHERE token_hash = ?", (tok_hash,))
                conn.commit()
            finally:
                conn.close()

    def revoke_session(self, token: str) -> None:
        with self._lock:
            self._sessions.pop(token, None)
        self._delete_persisted_token(token)
        self.revoke_csrf_token(token)

    def cleanup_expired(self) -> int:
        now = time.time()
        with self._lock:
            expired_tokens = [tok for tok, (_, exp) in self._sessions.items() if now > exp]
            ram_expired_hashes = {self._hash_token(tok) for tok in expired_tokens}
            for tok in expired_tokens:
                self._sessions.pop(tok, None)
        cleaned = len(expired_tokens)
        if self._db_path:
            conn = sqlite3.connect(self._db_path, timeout=5.0)
            try:
                rows = conn.execute(
                    "SELECT token_hash FROM auth_sessions WHERE expires_at < ?",
                    (now,),
                ).fetchall()
                conn.execute("DELETE FROM auth_sessions WHERE expires_at < ?", (now,))
                conn.commit()
                for (token_hash,) in rows:
                    if token_hash not in ram_expired_hashes:
                        cleaned += 1
            finally:
                conn.close()
        return cleaned

    def purge_by_source(self, source: str) -> int:
        with self._lock:
            matching_tokens = [
                tok
                for tok, (identity, _) in self._sessions.items()
                if (identity.metadata or {}).get("source") == source
            ]
            ram_purged_hashes = {self._hash_token(tok) for tok in matching_tokens}
            for tok in matching_tokens:
                self._sessions.pop(tok, None)
        purged = len(matching_tokens)
        if self._db_path:
            conn = sqlite3.connect(self._db_path, timeout=5.0)
            try:
                rows = conn.execute(
                    "SELECT token_hash, metadata_json FROM auth_sessions"
                ).fetchall()
                to_delete = []
                for token_hash, metadata_json in rows:
                    try:
                        meta = json.loads(metadata_json)
                    except (TypeError, ValueError):
                        meta = {}
                    if isinstance(meta, dict) and meta.get("source") == source:
                        to_delete.append(token_hash)
                if to_delete:
                    conn.executemany(
                        "DELETE FROM auth_sessions WHERE token_hash = ?",
                        [(h,) for h in to_delete],
                    )
                    conn.commit()
                    for token_hash in to_delete:
                        if token_hash not in ram_purged_hashes:
                            purged += 1
            finally:
                conn.close()
        return purged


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
