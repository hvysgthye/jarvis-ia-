"""
Transporte de Sincronización Delta E2EE para Memory Engine 2.0 (ADR-015, ADR-017, KEY-012).

Garantías:
- Exclusión estricta de recuerdos `PrivacyClassification.LOCAL_ONLY` antes de cifrar y al recibir.
- Tombstones propagados estrictamente sin contenido/PII (`tombstone_id`, `memory_id`, `workspace_id`, `deleted_at`, `epoch`).
- Cifrado con Batch DEK aleatoria + AES-256-GCM + AAD canónico (Batch DEK envuelta bajo WEK_epoch).
- Firma Ed25519 sobre `canonical_aad || nonce || ciphertext || gcm_tag`.
- Verificación anti-replay por secuencia monótona por par y validación de epoch + CRL firmada.
"""

import base64
from dataclasses import dataclass
import json
import os
import sqlite3
import threading
import time
from typing import Dict, Optional, Sequence, Tuple
import uuid

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .contracts import (
    MemoryType,
    PrivacyClassification,
    SyncEnvelopeBatch,
)
from .device_keys import DeviceIdentity, DeviceKeyManager, SignedCRL
from .governance import TombstoneRecord

_NONCE_SIZE = 12
_GCM_TAG_SIZE = 16
_ENVELOPE_VERSION = "v1"


class SyncSecurityError(RuntimeError):
    """Error lanzado ante tampering, replay, epoch obsoleto, dispositivo revocado o fuga LOCAL_ONLY."""


@dataclass(frozen=True)
class SyncDeltaRecord:
    memory_id: str
    workspace_id: str
    memory_type: MemoryType
    content: str
    tags: Tuple[str, ...] = ()
    timestamp: float = 0.0
    privacy_classification: PrivacyClassification = PrivacyClassification.PRIVATE


@dataclass(frozen=True)
class DecryptedSyncBatch:
    batch_id: str
    workspace_id: str
    sender_device_id: str
    epoch: int
    seq_start: int
    seq_end: int
    records: Tuple[SyncDeltaRecord, ...]
    tombstones: Tuple[TombstoneRecord, ...]
    timestamp_utc: float


def build_canonical_aad(
    *,
    workspace_id: str,
    sender_device_id: str,
    epoch: int,
    seq_start: int,
    seq_end: int,
    envelope_type: str,
    timestamp_utc: float,
) -> bytes:
    """Construye el AAD canónico determinista conforme a KEY-012."""
    return (
        f"{_ENVELOPE_VERSION}|{workspace_id}|{sender_device_id}|"
        f"{int(epoch)}|{int(seq_start)}|{int(seq_end)}|{envelope_type}|{round(float(timestamp_utc), 6)}"
    ).encode("utf-8")


