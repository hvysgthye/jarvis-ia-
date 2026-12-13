"""
Almacén Transaccional de Planes Congelados ADR-002 (PendingConfirmationStore).

Persiste en SQLite WAL (o memoria en modo test/mock) el plan exacto que requiere
confirmación humana, firmado con HMAC-SHA256 mediante `EventSigner`, con consumo
atómico single-use y aislamiento estricto por `workspace_id`.
"""

from dataclasses import dataclass
import json
import os
import sqlite3
import threading
import time
from typing import Any, Dict, Mapping, Optional

from jarvis.security.signature import EventSigner


RESERVED_CONFIRMATION_KEYS = frozenset(
    {
        "user_confirmed",
        "confirmed_by",
        "confirmation_ticket_id",
        "confirmation_signature",
        "confirmation_proof",
        "confirmed_target",
        "frozen_plan",
        "internal_plan",
        "security_policies",
    }
)


def strip_untrusted_confirmation_keys(metadata: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """Elimina cualquier clave de control de confirmación inyectada por un cliente."""
    if not metadata:
        return {}
    return {
        str(k): v
        for k, v in metadata.items()
        if str(k).strip().lower() not in RESERVED_CONFIRMATION_KEYS
    }


def build_confirmation_proof_payload(
    *,
    mission_id: str,
    workspace_id: str,
    target_capability: str,
    approved_by: str,
) -> Dict[str, str]:
    return {
        "mission_id": str(mission_id),
        "workspace_id": str(workspace_id),
        "target_capability": str(target_capability),
        "approved_by": str(approved_by),
    }


def sign_server_confirmation_proof(
    *,
    mission_id: str,
    workspace_id: str,
    target_capability: str,
    approved_by: str,
) -> str:
    payload = build_confirmation_proof_payload(
        mission_id=mission_id,
        workspace_id=workspace_id,
        target_capability=target_capability,
        approved_by=approved_by,
    )
    return EventSigner.sign_confirmation_plan(mission_id, workspace_id, payload)


def verify_server_confirmation_proof(
    *,
    mission_id: str,
    workspace_id: str,
    target_capability: str,
    approved_by: str,
    signature: str,
) -> bool:
    if not mission_id or not workspace_id or not approved_by or not signature:
        return False
    payload = build_confirmation_proof_payload(
        mission_id=mission_id,
        workspace_id=workspace_id,
        target_capability=target_capability,
        approved_by=approved_by,
    )
    return EventSigner.verify_confirmation_plan(mission_id, workspace_id, payload, signature)


@dataclass(frozen=True)
class PendingConfirmationPlan:
    """Contrato inmutable de un plan congelado en espera de aprobación humana ADR-002."""

    mission_id: str
    workspace_id: str
    user_id: str
    channel_id: str
    message: str
    target_capability: str
    intent_type: str
    parameters_json: str
    metadata_json: str
    reason: str
    plan_signature: str
    status: str = "PENDING"
    decided_by: Optional[str] = None
    decided_reason: Optional[str] = None
    created_at: float = 0.0
    updated_at: float = 0.0

    def parameters_dict(self) -> Dict[str, Any]:
        parsed = json.loads(self.parameters_json or "{}")
        return parsed if isinstance(parsed, dict) else {}

    def metadata_dict(self) -> Dict[str, Any]:
        parsed = json.loads(self.metadata_json or "{}")
        return parsed if isinstance(parsed, dict) else {}

    def canonical_signed_body(self) -> Dict[str, Any]:
        return {
            "mission_id": self.mission_id,
            "workspace_id": self.workspace_id,
            "user_id": self.user_id,
            "channel_id": self.channel_id,
            "message": self.message,
            "target_capability": self.target_capability,
            "intent_type": self.intent_type,
            "parameters": self.parameters_dict(),
            "metadata": self.metadata_dict(),
        }


def _safe_json_dumps(data: Mapping[str, Any]) -> str:
    def _clean(val: Any) -> Any:
        if isinstance(val, Mapping):
            return {str(k): _clean(v) for k, v in val.items()}
        if isinstance(val, (list, tuple, set, frozenset)):
            return [_clean(i) for i in val]
        if isinstance(val, (str, int, float, bool)) or val is None:
            return val
        return str(val)

    return json.dumps(_clean(data), sort_keys=True, separators=(",", ":"))


class PendingConfirmationStore:
    """Almacén durable SQLite WAL (o en memoria para mock/test) de planes ADR-002 firmados."""

    def __init__(self, db_path: Optional[str] = None) -> None:
        self._db_path = db_path if (db_path and db_path != ":memory:") else None
        self._lock = threading.RLock()
        self._memory: Dict[str, PendingConfirmationPlan] = {}
        if self._db_path:
            self._ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        if not self._db_path:
            raise RuntimeError("PendingConfirmationStore configured without db_path")
        conn = sqlite3.connect(self._db_path, timeout=10.0)
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    def _ensure_schema(self) -> None:
        if not self._db_path:
            return
        parent = os.path.dirname(os.path.abspath(self._db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        conn = self._connect()
        try:
            with conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS pending_confirmations (
                        mission_id TEXT PRIMARY KEY,
                        workspace_id TEXT NOT NULL,
                        user_id TEXT NOT NULL,
                        channel_id TEXT NOT NULL,
                        message TEXT NOT NULL,
                        target_capability TEXT NOT NULL,
                        intent_type TEXT NOT NULL,
                        parameters_json TEXT NOT NULL,
                        metadata_json TEXT NOT NULL,
                        reason TEXT NOT NULL,
                        plan_signature TEXT NOT NULL,
                        status TEXT NOT NULL DEFAULT 'PENDING',
                        decided_by TEXT,
                        decided_reason TEXT,
                        created_at REAL NOT NULL,
                        updated_at REAL NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_pending_conf_ws_status
                    ON pending_confirmations(workspace_id, status)
                    """
                )
        finally:
            conn.close()

    def save_pending_plan(
        self,
        *,
        mission_id: str,
        workspace_id: str,
        user_id: str,
        channel_id: str,
        message: str,
        target_capability: str,
        intent_type: str,
        parameters: Mapping[str, Any],
        metadata: Mapping[str, Any],
        reason: str,
    ) -> PendingConfirmationPlan:
        now = time.time()
        clean_meta = strip_untrusted_confirmation_keys(metadata)
        clean_params = strip_untrusted_confirmation_keys(parameters)
        params_json = _safe_json_dumps(clean_params)
        meta_json = _safe_json_dumps(clean_meta)

        signed_body = {
            "mission_id": mission_id,
            "workspace_id": workspace_id,
            "user_id": user_id,
            "channel_id": channel_id,
            "message": message,
            "target_capability": target_capability,
            "intent_type": intent_type,
            "parameters": json.loads(params_json),
            "metadata": json.loads(meta_json),
        }
        signature = EventSigner.sign_confirmation_plan(mission_id, workspace_id, signed_body)
        record = PendingConfirmationPlan(
            mission_id=mission_id,
            workspace_id=workspace_id,
            user_id=user_id,
            channel_id=channel_id,
            message=message,
            target_capability=target_capability,
            intent_type=intent_type,
            parameters_json=params_json,
            metadata_json=meta_json,
            reason=reason,
            plan_signature=signature,
            status="PENDING",
            created_at=now,
            updated_at=now,
        )

        with self._lock:
            if not self._db_path:
                self._memory[mission_id] = record
                return record
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO pending_confirmations (
                            mission_id, workspace_id, user_id, channel_id, message,
                            target_capability, intent_type, parameters_json, metadata_json,
                            reason, plan_signature, status, decided_by, decided_reason,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', NULL, NULL, ?, ?)
                        """,
                        (
                            record.mission_id,
                            record.workspace_id,
                            record.user_id,
                            record.channel_id,
                            record.message,
                            record.target_capability,
                            record.intent_type,
                            record.parameters_json,
                            record.metadata_json,
                            record.reason,
                            record.plan_signature,
                            record.created_at,
                            record.updated_at,
                        ),
                    )
            finally:
                conn.close()
        return record

    def get_plan(self, mission_id: str) -> Optional[PendingConfirmationPlan]:
        with self._lock:
            if not self._db_path:
                return self._memory.get(mission_id)
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT mission_id, workspace_id, user_id, channel_id, message,
                           target_capability, intent_type, parameters_json, metadata_json,
                           reason, plan_signature, status, decided_by, decided_reason,
                           created_at, updated_at
                    FROM pending_confirmations
                    WHERE mission_id = ?
                    """,
                    (mission_id,),
                ).fetchone()
            finally:
                conn.close()
        if row is None:
            return None
        return PendingConfirmationPlan(
            mission_id=str(row[0]),
            workspace_id=str(row[1]),
            user_id=str(row[2]),
            channel_id=str(row[3]),
            message=str(row[4]),
            target_capability=str(row[5]),
            intent_type=str(row[6]),
            parameters_json=str(row[7]),
            metadata_json=str(row[8]),
            reason=str(row[9]),
            plan_signature=str(row[10]),
            status=str(row[11]),
            decided_by=str(row[12]) if row[12] is not None else None,
            decided_reason=str(row[13]) if row[13] is not None else None,
            created_at=float(row[14]),
            updated_at=float(row[15]),
        )

    def consume_and_verify(
        self,
        *,
        mission_id: str,
        workspace_id: str,
        approved: bool,
        decided_by: str,
        decided_reason: str,
    ) -> Optional[PendingConfirmationPlan]:
        """Verifica aislamiento, integridad HMAC-SHA256 y transiciona atómicamente PENDING -> APPROVED/REJECTED."""
        new_status = "APPROVED" if approved else "REJECTED"
        now = time.time()

        with self._lock:
            record = self.get_plan(mission_id)
            if record is None:
                return None

            if record.workspace_id != workspace_id:
                raise PermissionError(
                    f"Access denied to confirmation plan '{mission_id}' from workspace '{workspace_id}'."
                )

            if record.status != "PENDING":
                raise ValueError(f"Confirmation plan '{mission_id}' already terminated ({record.status}).")

            if not EventSigner.verify_confirmation_plan(
                record.mission_id,
                record.workspace_id,
                record.canonical_signed_body(),
                record.plan_signature,
            ):
                raise PermissionError(
                    f"Integrity violation: ADR-002 frozen plan signature invalid for mission '{mission_id}'."
                )

            updated = PendingConfirmationPlan(
                mission_id=record.mission_id,
                workspace_id=record.workspace_id,
                user_id=record.user_id,
                channel_id=record.channel_id,
                message=record.message,
                target_capability=record.target_capability,
                intent_type=record.intent_type,
                parameters_json=record.parameters_json,
                metadata_json=record.metadata_json,
                reason=record.reason,
                plan_signature=record.plan_signature,
                status=new_status,
                decided_by=decided_by,
                decided_reason=decided_reason,
                created_at=record.created_at,
                updated_at=now,
            )

            if not self._db_path:
                self._memory[mission_id] = updated
                return updated

            conn = self._connect()
            try:
                with conn:
                    cur = conn.execute(
                        """
                        UPDATE pending_confirmations
                        SET status = ?, decided_by = ?, decided_reason = ?, updated_at = ?
                        WHERE mission_id = ? AND workspace_id = ? AND status = 'PENDING'
                        """,
                        (new_status, decided_by, decided_reason, now, mission_id, workspace_id),
                    )
                    if cur.rowcount != 1:
                        raise ValueError(f"Confirmation plan '{mission_id}' already consumed concurrently.")
            finally:
                conn.close()
            return updated
