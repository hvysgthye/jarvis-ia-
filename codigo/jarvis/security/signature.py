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
from typing import Any, Dict, Mapping, Optional
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from .contracts import SecurityEvent


def _json_canonical(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _json_canonical(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_json_canonical(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


class EventSigner:
    """Firmador autenticado de auditoría y planes ADR-002 mediante HMAC-SHA256 en tiempo constante."""

    _process_fallback_key: bytes = secrets.token_bytes(32)
    _derived_master_keys: Dict[str, bytes] = {}

    @classmethod
    def _resolve_key(cls, secret_key: Optional[str] = None) -> bytes:
        if secret_key:
            return secret_key.encode("utf-8")
        env_key = os.environ.get("JARVIS_EVENT_SIGNING_KEY")
        if env_key:
            return env_key.encode("utf-8")
        if os.environ.get("JARVIS_ENV", "test").strip().lower() == "production":
            raise ValueError("JARVIS_EVENT_SIGNING_KEY is required in production.")
        master_key = os.environ.get("JARVIS_SECRET_MASTER_KEY", "").strip()
        if master_key:
            cached = cls._derived_master_keys.get(master_key)
            if cached is not None:
                return cached
            derived = HKDF(
                algorithm=hashes.SHA256(),
                length=32,
                salt=b"jarvis-event-signer-v1",
                info=b"jarvis-event-signing-key",
            ).derive(master_key.encode("utf-8"))
            if len(cls._derived_master_keys) >= 16:
                cls._derived_master_keys.clear()
            cls._derived_master_keys[master_key] = derived
            return derived
        return cls._process_fallback_key

    @classmethod
    def sign_payload(
        cls,
        *,
        event_id: str,
        event_type: str,
        user_id: str,
        workspace_id: str,
        details: Mapping[str, Any],
        timestamp: float,
        secret_key: Optional[str] = None,
    ) -> str:
        canonical = json.dumps(_json_canonical(details), sort_keys=True, separators=(",", ":"))
        raw_str = f"{event_id}:{event_type}:{user_id}:{workspace_id}:{canonical}:{timestamp}"
        key = cls._resolve_key(secret_key)
        return hmac.new(key, raw_str.encode("utf-8"), hashlib.sha256).hexdigest()

    @classmethod
    def verify_payload(
        cls,
        *,
        event_id: str,
        event_type: str,
        user_id: str,
        workspace_id: str,
        details: Mapping[str, Any],
        timestamp: float,
        signature: str,
        secret_key: Optional[str] = None,
    ) -> bool:
        if not signature:
            return False
        expected = cls.sign_payload(
            event_id=event_id,
            event_type=event_type,
            user_id=user_id,
            workspace_id=workspace_id,
            details=details,
            timestamp=timestamp,
            secret_key=secret_key,
        )
        return hmac.compare_digest(signature, expected)

    @classmethod
    def sign_confirmation_plan(
        cls,
        mission_id: str,
        workspace_id: str,
        frozen_plan: Mapping[str, Any],
        secret_key: Optional[str] = None,
    ) -> str:
        """Firma HMAC-SHA256 de un plan ADR-002 congelado en servidor para prevenir manipulación en disco/RAM."""
        canonical = json.dumps(_json_canonical(frozen_plan), sort_keys=True, separators=(",", ":"))
        raw_str = f"adr002-plan-v1:{mission_id}:{workspace_id}:{canonical}"
        key = cls._resolve_key(secret_key)
        return hmac.new(key, raw_str.encode("utf-8"), hashlib.sha256).hexdigest()

    @classmethod
    def verify_confirmation_plan(
        cls,
        mission_id: str,
        workspace_id: str,
        frozen_plan: Mapping[str, Any],
        signature: str,
        secret_key: Optional[str] = None,
    ) -> bool:
        if not signature:
            return False
        expected = cls.sign_confirmation_plan(mission_id, workspace_id, frozen_plan, secret_key=secret_key)
        return hmac.compare_digest(signature, expected)

    @classmethod
    def sign_event(
        cls,
        event_type: str,
        user_id: str,
        workspace_id: str,
        details: Dict[str, Any],
        secret_key: Optional[str] = None,
    ) -> SecurityEvent:
        event_id = f"sec_{uuid.uuid4().hex}"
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