class EncryptedSyncTransport:
    """Empaquetador y verificador de lotes delta E2EE (`SyncEnvelopeBatch`) con cursores SQLite WAL durables."""

    def __init__(
        self,
        key_manager: DeviceKeyManager,
        *,
        cursor_db_path: Optional[str] = None,
    ):
        self._keys = key_manager
        self._lock = threading.RLock()
        self._cursor_db_path: Optional[str] = (
            os.path.abspath(cursor_db_path)
            if (cursor_db_path and cursor_db_path != ":memory:" and not str(cursor_db_path).startswith("file:"))
            else None
        )
        self._outbound_seq: int = 0
        self._peer_cursors: Dict[str, Tuple[int, int]] = {}  # sender_device_id -> (last_epoch, last_seq)
        if self._cursor_db_path:
            self._init_cursor_store()
            self._load_cursors()

    def _connect_cursor_db(self, *, enable_wal: bool = False) -> sqlite3.Connection:
        assert self._cursor_db_path is not None
        from .sqlite_utils import open_sqlite

        return open_sqlite(
            self._cursor_db_path,
            timeout=15.0,
            enable_wal=enable_wal,
        )

    def _init_cursor_store(self) -> None:
        assert self._cursor_db_path is not None
        conn = self._connect_cursor_db(enable_wal=True)
        try:
            with conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS sync_transport_cursors (
                        workspace_id TEXT NOT NULL,
                        local_device_id TEXT NOT NULL,
                        cursor_kind TEXT NOT NULL,
                        peer_device_id TEXT NOT NULL,
                        last_epoch INTEGER NOT NULL DEFAULT 0,
                        last_seq INTEGER NOT NULL DEFAULT 0,
                        updated_at REAL NOT NULL,
                        PRIMARY KEY (workspace_id, local_device_id, cursor_kind, peer_device_id)
                    )
                    """
                )
        finally:
            conn.close()

    def _load_cursors(self) -> None:
        if not self._cursor_db_path:
            return
        ws = self._keys.workspace_id
        local_dev = self._keys.identity.device_id
        conn = self._connect_cursor_db()
        try:
            rows = conn.execute(
                """
                SELECT cursor_kind, peer_device_id, last_epoch, last_seq
                FROM sync_transport_cursors
                WHERE workspace_id = ? AND local_device_id = ?
                """,
                (ws, local_dev),
            ).fetchall()
        finally:
            conn.close()
        with self._lock:
            for kind, peer_id, ep, seq in rows:
                if kind == "outbound":
                    self._outbound_seq = max(self._outbound_seq, int(seq))
                elif kind == "peer" and peer_id:
                    self._peer_cursors[str(peer_id)] = (int(ep), int(seq))

    def _persist_cursor(self, cursor_kind: str, peer_device_id: str, epoch: int, seq: int) -> None:
        if not self._cursor_db_path:
            return
        conn = self._connect_cursor_db()
        try:
            with conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO sync_transport_cursors (
                        workspace_id, local_device_id, cursor_kind, peer_device_id,
                        last_epoch, last_seq, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        self._keys.workspace_id,
                        self._keys.identity.device_id,
                        cursor_kind,
                        peer_device_id,
                        int(epoch),
                        int(seq),
                        time.time(),
                    ),
                )
        finally:
            conn.close()

    @property
    def outbound_seq(self) -> int:
        with self._lock:
            return self._outbound_seq

    def get_peer_cursor(self, peer_device_id: str) -> Tuple[int, int]:
        with self._lock:
            return self._peer_cursors.get(peer_device_id, (0, 0))

    def pack_delta_batch(
        self,
        *,
        records: Sequence[SyncDeltaRecord] = (),
        tombstones: Sequence[TombstoneRecord] = (),
        envelope_type: str = "delta",
        timestamp_utc: Optional[float] = None,
    ) -> SyncEnvelopeBatch:
        """Filtra LOCAL_ONLY, cifra lote con Batch DEK (AES-256-GCM) + AAD canónico y firma con Ed25519."""
        ts = time.time() if timestamp_utc is None else float(timestamp_utc)
        ws_id = self._keys.workspace_id

        # Exclusión estricta de LOCAL_ONLY antes de serializar o cifrar
        eligible_records = [
            rec
            for rec in records
            if rec.privacy_classification != PrivacyClassification.LOCAL_ONLY
            and rec.workspace_id == ws_id
        ]
        eligible_tombstones = [t for t in tombstones if t.workspace_id == ws_id]
        item_count = max(1, len(eligible_records) + len(eligible_tombstones))

        with self._lock:
            epoch = self._keys.current_epoch
            wek = self._keys.get_wek(epoch)
            seq_start = self._outbound_seq + 1
            seq_end = self._outbound_seq + item_count

            batch_id = f"sync_{uuid.uuid4().hex[:12]}"
            canonical_aad = build_canonical_aad(
                workspace_id=ws_id,
                sender_device_id=self._keys.identity.device_id,
                epoch=epoch,
                seq_start=seq_start,
                seq_end=seq_end,
                envelope_type=envelope_type,
                timestamp_utc=ts,
            )

            # 1. Cifrar payload con Batch DEK aleatoria + AES-256-GCM + AAD canónico
            batch_dek = AESGCM.generate_key(bit_length=256)
            payload_nonce = os.urandom(_NONCE_SIZE)
            plaintext_doc = {
                "records": [
                    {
                        "memory_id": rec.memory_id,
                        "workspace_id": rec.workspace_id,
                        "memory_type": rec.memory_type.value,
                        "content": rec.content,
                        "tags": list(rec.tags),
                        "timestamp": rec.timestamp,
                        "privacy_classification": rec.privacy_classification.value,
                    }
                    for rec in eligible_records
                ],
                "tombstones": [
                    {
                        "tombstone_id": t.tombstone_id,
                        "memory_id": t.memory_id,
                        "workspace_id": t.workspace_id,
                        "deleted_at": t.deleted_at,
                        "epoch": t.epoch,
                    }
                    for t in eligible_tombstones
                ],
            }
            payload_plain = json.dumps(plaintext_doc, separators=(",", ":"), sort_keys=True).encode("utf-8")
            payload_ct_and_tag = AESGCM(batch_dek).encrypt(payload_nonce, payload_plain, canonical_aad)

            # 2. Envolver Batch DEK con WEK_epoch bajo el mismo AAD canónico
            wrap_nonce = os.urandom(_NONCE_SIZE)
            wrapped_dek = AESGCM(wek).encrypt(wrap_nonce, batch_dek, canonical_aad)

            # Empaquetado binario: [wrap_nonce (12) | len(wrapped_dek) (2) | wrapped_dek | payload_ct] + gcm_tag (16)
            payload_ct = payload_ct_and_tag[:-_GCM_TAG_SIZE]
            gcm_tag = payload_ct_and_tag[-_GCM_TAG_SIZE:]
            packed_ciphertext = (
                wrap_nonce + len(wrapped_dek).to_bytes(2, "big") + wrapped_dek + payload_ct
            )

            # 3. Firma Ed25519 del sobre completo antes de avanzar/persistir el cursor outbound
            signed_bytes = canonical_aad + payload_nonce + packed_ciphertext + gcm_tag
            signature = self._keys.identity.sign(signed_bytes)

            envelope = SyncEnvelopeBatch(
                batch_id=batch_id,
                workspace_id=ws_id,
                sender_device_id=self._keys.identity.device_id,
                epoch=epoch,
                seq_start=seq_start,
                seq_end=seq_end,
                canonical_aad=canonical_aad,
                nonce=payload_nonce,
                ciphertext=packed_ciphertext,
                gcm_tag=gcm_tag,
                ed25519_signature=signature,
                envelope_type=envelope_type,
                timestamp_utc=ts,
            )

            self._outbound_seq = seq_end
            self._persist_cursor("outbound", "", epoch, seq_end)
            return envelope

    def receive_delta_batch(
        self,
        envelope: SyncEnvelopeBatch,
        *,
        crl: Optional[SignedCRL] = None,
        crl_issuer_ed25519_public_key: Optional[bytes] = None,
    ) -> DecryptedSyncBatch:
        """Verifica CRL, epoch, secuencia anti-replay, AAD, firma Ed25519 y descifra AES-256-GCM."""
        if envelope.workspace_id != self._keys.workspace_id:
            raise SyncSecurityError("Workspace mismatch en SyncEnvelopeBatch.")

        # Aplicar CRL si fue provista
        if crl is not None:
            issuer_pub = crl_issuer_ed25519_public_key
            if issuer_pub is None:
                issuer_dev = self._keys.get_device(crl.issuer_device_id)
                if issuer_dev is None:
                    raise SyncSecurityError("Emisor de CRL desconocido.")
                issuer_pub = issuer_dev.ed25519_public_key
            self._keys.apply_crl(crl, issuer_pub)

        sender = self._keys.get_device(envelope.sender_device_id)
        if sender is None or not sender.sas_verified:
            raise SyncSecurityError(f"Dispositivo emisor no inscrito o sin SAS verificado: {envelope.sender_device_id}")
        if sender.revoked:
            raise SyncSecurityError(f"Dispositivo emisor revocado en CRL: {envelope.sender_device_id}")
        if self._keys.latest_crl is not None and envelope.sender_device_id in self._keys.latest_crl.revoked_device_ids:
            raise SyncSecurityError(f"Dispositivo emisor revocado en CRL vigente: {envelope.sender_device_id}")

        if envelope.epoch < self._keys.current_epoch:
            raise SyncSecurityError(
                f"Epoch obsoleto ({envelope.epoch} < {self._keys.current_epoch}); posible replay/downgrade."
            )

        if envelope.seq_start <= 0 or envelope.seq_end < envelope.seq_start:
            raise SyncSecurityError("Rango de secuencia inválido en SyncEnvelopeBatch.")

        with self._lock:
            last_epoch, last_seq = self._peer_cursors.get(envelope.sender_device_id, (0, 0))
            if envelope.epoch < last_epoch:
                raise SyncSecurityError("Retroceso de epoch detectado para el dispositivo par.")
            if envelope.epoch == last_epoch and envelope.seq_start <= last_seq:
                raise SyncSecurityError(
                    f"Replay detectado: seq_start={envelope.seq_start} <= last_seq={last_seq}."
                )

        # Verificar AAD canónico íntegro
        expected_aad = build_canonical_aad(
            workspace_id=envelope.workspace_id,
            sender_device_id=envelope.sender_device_id,
            epoch=envelope.epoch,
            seq_start=envelope.seq_start,
            seq_end=envelope.seq_end,
            envelope_type=envelope.envelope_type,
            timestamp_utc=envelope.timestamp_utc,
        )
        if envelope.canonical_aad != expected_aad:
            raise SyncSecurityError("AAD canónico alterado o inconsistente con cabeceras del sobre.")

        # Verificar firma Ed25519 antes de tocar criptografía simétrica
        signed_bytes = envelope.canonical_aad + envelope.nonce + envelope.ciphertext + envelope.gcm_tag
        if not DeviceIdentity.verify_signature(
            sender.ed25519_public_key, signed_bytes, envelope.ed25519_signature
        ):
            raise SyncSecurityError("Firma Ed25519 inválida en SyncEnvelopeBatch (posible tampering).")

        # Desempaquetar Batch DEK y descifrar payload
        if len(envelope.ciphertext) < _NONCE_SIZE + 2 or len(envelope.gcm_tag) != _GCM_TAG_SIZE:
            raise SyncSecurityError("Estructura binaria de ciphertext/tag truncada o inválida.")

        wrap_nonce = envelope.ciphertext[:_NONCE_SIZE]
        wrapped_len = int.from_bytes(envelope.ciphertext[_NONCE_SIZE : _NONCE_SIZE + 2], "big")
        offset = _NONCE_SIZE + 2
        if offset + wrapped_len > len(envelope.ciphertext):
            raise SyncSecurityError("Longitud de Batch DEK envuelta fuera de límites.")
        wrapped_dek = envelope.ciphertext[offset : offset + wrapped_len]
        payload_ct = envelope.ciphertext[offset + wrapped_len :]

        wek = self._keys.get_wek(envelope.epoch)
        try:
            batch_dek = AESGCM(wek).decrypt(wrap_nonce, wrapped_dek, envelope.canonical_aad)
            payload_plain = AESGCM(batch_dek).decrypt(
                envelope.nonce, payload_ct + envelope.gcm_tag, envelope.canonical_aad
            )
        except InvalidTag as exc:
            raise SyncSecurityError("Fallo de autenticación AES-256-GCM (ciphertext/AAD alterado).") from exc

        doc = json.loads(payload_plain.decode("utf-8"))
        parsed_records = []
        for item in doc.get("records", []):
            privacy = PrivacyClassification(item["privacy_classification"])
            if privacy == PrivacyClassification.LOCAL_ONLY:
                raise SyncSecurityError("Violación ADR-015: registro LOCAL_ONLY recibido en lote sync.")
            parsed_records.append(
                SyncDeltaRecord(
                    memory_id=str(item["memory_id"]),
                    workspace_id=str(item["workspace_id"]),
                    memory_type=MemoryType(item["memory_type"]),
                    content=str(item["content"]),
                    tags=tuple(str(t) for t in item.get("tags", ())),
                    timestamp=float(item.get("timestamp", 0.0)),
                    privacy_classification=privacy,
                )
            )

        parsed_tombstones = []
        for t in doc.get("tombstones", []):
            forbidden_keys = set(t.keys()) & {"content", "payload", "text", "embedding"}
            if forbidden_keys:
                raise SyncSecurityError("Violación ADR-016: tombstone recibido contiene contenido/PII.")
            parsed_tombstones.append(
                TombstoneRecord(
                    tombstone_id=str(t["tombstone_id"]),
                    memory_id=str(t["memory_id"]),
                    workspace_id=str(t["workspace_id"]),
                    deleted_at=float(t["deleted_at"]),
                    epoch=int(t["epoch"]),
                )
            )

        with self._lock:
            cur_epoch, cur_seq = self._peer_cursors.get(envelope.sender_device_id, (0, 0))
            if envelope.epoch < cur_epoch:
                raise SyncSecurityError(
                    "Retroceso de epoch concurrente detectado para el dispositivo par (TOCTOU bloqueado)."
                )
            if envelope.epoch == cur_epoch and envelope.seq_start <= cur_seq:
                raise SyncSecurityError(
                    f"Replay concurrente detectado (TOCTOU bloqueado): "
                    f"seq_start={envelope.seq_start} <= last_seq={cur_seq}."
                )
            self._peer_cursors[envelope.sender_device_id] = (envelope.epoch, envelope.seq_end)
            self._persist_cursor("peer", envelope.sender_device_id, envelope.epoch, envelope.seq_end)

        return DecryptedSyncBatch(
            batch_id=envelope.batch_id,
            workspace_id=envelope.workspace_id,
            sender_device_id=envelope.sender_device_id,
            epoch=envelope.epoch,
            seq_start=envelope.seq_start,
            seq_end=envelope.seq_end,
            records=tuple(parsed_records),
            tombstones=tuple(parsed_tombstones),
            timestamp_utc=envelope.timestamp_utc,
        )


def envelope_contains_plaintext(envelope: SyncEnvelopeBatch, witness: str) -> bool:
    """Auxiliar de auditoría: verifica si una cadena testigo aparece en claro dentro del sobre."""
    needle = witness.encode("utf-8")
    b64_needle = base64.b64encode(needle)
    blob = envelope.canonical_aad + envelope.nonce + envelope.ciphertext + envelope.gcm_tag + envelope.ed25519_signature
    return needle in blob or b64_needle in blob
