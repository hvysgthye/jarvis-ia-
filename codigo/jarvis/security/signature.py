"""
Firma Digital de Eventos (EventSigner) para Garantizar Integridad mediante SHA256.
Fase III — Programa A.
"""

import json
import hashlib
import time
import uuid
from typing import Any, Dict
from .contracts import SecurityEvent


class EventSigner:
    """Firmador de auditoría mediante Hashing SHA256."""

    @staticmethod
    def sign_event(event_type: str, user_id: str, workspace_id: str, details: Dict[str, Any]) -> SecurityEvent:
        event_id = f"sec_{uuid.uuid4().hex[:8]}"
        timestamp_now = time.time()
        
        raw_str = f"{event_id}:{event_type}:{user_id}:{workspace_id}:{json.dumps(details, sort_keys=True)}:{timestamp_now}"
        sha_hash = hashlib.sha256(raw_str.encode("utf-8")).hexdigest()

        return SecurityEvent(
            event_id=event_id,
            event_type=event_type,
            user_id=user_id,
            workspace_id=workspace_id,
            details=details,
            integrity_hash=sha_hash,
            timestamp=timestamp_now
        )

    @staticmethod
    def verify_event(event: SecurityEvent) -> bool:
        raw_str = f"{event.event_id}:{event.event_type}:{event.user_id}:{event.workspace_id}:{json.dumps(event.details, sort_keys=True)}:{event.timestamp}"
        expected_hash = hashlib.sha256(raw_str.encode("utf-8")).hexdigest()
        return event.integrity_hash == expected_hash
