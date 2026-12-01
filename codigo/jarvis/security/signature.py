"""
Firma Digital de Eventos (EventSigner) para Garantizar Integridad mediante HMAC-SHA256.
Fase III — Programa A / Endurecimiento Criptográfico Fase B (TASK-B2).
"""

import hashlib
import hmac
import json
import os
import secrets
import time
import uuid
from typing import Any, Dict, Optional
from .contracts import SecurityEvent


class EventSigner:
    """Firmador autenticado de auditoría mediante HMAC-SHA256 con comparación en tiempo constante."""

    _process_fallback_key: bytes = secrets.token_bytes(32)

    @classmethod
    def _resolve_key(cls, secret_key: Optional[str] = None) -> bytes:
        if secret_key:
            return secret_key.encode("utf-8")
        env_key = os.environ.get("JARVIS_EVENT_SIGNING_KEY")
        if env_key:
            return env_key.encode("utf-8")
        if os.environ.get("JARVIS_ENV", "test").strip().lower() == "production":
            raise ValueError("JARVIS_EVENT_SIGNING_KEY is required in production.")
        return cls._process_fallback_key

    @classmethod
    def sign_event(
        cls,
        event_type: str,
        user_id: str,
        workspace_id: str,
        details: Dict[str, Any],
        secret_key: Optional[str] = None,
    ) -> SecurityEvent:
        event_id = f"sec_{uuid.uuid4().hex[:8]}"
        timestamp_now = time.time()

        raw_str = f"{event_id}:{event_type}:{user_id}:{workspace_id}:{json.dumps(details, sort_keys=True)}:{timestamp_now}"
        key = cls._resolve_key(secret_key)
        sig = hmac.new(key, raw_str.encode("utf-8"), hashlib.sha256).hexdigest()

        return SecurityEvent(
            event_id=event_id,
            event_type=event_type,
            user_id=user_id,
            workspace_id=workspace_id,
            details=details,
            integrity_hash=sig,
            timestamp=timestamp_now,
        )

    @classmethod
    def verify_event(cls, event: SecurityEvent, secret_key: Optional[str] = None) -> bool:
        if not event or not event.integrity_hash:
            return False
        raw_str = f"{event.event_id}:{event.event_type}:{event.user_id}:{event.workspace_id}:{json.dumps(event.details, sort_keys=True)}:{event.timestamp}"
        key = cls._resolve_key(secret_key)
        expected_hash = hmac.new(key, raw_str.encode("utf-8"), hashlib.sha256).hexdigest()
        return hmac.compare_digest(event.integrity_hash, expected_hash)
