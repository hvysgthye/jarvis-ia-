"""
Gestor OAuth2 + PKCE para Google (Gmail + Google Drive) respaldado por SecretProvider.

Cumple estricto aislamiento de dependencias (stdlib + httpx + SecretProvider) y
contratos inmutables (@dataclass(frozen=True)).
"""

import base64
from dataclasses import dataclass
import hashlib
import os
import secrets
import shutil
import threading
import time
import urllib.parse
from typing import Any, Dict, Optional

import httpx

from .secrets import SecretProvider


@dataclass(frozen=True)
class _PendingOAuthState:
    workspace_id: str
    user_id: str
    code_verifier: str
    redirect_uri: str
    expires_at: float


class GoogleOAuthManager:
    """Gestiona credenciales cliente, flujo PKCE OAuth2 y estado de conexión Google aislado por (workspace_id, user_id)."""

    AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
    TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
    USERINFO_ENDPOINT = "https://www.googleapis.com/oauth2/v2/userinfo"
    DEFAULT_SCOPES = (
        "https://www.googleapis.com/auth/gmail.modify "
        "https://www.googleapis.com/auth/gmail.compose "
        "https://www.googleapis.com/auth/gmail.send "
        "https://www.googleapis.com/auth/drive "
        "https://www.googleapis.com/auth/userinfo.email"
    )
    STATE_TTL_SECONDS = 600.0
    DEFAULT_WORKSPACE_ID = "default_workspace"
    DEFAULT_USER_ID = "default_user"

    def __init__(
        self,
        secret_vault: SecretProvider,
        default_redirect_uri: Optional[str] = None,
        transport: Optional[httpx.BaseTransport] = None,
        allowed_redirect_uris: Optional[tuple[str, ...]] = None,
    ) -> None:
        self._secret_vault = secret_vault
        self._default_redirect_uri = (
            default_redirect_uri
            or os.environ.get("GOOGLE_OAUTH_REDIRECT_URI")
            or "http://127.0.0.1:8000/api/v1/integrations/google/oauth/callback"
        ).strip()
        self._allowed_redirect_uris_override = allowed_redirect_uris
        self._transport = transport
        self._lock = threading.Lock()
        self._pending_states: Dict[str, _PendingOAuthState] = {}

    @classmethod
    def _normalize_scope(cls, workspace_id: Optional[str], user_id: Optional[str]) -> tuple[str, str]:
        ws = (workspace_id or cls.DEFAULT_WORKSPACE_ID).strip() or cls.DEFAULT_WORKSPACE_ID
        uid = (user_id or cls.DEFAULT_USER_ID).strip() or cls.DEFAULT_USER_ID
        return ws, uid

    @classmethod
    def _scoped_key(cls, field: str, workspace_id: Optional[str], user_id: Optional[str]) -> str:
        ws, uid = cls._normalize_scope(workspace_id, user_id)
        return f"oauth:google:{ws}:{uid}:{field}"

    def _allowed_redirect_uris(self) -> set[str]:
        allowed = {self._default_redirect_uri}
        if self._allowed_redirect_uris_override:
            for item in self._allowed_redirect_uris_override:
                cleaned = (item or "").strip()
                if cleaned:
                    allowed.add(cleaned)
        raw_env = os.environ.get("JARVIS_OAUTH_ALLOWED_REDIRECT_URIS", "")
        for item in raw_env.split(","):
            cleaned = item.strip()
            if cleaned:
                allowed.add(cleaned)
        return allowed

    def _validate_redirect_uri(self, redirect_uri: str) -> str:
        cleaned = (redirect_uri or "").strip()
        if not cleaned:
            return self._default_redirect_uri
        parsed = urllib.parse.urlparse(cleaned)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError("Invalid redirect_uri format.")
        if cleaned not in self._allowed_redirect_uris():
            raise ValueError("Unauthorized redirect_uri: not in allowed OAuth redirect allowlist.")
        return cleaned

    def _get_vault_secret(self, key: str) -> Optional[str]:
        try:
            val = self._secret_vault.get_secret(key)
            return val.strip() if isinstance(val, str) and val.strip() else None
        except Exception:
            return None

    def _get_scoped_secret(
        self,
        field: str,
        workspace_id: Optional[str] = None,
        user_id: Optional[str] = None,
        *,
        allow_legacy_default: bool = True,
    ) -> Optional[str]:
        ws, uid = self._normalize_scope(workspace_id, user_id)
        val = self._get_vault_secret(self._scoped_key(field, ws, uid))
        if val:
            return val
        # Compatibilidad estrictamente acotada al scope por defecto (jamás fugar entre workspaces/usuarios)
        if allow_legacy_default and ws == self.DEFAULT_WORKSPACE_ID and uid == self.DEFAULT_USER_ID:
            return self._get_vault_secret(field)
        return None

    def _set_vault_secret(self, key: str, value: str) -> None:
        setter = getattr(self._secret_vault, "set_secret", None)
        if not callable(setter):
            raise RuntimeError("Configured SecretProvider does not support set_secret().")
        setter(key, value)

    def _set_scoped_secret(
        self,
        field: str,
        value: str,
        workspace_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> None:
        self._set_vault_secret(self._scoped_key(field, workspace_id, user_id), value)

    def _delete_vault_secret(self, key: str) -> None:
        deleter = getattr(self._secret_vault, "delete_secret", None)
        if callable(deleter):
            deleter(key)

    def _delete_scoped_secret(
        self,
        field: str,
        workspace_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> None:
        ws, uid = self._normalize_scope(workspace_id, user_id)
        self._delete_vault_secret(self._scoped_key(field, ws, uid))
        if ws == self.DEFAULT_WORKSPACE_ID and uid == self.DEFAULT_USER_ID:
            self._delete_vault_secret(field)

    def _resolve_client_credentials(
        self,
        workspace_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> tuple[Optional[str], Optional[str]]:
        client_id = (
            self._get_scoped_secret("GOOGLE_CLIENT_ID", workspace_id, user_id)
            or (os.environ.get("GOOGLE_CLIENT_ID") or "").strip()
            or None
        )
        client_secret = (
            self._get_scoped_secret("GOOGLE_CLIENT_SECRET", workspace_id, user_id)
            or (os.environ.get("GOOGLE_CLIENT_SECRET") or "").strip()
            or None
        )
        return client_id, client_secret

    def get_access_token(
        self,
        workspace_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> Optional[str]:
        return self._get_scoped_secret("GOOGLE_ACCESS_TOKEN", workspace_id, user_id)

    def get_refresh_token(
        self,
        workspace_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> Optional[str]:
        return self._get_scoped_secret("GOOGLE_REFRESH_TOKEN", workspace_id, user_id)

    def _make_client(self, timeout: float = 15.0) -> httpx.Client:
        kwargs: Dict[str, Any] = {"timeout": timeout}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.Client(**kwargs)

    def _prune_expired_states_locked(self, now: float) -> None:
        expired = [st for st, info in self._pending_states.items() if now > info.expires_at]
        for st in expired:
            self._pending_states.pop(st, None)

    def get_status(
        self,
        workspace_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        ws, uid = self._normalize_scope(workspace_id, user_id)
        vault_has_tokens = bool(
            self._get_scoped_secret("GOOGLE_ACCESS_TOKEN", ws, uid)
            or self._get_scoped_secret("GOOGLE_REFRESH_TOKEN", ws, uid)
        )
        env_has_tokens = any(
            bool((os.environ.get(name) or "").strip())
            for name in (
                "GMAIL_ACCESS_TOKEN",
                "GDRIVE_ACCESS_TOKEN",
                "GOOGLE_ACCESS_TOKEN",
                "GOOGLE_REFRESH_TOKEN",
            )
        )
        gmail_cli_available = bool(shutil.which("gmail"))
        gdrive_cli_available = bool(shutil.which("gdrive"))

        if vault_has_tokens:
            auth_source = "oauth_vault"
        elif env_has_tokens:
            auth_source = "env"
        elif gmail_cli_available or gdrive_cli_available:
            auth_source = "cli"
        else:
            auth_source = "none"

        client_id, client_secret = self._resolve_client_credentials(ws, uid)
        connected_email = (
            self._get_scoped_secret("GOOGLE_CONNECTED_EMAIL", ws, uid)
            or (os.environ.get("GOOGLE_CONNECTED_EMAIL") or "").strip()
        )
        return {
            "configured": auth_source != "none",
            "auth_source": auth_source,
            "connected_email": connected_email,
            "has_client_credentials": bool(client_id and client_secret),
            "gmail_cli_available": gmail_cli_available,
            "gdrive_cli_available": gdrive_cli_available,
            "redirect_uri": self._default_redirect_uri,
            "workspace_id": ws,
            "user_id": uid,
        }

    def save_client_credentials(
        self,
        client_id: str,
        client_secret: str,
        workspace_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        cid = (client_id or "").strip()
        csec = (client_secret or "").strip()
        if not cid or not csec:
            raise ValueError("client_id and client_secret are required.")
        ws, uid = self._normalize_scope(workspace_id, user_id)
        self._set_scoped_secret("GOOGLE_CLIENT_ID", cid, ws, uid)
        self._set_scoped_secret("GOOGLE_CLIENT_SECRET", csec, ws, uid)
        return {"ok": True, "has_client_credentials": True, "workspace_id": ws, "user_id": uid}

    def start_authorization(
        self,
        workspace_id: str = "default_workspace",
        redirect_uri: Optional[str] = None,
        user_id: str = "default_user",
    ) -> Dict[str, str]:
        ws, uid = self._normalize_scope(workspace_id, user_id)
        client_id, client_secret = self._resolve_client_credentials(ws, uid)
        if not client_id or not client_secret:
            raise ValueError("Google OAuth client credentials are not configured.")

        resolved_redirect = self._validate_redirect_uri(redirect_uri or self._default_redirect_uri)
        code_verifier = secrets.token_urlsafe(64)
        digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
        code_challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
        state = secrets.token_urlsafe(32)
        now = time.time()

        with self._lock:
            self._prune_expired_states_locked(now)
            self._pending_states[state] = _PendingOAuthState(
                workspace_id=ws,
                user_id=uid,
                code_verifier=code_verifier,
                redirect_uri=resolved_redirect,
                expires_at=now + self.STATE_TTL_SECONDS,
            )

        params = {
            "client_id": client_id,
            "redirect_uri": resolved_redirect,
            "response_type": "code",
            "scope": self.DEFAULT_SCOPES,
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        authorization_url = f"{self.AUTH_ENDPOINT}?{urllib.parse.urlencode(params)}"
        return {
            "authorization_url": authorization_url,
            "state": state,
            "redirect_uri": resolved_redirect,
        }

    def handle_callback(self, code: str, state: str) -> Dict[str, Any]:
        auth_code = (code or "").strip()
        auth_state = (state or "").strip()
        if not auth_code or not auth_state:
            raise ValueError("Missing OAuth code or state.")

        now = time.time()
        with self._lock:
            self._prune_expired_states_locked(now)
            pending = self._pending_states.pop(auth_state, None)

        if pending is None or now > pending.expires_at:
            raise ValueError("Invalid or expired OAuth state.")

        ws, uid = pending.workspace_id, pending.user_id
        client_id, client_secret = self._resolve_client_credentials(ws, uid)
        if not client_id or not client_secret:
            raise ValueError("Google OAuth client credentials are not configured.")

        with self._make_client(timeout=15.0) as client:
            token_resp = client.post(
                self.TOKEN_ENDPOINT,
                data={
                    "code": auth_code,
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "redirect_uri": pending.redirect_uri,
                    "grant_type": "authorization_code",
                    "code_verifier": pending.code_verifier,
                },
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            token_resp.raise_for_status()
            token_payload = token_resp.json()

            access_token = str(token_payload.get("access_token") or "").strip()
            if not access_token:
                raise ValueError("Token exchange succeeded without access_token.")

            self._set_scoped_secret("GOOGLE_ACCESS_TOKEN", access_token, ws, uid)
            refresh_token = str(token_payload.get("refresh_token") or "").strip()
            if refresh_token:
                self._set_scoped_secret("GOOGLE_REFRESH_TOKEN", refresh_token, ws, uid)

            connected_email = ""
            try:
                info_resp = client.get(
                    self.USERINFO_ENDPOINT,
                    headers={"Authorization": f"Bearer {access_token}"},
                )
                if info_resp.status_code == 200:
                    info_json = info_resp.json()
                    connected_email = str(info_json.get("email") or "").strip()
            except Exception:
                connected_email = ""

            if connected_email:
                self._set_scoped_secret("GOOGLE_CONNECTED_EMAIL", connected_email, ws, uid)

        return {
            "ok": True,
            "connected_email": connected_email,
            "workspace_id": ws,
            "user_id": uid,
        }

    def disconnect(
        self,
        workspace_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        ws, uid = self._normalize_scope(workspace_id, user_id)
        for key in (
            "GOOGLE_ACCESS_TOKEN",
            "GOOGLE_REFRESH_TOKEN",
            "GOOGLE_CONNECTED_EMAIL",
            "GMAIL_ACCESS_TOKEN",
            "GDRIVE_ACCESS_TOKEN",
        ):
            self._delete_scoped_secret(key, ws, uid)
        return {"ok": True, "disconnected": True, "workspace_id": ws, "user_id": uid}
