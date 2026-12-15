"""
Capa de Transporte de Red E2EE Multi-Dispositivo, Outbox SQLite y Emparejamiento SAS (ADR-025 / G13).

Acopla sin duplicar criptografía:
- `DeviceKeyManager` (`device_keys.py`): Ed25519, X25519, HKDF-SHA256, SAS, SignedCRL, OfflineRecoveryKit.
- `EncryptedSyncTransport` (`encrypted_sync.py`): Batch DEK + AES-256-GCM + AAD canónico + anti-replay.
- `DeterministicConflictResolver` & `HLCClockManager` (`hlc.py`): convergencia causal + prioridad de tombstones.
- `sync_outbox_queue` (`migrations.py` v3): cola durable SQLite WAL para nodos offline.

Regla criptográfica (ADR-025 §2):
SAS verifica identidad humana contra MitM únicamente en el emparejamiento; nunca sustituye
el protocolo criptográfico completo (`Ed25519` + `X25519` + `HKDF-SHA256` + `AES-256-GCM` + `SignedCRL`).
"""

from abc import ABC, abstractmethod
import base64
from dataclasses import dataclass
from enum import Enum
import ipaddress
import json
import os
import sqlite3
import threading
import time
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import urlparse
import uuid

import httpx

from .contracts import (
    DeviceCertificateRegistration,
    PrivacyClassification,
    SyncEnvelopeBatch,
)
from .device_keys import (
    ENROLLMENT_DEFAULT_TTL_SECONDS,
    DeviceKeyManager,
    DeviceKeySecurityError,
    EnrollmentToken,
    SignedCRL,
    WrappedEpochKey,
)
from .encrypted_sync import (
    DecryptedSyncBatch,
    EncryptedSyncTransport,
    SyncDeltaRecord,
    SyncSecurityError,
)
from .hlc import (
    DeterministicConflictResolver,
    HLCClockManager,
    HybridLogicalClock,
)
from .migrations import MemorySchemaMigrator


class SyncChannelKind(str, Enum):
    """Canales de transporte enchufables soportados por `SyncNetworkChannel` (ADR-025 §1)."""

    LAN_DIRECT = "LAN_DIRECT"
    PRIVATE_WEBSOCKET = "PRIVATE_WEBSOCKET"
    PRIVATE_HTTP = "PRIVATE_HTTP"


@dataclass(frozen=True)
class PairingChallenge:
    """Desafío de vinculación efímero (`TTL = 300s`, single-use) emitido por el nodo coordinador."""

    token: EnrollmentToken
    workspace_id: str
    coordinator_device_id: str
    created_at_utc: float


@dataclass(frozen=True)
class PairingReceipt:
    """Recibo inmutable emitido tras confirmación humana del código SAS y envoltura de `WEK_epoch`."""

    registration: DeviceCertificateRegistration
    wrapped_epoch_key: WrappedEpochKey
    sas_code: str
    sas_verified: bool
    epoch: int


@dataclass(frozen=True)
class SyncPushResult:
    """Resultado inmutable de envío/recepción de un `SyncEnvelopeBatch` por canal."""

    accepted: bool
    batch_id: str
    workspace_id: str
    sender_device_id: str
    epoch: int
    seq_end: int
    records_applied: int
    tombstones_applied: int
    channel: SyncChannelKind
    detail: str = ""


@dataclass(frozen=True)
class SyncPullPage:
    """Página inmutable de sobres cifrados recuperados por cursor `(peer_device_id, after_seq)`."""

    workspace_id: str
    peer_device_id: str
    after_seq: int
    next_seq: int
    envelopes: Tuple[SyncEnvelopeBatch, ...]
    latest_crl: Optional[SignedCRL] = None
    has_more: bool = False


@dataclass(frozen=True)
class SyncBenchmarkStats:
    """Métricas cuantitativas inmutables de `bench_e2ee_sync_v1` (GATE-013 / G13)."""

    channel: SyncChannelKind
    batch_size: int
    pack_latency_ms: float
    transfer_and_verify_ms: float
    total_e2e_ms: float
    deltas_per_sec: float
    envelope_bytes: int
    plaintext_leaks: int
    local_only_leaks: int


def _b64e(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _b64d(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"))


def is_private_network_host(host: str) -> bool:
    """Valida que un host sea loopback o dirección de red privada RFC1918/ULA (bloquea internet público)."""
    cleaned = (host or "").strip().lower().strip("[]")
    if not cleaned:
        return False
    if cleaned in ("localhost", "127.0.0.1", "::1") or cleaned.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(cleaned)
        return bool(ip.is_private or ip.is_loopback or ip.is_link_local)
    except ValueError:
        return False


def serialize_envelope(envelope: SyncEnvelopeBatch) -> Dict[str, Any]:
    """Serializa un `SyncEnvelopeBatch` cifrado para transporte en red (0 contenido en claro)."""
    return {
        "batch_id": envelope.batch_id,
        "workspace_id": envelope.workspace_id,
        "sender_device_id": envelope.sender_device_id,
        "epoch": int(envelope.epoch),
        "seq_start": int(envelope.seq_start),
        "seq_end": int(envelope.seq_end),
        "canonical_aad_b64": _b64e(envelope.canonical_aad),
        "nonce_b64": _b64e(envelope.nonce),
        "ciphertext_b64": _b64e(envelope.ciphertext),
        "gcm_tag_b64": _b64e(envelope.gcm_tag),
        "ed25519_signature_b64": _b64e(envelope.ed25519_signature),
        "envelope_type": envelope.envelope_type,
        "timestamp_utc": float(envelope.timestamp_utc),
    }


def deserialize_envelope(data: Mapping[str, Any]) -> SyncEnvelopeBatch:
    """Reconstruye un `SyncEnvelopeBatch` desde JSON recibido por red."""
    try:
        return SyncEnvelopeBatch(
            batch_id=str(data["batch_id"]),
            workspace_id=str(data["workspace_id"]),
            sender_device_id=str(data["sender_device_id"]),
            epoch=int(data["epoch"]),
            seq_start=int(data["seq_start"]),
            seq_end=int(data["seq_end"]),
            canonical_aad=_b64d(str(data["canonical_aad_b64"])),
            nonce=_b64d(str(data["nonce_b64"])),
            ciphertext=_b64d(str(data["ciphertext_b64"])),
            gcm_tag=_b64d(str(data["gcm_tag_b64"])),
            ed25519_signature=_b64d(str(data["ed25519_signature_b64"])),
            envelope_type=str(data.get("envelope_type", "delta")),
            timestamp_utc=float(data.get("timestamp_utc", 0.0)),
        )
    except (KeyError, ValueError, TypeError) as exc:
        raise SyncSecurityError(f"SyncEnvelopeBatch malformado en red: {exc}") from exc


def serialize_crl(crl: SignedCRL) -> Dict[str, Any]:
    return {
        "workspace_id": crl.workspace_id,
        "epoch": int(crl.epoch),
        "revoked_device_ids": list(crl.revoked_device_ids),
        "issued_at": float(crl.issued_at),
        "issuer_device_id": crl.issuer_device_id,
        "ed25519_signature_b64": _b64e(crl.ed25519_signature),
    }


def deserialize_crl(data: Mapping[str, Any]) -> SignedCRL:
    try:
        return SignedCRL(
            workspace_id=str(data["workspace_id"]),
            epoch=int(data["epoch"]),
            revoked_device_ids=tuple(str(d) for d in data.get("revoked_device_ids", ())),
            issued_at=float(data["issued_at"]),
            issuer_device_id=str(data["issuer_device_id"]),
            ed25519_signature=_b64d(str(data["ed25519_signature_b64"])),
        )
    except (KeyError, ValueError, TypeError) as exc:
        raise DeviceKeySecurityError(f"SignedCRL malformada en red: {exc}") from exc


def serialize_enrollment_token(token: EnrollmentToken) -> Dict[str, Any]:
    return {
        "token_id": token.token_id,
        "workspace_id": token.workspace_id,
        "issuer_device_id": token.issuer_device_id,
        "issuer_ed25519_public_key_b64": _b64e(token.issuer_ed25519_public_key),
        "issuer_x25519_public_key_b64": _b64e(token.issuer_x25519_public_key),
        "issued_at": float(token.issued_at),
        "expires_at": float(token.expires_at),
        "ed25519_signature_b64": _b64e(token.ed25519_signature),
    }


def serialize_wrapped_epoch_key(wrapped: WrappedEpochKey) -> Dict[str, Any]:
    return {
        "workspace_id": wrapped.workspace_id,
        "device_id": wrapped.device_id,
        "epoch": int(wrapped.epoch),
        "sender_device_id": wrapped.sender_device_id,
        "sender_x25519_public_key_b64": _b64e(wrapped.sender_x25519_public_key),
        "nonce_b64": _b64e(wrapped.nonce),
        "ciphertext_b64": _b64e(wrapped.ciphertext),
    }


def deserialize_wrapped_epoch_key(data: Mapping[str, Any]) -> WrappedEpochKey:
    try:
        return WrappedEpochKey(
            workspace_id=str(data["workspace_id"]),
            device_id=str(data["device_id"]),
            epoch=int(data["epoch"]),
            sender_device_id=str(data["sender_device_id"]),
            sender_x25519_public_key=_b64d(str(data["sender_x25519_public_key_b64"])),
            nonce=_b64d(str(data["nonce_b64"])),
            ciphertext=_b64d(str(data["ciphertext_b64"])),
        )
    except (KeyError, ValueError, TypeError) as exc:
        raise DeviceKeySecurityError(f"WrappedEpochKey malformado en red: {exc}") from exc


def wire_frame_contains_plaintext(frame: bytes, witness: str) -> bool:
    """Audita si una trama de red capturada contiene una cadena testigo en claro o base64."""
    needle = witness.encode("utf-8")
    b64_needle = base64.b64encode(needle)
    return needle in frame or b64_needle in frame


class SQLiteSyncOutbox:
    """Cola durable SQLite WAL sobre `sync_outbox_queue` (esquema v3) para nodos desconectados."""

    def __init__(self, db_path: str) -> None:
        if not db_path or db_path == ":memory:":
            raise ValueError("SQLiteSyncOutbox requiere una ruta de archivo SQLite persistente.")
        self.db_path = os.path.abspath(db_path)
        self._lock = threading.RLock()
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        os.makedirs(os.path.dirname(self.db_path) or ".", exist_ok=True)
        if os.path.exists(self.db_path) and os.path.getsize(self.db_path) > 0:
            migrator = MemorySchemaMigrator(self.db_path)
            if migrator.get_current_version() < MemorySchemaMigrator.V3_VERSION:
                migrator.migrate_v2_to_v3()
        from .sqlite_utils import open_sqlite

        conn = open_sqlite(self.db_path, timeout=15.0, enable_wal=True, secure_delete=True)
        try:
            with conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS sync_outbox_queue (
                        outbox_id TEXT PRIMARY KEY,
                        workspace_id TEXT NOT NULL,
                        target_peer_id TEXT NOT NULL DEFAULT '*',
                        envelope_type TEXT NOT NULL DEFAULT 'delta',
                        envelope_json TEXT NOT NULL,
                        hlc_physical_ms INTEGER NOT NULL DEFAULT 0,
                        hlc_logical INTEGER NOT NULL DEFAULT 0,
                        hlc_device_id TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'PENDING',
                        attempts INTEGER NOT NULL DEFAULT 0,
                        created_at REAL NOT NULL,
                        updated_at REAL NOT NULL
                    )
                    """
                )
        finally:
            conn.close()

    def enqueue_envelope(
        self,
        envelope: SyncEnvelopeBatch,
        *,
        target_peer_id: str = "*",
        hlc: Optional[HybridLogicalClock] = None,
        source_records: Sequence[SyncDeltaRecord] = (),
    ) -> str:
        """Encola un sobre cifrado offline; rechaza fail-closed cualquier registro `LOCAL_ONLY`."""
        for rec in source_records:
            if rec.privacy_classification == PrivacyClassification.LOCAL_ONLY:
                raise SyncSecurityError(
                    f"Violación ADR-015: prohibido encolar registro LOCAL_ONLY (memory_id={rec.memory_id}) en outbox."
                )

        outbox_id = f"out_{uuid.uuid4().hex[:12]}"
        payload_json = json.dumps(serialize_envelope(envelope), separators=(",", ":"), sort_keys=True)
        now = time.time()
        hlc_phys = int(hlc.physical_ms) if hlc is not None else int(envelope.timestamp_utc * 1000)
        hlc_log = int(hlc.logical_counter) if hlc is not None else int(envelope.seq_end)
        hlc_dev = hlc.device_id if hlc is not None else envelope.sender_device_id

        with self._lock:
            from .sqlite_utils import open_sqlite

            conn = open_sqlite(self.db_path, timeout=15.0)
            try:
                with conn:
                    conn.execute(
                        """
                        INSERT INTO sync_outbox_queue (
                            outbox_id, workspace_id, target_peer_id, envelope_type,
                            envelope_json, hlc_physical_ms, hlc_logical, hlc_device_id,
                            status, attempts, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', 0, ?, ?)
                        """,
                        (
                            outbox_id,
                            envelope.workspace_id,
                            target_peer_id,
                            envelope.envelope_type,
                            payload_json,
                            hlc_phys,
                            hlc_log,
                            hlc_dev,
                            now,
                            now,
                        ),
                    )
            finally:
                conn.close()
        return outbox_id

    def pending_envelopes(
        self,
        workspace_id: str,
        *,
        target_peer_id: Optional[str] = None,
        limit: int = 100,
    ) -> Tuple[Tuple[str, SyncEnvelopeBatch], ...]:
        with self._lock:
            from .sqlite_utils import open_sqlite

            conn = open_sqlite(self.db_path, timeout=15.0)
            try:
                if target_peer_id is not None:
                    rows = conn.execute(
                        """
                        SELECT outbox_id, envelope_json
                        FROM sync_outbox_queue
                        WHERE workspace_id = ? AND status = 'PENDING'
                          AND (target_peer_id = ? OR target_peer_id = '*')
                        ORDER BY hlc_physical_ms ASC, hlc_logical ASC, created_at ASC, rowid ASC
                        LIMIT ?
                        """,
                        (workspace_id, target_peer_id, int(limit)),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT outbox_id, envelope_json
                        FROM sync_outbox_queue
                        WHERE workspace_id = ? AND status = 'PENDING'
                        ORDER BY hlc_physical_ms ASC, hlc_logical ASC, created_at ASC, rowid ASC
                        LIMIT ?
                        """,
                        (workspace_id, int(limit)),
                    ).fetchall()
            finally:
                conn.close()

        items: List[Tuple[str, SyncEnvelopeBatch]] = []
        for outbox_id, env_json in rows:
            items.append((str(outbox_id), deserialize_envelope(json.loads(env_json))))
        return tuple(items)

    def mark_delivered(self, outbox_id: str) -> None:
        with self._lock:
            from .sqlite_utils import open_sqlite

            conn = open_sqlite(self.db_path, timeout=15.0)
            try:
                with conn:
                    conn.execute(
                        "UPDATE sync_outbox_queue SET status = 'DELIVERED', updated_at = ? WHERE outbox_id = ?",
                        (time.time(), outbox_id),
                    )
            finally:
                conn.close()

    def mark_attempt_failed(self, outbox_id: str) -> None:
        with self._lock:
            from .sqlite_utils import open_sqlite

            conn = open_sqlite(self.db_path, timeout=15.0)
            try:
                with conn:
                    conn.execute(
                        "UPDATE sync_outbox_queue SET attempts = attempts + 1, updated_at = ? WHERE outbox_id = ?",
                        (time.time(), outbox_id),
                    )
            finally:
                conn.close()

    def pending_count(self, workspace_id: str) -> int:
        with self._lock:
            from .sqlite_utils import open_sqlite

            conn = open_sqlite(self.db_path, timeout=15.0)
            try:
                row = conn.execute(
                    "SELECT COUNT(*) FROM sync_outbox_queue WHERE workspace_id = ? AND status = 'PENDING'",
                    (workspace_id,),
                ).fetchone()
                return int(row[0]) if row else 0
            finally:
                conn.close()

    def drain_to_channel(
        self,
        workspace_id: str,
        channel: "SyncNetworkChannel",
        *,
        target_peer_id: Optional[str] = None,
        crl: Optional[SignedCRL] = None,
        limit: int = 100,
    ) -> Tuple[SyncPushResult, ...]:
        """Drena sobres cifrados en orden monótono al reconectar un nodo offline."""
        results: List[SyncPushResult] = []
        pending = self.pending_envelopes(workspace_id, target_peer_id=target_peer_id, limit=limit)
        for outbox_id, envelope in pending:
            try:
                res = channel.push_envelope(envelope, crl=crl)
            except Exception:
                self.mark_attempt_failed(outbox_id)
                raise
            if res.accepted:
                self.mark_delivered(outbox_id)
                results.append(res)
            else:
                self.mark_attempt_failed(outbox_id)
                break
        return tuple(results)


class InteractiveSASPairingCoordinator:
    """Coordina vinculación interactiva `EnrollmentToken (TTL 300s) -> SAS -> WrappedEpochKey`."""

    def __init__(self, key_manager: DeviceKeyManager) -> None:
        self._keys = key_manager
        self._lock = threading.RLock()
        self._active_challenges: Dict[str, PairingChallenge] = {}

    def create_challenge(
        self,
        *,
        ttl_seconds: float = ENROLLMENT_DEFAULT_TTL_SECONDS,
        now: Optional[float] = None,
    ) -> PairingChallenge:
        now_ts = time.time() if now is None else float(now)
        token = self._keys.issue_enrollment_token(ttl_seconds=ttl_seconds, now=now_ts)
        challenge = PairingChallenge(
            token=token,
            workspace_id=self._keys.workspace_id,
            coordinator_device_id=self._keys.identity.device_id,
            created_at_utc=now_ts,
        )
        with self._lock:
            self._active_challenges[token.token_id] = challenge
        return challenge

    def confirm_pairing(
        self,
        *,
        token_id: str,
        peer_device_id: str,
        peer_user_id: str,
        peer_ed25519_public_key: bytes,
        peer_x25519_public_key: bytes,
        human_confirmed_sas: str,
        now: Optional[float] = None,
    ) -> PairingReceipt:
        with self._lock:
            challenge = self._active_challenges.get(token_id)
            if challenge is None:
                raise DeviceKeySecurityError(
                    f"EnrollmentToken desconocido o ya consumido (single-use): {token_id}"
                )

        reg, wrapped = self._keys.enroll_device(
            token=challenge.token,
            peer_device_id=peer_device_id,
            peer_user_id=peer_user_id,
            peer_ed25519_public_key=peer_ed25519_public_key,
            peer_x25519_public_key=peer_x25519_public_key,
            expected_sas=human_confirmed_sas,
            now=now,
        )
        with self._lock:
            self._active_challenges.pop(token_id, None)

        return PairingReceipt(
            registration=reg,
            wrapped_epoch_key=wrapped,
            sas_code=reg.sas_code,
            sas_verified=reg.sas_verified,
            epoch=wrapped.epoch,
        )


class SyncNodeEndpoint:
    """Nodo receptor/servidor E2EE que acopla claves, transporte cifrado, HLC y almacenamiento por cursor."""

    def __init__(
        self,
        *,
        key_manager: DeviceKeyManager,
        transport: Optional[EncryptedSyncTransport] = None,
        conflict_resolver: Optional[DeterministicConflictResolver] = None,
        hlc_manager: Optional[HLCClockManager] = None,
        outbox: Optional[SQLiteSyncOutbox] = None,
    ) -> None:
        self.key_manager = key_manager
        cursor_db = getattr(outbox, "db_path", None) if outbox is not None else None
        self.transport = transport or EncryptedSyncTransport(key_manager, cursor_db_path=cursor_db)
        self.conflict_resolver = conflict_resolver
        self.hlc_manager = hlc_manager or HLCClockManager(key_manager.identity.device_id)
        self.outbox = outbox
        self.pairing = InteractiveSASPairingCoordinator(key_manager)
        self._lock = threading.RLock()
        self._archive: List[Tuple[int, SyncEnvelopeBatch]] = []
        self._archive_seq: int = 0
        self._decrypted_history: List[DecryptedSyncBatch] = []

    @property
    def workspace_id(self) -> str:
        return self.key_manager.workspace_id

    @property
    def device_id(self) -> str:
        return self.key_manager.identity.device_id

    def accept_envelope(
        self,
        envelope: SyncEnvelopeBatch,
        *,
        channel: SyncChannelKind,
        crl: Optional[SignedCRL] = None,
        crl_issuer_ed25519_public_key: Optional[bytes] = None,
    ) -> Tuple[SyncPushResult, DecryptedSyncBatch]:
        decrypted = self.transport.receive_delta_batch(
            envelope,
            crl=crl,
            crl_issuer_ed25519_public_key=crl_issuer_ed25519_public_key,
        )

        # Prioridad absoluta de tombstones (ADR-016 / ADR-025 §4)
        if self.conflict_resolver is not None:
            for tomb in decrypted.tombstones:
                self.conflict_resolver.apply_tombstone(tomb)

        with self._lock:
            self._archive_seq += 1
            self._archive.append((self._archive_seq, envelope))
            self._decrypted_history.append(decrypted)

        res = SyncPushResult(
            accepted=True,
            batch_id=decrypted.batch_id,
            workspace_id=decrypted.workspace_id,
            sender_device_id=decrypted.sender_device_id,
            epoch=decrypted.epoch,
            seq_end=decrypted.seq_end,
            records_applied=len(decrypted.records),
            tombstones_applied=len(decrypted.tombstones),
            channel=channel,
            detail="Lote E2EE verificado, descifrado y aplicado.",
        )
        return res, decrypted

    def accept_crl(
        self,
        crl: SignedCRL,
        *,
        issuer_ed25519_public_key: Optional[bytes] = None,
    ) -> None:
        issuer_pub = issuer_ed25519_public_key
        if issuer_pub is None:
            issuer_dev = self.key_manager.get_device(crl.issuer_device_id)
            if issuer_dev is None:
                raise DeviceKeySecurityError(f"Emisor de CRL desconocido: {crl.issuer_device_id}")
            issuer_pub = issuer_dev.ed25519_public_key
        self.key_manager.apply_crl(crl, issuer_pub)

    def get_pull_page(
        self,
        *,
        peer_device_id: str,
        after_seq: int = 0,
        limit: int = 50,
        requester_user_id: Optional[str] = None,
    ) -> SyncPullPage:
        peer = self.key_manager.get_device(peer_device_id)
        if peer is None or not peer.sas_verified or peer.revoked:
            raise SyncSecurityError(
                f"Pull denegado: dispositivo '{peer_device_id}' no inscrito, sin SAS o revocado."
            )
        if requester_user_id is not None and peer.user_id != requester_user_id.strip():
            raise SyncSecurityError(
                f"Pull denegado: el dispositivo '{peer_device_id}' no pertenece al usuario autenticado."
            )
        if (
            self.key_manager.latest_crl is not None
            and peer_device_id in self.key_manager.latest_crl.revoked_device_ids
        ):
            raise SyncSecurityError(f"Pull denegado: dispositivo '{peer_device_id}' revocado en CRL.")

        with self._lock:
            eligible = [
                (seq, env)
                for seq, env in self._archive
                if seq > int(after_seq) and env.sender_device_id != peer_device_id
            ]
            page_slice = eligible[: max(1, int(limit))]
            has_more = len(eligible) > len(page_slice)
            next_seq = page_slice[-1][0] if page_slice else int(after_seq)
            envelopes = tuple(env for _, env in page_slice)

        return SyncPullPage(
            workspace_id=self.workspace_id,
            peer_device_id=peer_device_id,
            after_seq=int(after_seq),
            next_seq=next_seq,
            envelopes=envelopes,
            latest_crl=self.key_manager.latest_crl,
            has_more=has_more,
        )

    def decrypted_batches(self) -> Tuple[DecryptedSyncBatch, ...]:
        with self._lock:
            return tuple(self._decrypted_history)


class SyncNetworkChannel(ABC):
    """Interfaz común para canales de transporte E2EE no confiables (LAN, WebSocket, HTTP privado)."""

    channel_kind: SyncChannelKind

    def __init__(self) -> None:
        self._wire_lock = threading.RLock()
        self._wire_frames: List[bytes] = []

    def _record_wire_frame(self, frame: bytes) -> None:
        with self._wire_lock:
            self._wire_frames.append(frame)

    def captured_wire_frames(self) -> Tuple[bytes, ...]:
        with self._wire_lock:
            return tuple(self._wire_frames)

    @abstractmethod
    def push_envelope(
        self,
        envelope: SyncEnvelopeBatch,
        *,
        crl: Optional[SignedCRL] = None,
    ) -> SyncPushResult:
        raise NotImplementedError

    @abstractmethod
    def pull_envelopes(
        self,
        peer_device_id: str,
        *,
        after_seq: int = 0,
        limit: int = 50,
    ) -> SyncPullPage:
        raise NotImplementedError

    @abstractmethod
    def broadcast_crl(self, crl: SignedCRL) -> int:
        raise NotImplementedError


class PrivateHTTPSyncChannel(SyncNetworkChannel):
    """Transporte HTTP privado (push/pull paginado por cursor) sobre `httpx`."""

    channel_kind = SyncChannelKind.PRIVATE_HTTP

    def __init__(
        self,
        *,
        base_url: str,
        workspace_id: str,
        user_id: str,
        auth_token: Optional[str] = None,
        timeout_s: float = 10.0,
        transport: Optional[httpx.BaseTransport] = None,
    ) -> None:
        super().__init__()
        parsed = urlparse((base_url or "").strip())
        if parsed.scheme.lower() not in ("http", "https") or not is_private_network_host(parsed.hostname or ""):
            raise SyncSecurityError(
                f"PrivateHTTPSyncChannel exige host privado/loopback; rechazado: '{base_url}'."
            )
        self.base_url = base_url.strip().rstrip("/")
        self.workspace_id = workspace_id
        self.user_id = user_id
        self._auth_token = auth_token
        self._timeout_s = float(timeout_s)
        self._transport = transport

    def _headers(self) -> Dict[str, str]:
        hdrs = {
            "Content-Type": "application/json",
            "X-Workspace-ID": self.workspace_id,
            "X-User-ID": self.user_id,
        }
        if self._auth_token:
            hdrs["Authorization"] = f"Bearer {self._auth_token}"
        return hdrs

    def _make_client(self) -> httpx.Client:
        kwargs: Dict[str, Any] = {"timeout": self._timeout_s}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.Client(**kwargs)

    def push_envelope(
        self,
        envelope: SyncEnvelopeBatch,
        *,
        crl: Optional[SignedCRL] = None,
    ) -> SyncPushResult:
        body: Dict[str, Any] = {"envelope": serialize_envelope(envelope)}
        if crl is not None:
            body["crl"] = serialize_crl(crl)
        raw_frame = json.dumps(body, separators=(",", ":"), sort_keys=True).encode("utf-8")
        self._record_wire_frame(raw_frame)

        with self._make_client() as client:
            resp = client.post(
                f"{self.base_url}/v1/sync/push",
                headers=self._headers(),
                content=raw_frame,
            )
        if resp.status_code == 403:
            raise SyncSecurityError(f"Push E2EE rechazado (403): {resp.text}")
        if resp.status_code != 200:
            raise RuntimeError(f"Error HTTP {resp.status_code} en /v1/sync/push: {resp.text}")

        data = resp.json()
        return SyncPushResult(
            accepted=bool(data["accepted"]),
            batch_id=str(data["batch_id"]),
            workspace_id=str(data["workspace_id"]),
            sender_device_id=str(data["sender_device_id"]),
            epoch=int(data["epoch"]),
            seq_end=int(data["seq_end"]),
            records_applied=int(data["records_applied"]),
            tombstones_applied=int(data["tombstones_applied"]),
            channel=SyncChannelKind.PRIVATE_HTTP,
            detail=str(data.get("detail", "")),
        )

    def pull_envelopes(
        self,
        peer_device_id: str,
        *,
        after_seq: int = 0,
        limit: int = 50,
    ) -> SyncPullPage:
        with self._make_client() as client:
            resp = client.get(
                f"{self.base_url}/v1/sync/pull",
                headers=self._headers(),
                params={
                    "peer_device_id": peer_device_id,
                    "after_seq": int(after_seq),
                    "limit": int(limit),
                },
            )
        if resp.status_code == 403:
            raise SyncSecurityError(f"Pull E2EE rechazado (403): {resp.text}")
        if resp.status_code != 200:
            raise RuntimeError(f"Error HTTP {resp.status_code} en /v1/sync/pull: {resp.text}")

        self._record_wire_frame(resp.content)
        data = resp.json()
        envelopes = tuple(deserialize_envelope(item) for item in data.get("envelopes", ()))
        latest_crl = deserialize_crl(data["latest_crl"]) if data.get("latest_crl") else None
        return SyncPullPage(
            workspace_id=str(data["workspace_id"]),
            peer_device_id=str(data["peer_device_id"]),
            after_seq=int(data["after_seq"]),
            next_seq=int(data["next_seq"]),
            envelopes=envelopes,
            latest_crl=latest_crl,
            has_more=bool(data.get("has_more", False)),
        )

    def broadcast_crl(self, crl: SignedCRL) -> int:
        raw_frame = json.dumps({"crl": serialize_crl(crl)}, separators=(",", ":"), sort_keys=True).encode("utf-8")
        self._record_wire_frame(raw_frame)
        with self._make_client() as client:
            resp = client.post(
                f"{self.base_url}/v1/sync/crl",
                headers=self._headers(),
                content=raw_frame,
            )
        if resp.status_code == 403:
            raise DeviceKeySecurityError(f"CRL rechazada (403): {resp.text}")
        if resp.status_code != 200:
            raise RuntimeError(f"Error HTTP {resp.status_code} en /v1/sync/crl: {resp.text}")
        return 1


class PrivateWebSocketSyncChannel(SyncNetworkChannel):
    """Transporte WebSocket privado para push de sobres cifrados y broadcast inmediato de `SignedCRL`."""

    channel_kind = SyncChannelKind.PRIVATE_WEBSOCKET

    def __init__(self, *, ws_url: str, primary_endpoint: SyncNodeEndpoint) -> None:
        super().__init__()
        parsed = urlparse((ws_url or "").strip())
        if parsed.scheme.lower() not in ("ws", "wss") or not is_private_network_host(parsed.hostname or ""):
            raise SyncSecurityError(
                f"PrivateWebSocketSyncChannel exige URL ws/wss en red privada; rechazado: '{ws_url}'."
            )
        self.ws_url = ws_url.strip()
        self._primary = primary_endpoint
        self._lock = threading.RLock()
        self._subscribers: Dict[str, SyncNodeEndpoint] = {primary_endpoint.device_id: primary_endpoint}

    def subscribe_peer(self, endpoint: SyncNodeEndpoint) -> None:
        with self._lock:
            self._subscribers[endpoint.device_id] = endpoint

    def unsubscribe_peer(self, device_id: str) -> None:
        with self._lock:
            self._subscribers.pop(device_id, None)

    def push_envelope(
        self,
        envelope: SyncEnvelopeBatch,
        *,
        crl: Optional[SignedCRL] = None,
    ) -> SyncPushResult:
        frame_obj: Dict[str, Any] = {
            "frame_type": "sync_envelope",
            "envelope": serialize_envelope(envelope),
        }
        if crl is not None:
            frame_obj["crl"] = serialize_crl(crl)
        wire_bytes = json.dumps(frame_obj, separators=(",", ":"), sort_keys=True).encode("utf-8")
        self._record_wire_frame(wire_bytes)

        parsed = json.loads(wire_bytes.decode("utf-8"))
        decoded_env = deserialize_envelope(parsed["envelope"])
        decoded_crl = deserialize_crl(parsed["crl"]) if parsed.get("crl") else None

        res, _ = self._primary.accept_envelope(
            decoded_env,
            channel=SyncChannelKind.PRIVATE_WEBSOCKET,
            crl=decoded_crl,
        )
        return res

    def pull_envelopes(
        self,
        peer_device_id: str,
        *,
        after_seq: int = 0,
        limit: int = 50,
    ) -> SyncPullPage:
        return self._primary.get_pull_page(
            peer_device_id=peer_device_id,
            after_seq=after_seq,
            limit=limit,
        )

    def broadcast_crl(self, crl: SignedCRL) -> int:
        wire_bytes = json.dumps(
            {"frame_type": "signed_crl", "crl": serialize_crl(crl)},
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        self._record_wire_frame(wire_bytes)
        decoded_crl = deserialize_crl(json.loads(wire_bytes.decode("utf-8"))["crl"])

        with self._lock:
            targets = list(self._subscribers.values())
        delivered = 0
        for endpoint in targets:
            endpoint.accept_crl(decoded_crl)
            delivered += 1
        return delivered


class LANDirectSyncChannel(SyncNetworkChannel):
    """Transporte LAN directo con registro de peers en subred privada (RFC1918/loopback) sin internet."""

    channel_kind = SyncChannelKind.LAN_DIRECT

    def __init__(self, *, default_peer_id: Optional[str] = None) -> None:
        super().__init__()
        self._lock = threading.RLock()
        self._peers: Dict[str, Tuple[str, int, SyncNodeEndpoint]] = {}
        self._default_peer_id = default_peer_id

    def register_lan_peer(
        self,
        *,
        peer_device_id: str,
        host: str,
        port: int,
        endpoint: SyncNodeEndpoint,
    ) -> None:
        if not is_private_network_host(host):
            raise SyncSecurityError(
                f"LANDirectSyncChannel rechaza host fuera de subred privada/LAN: '{host}'."
            )
        if not (1 <= int(port) <= 65535):
            raise ValueError(f"Puerto LAN inválido: {port}")
        with self._lock:
            self._peers[peer_device_id] = (host.strip(), int(port), endpoint)
            if self._default_peer_id is None:
                self._default_peer_id = peer_device_id

    def list_lan_peers(self) -> Tuple[Tuple[str, str, int], ...]:
        with self._lock:
            return tuple(sorted((pid, host, port) for pid, (host, port, _) in self._peers.items()))

    def _resolve_target(self, target_peer_id: Optional[str] = None) -> SyncNodeEndpoint:
        with self._lock:
            pid = target_peer_id or self._default_peer_id
            if not pid or pid not in self._peers:
                raise SyncSecurityError(f"Peer LAN no registrado: {pid!r}")
            return self._peers[pid][2]

    def push_envelope(
        self,
        envelope: SyncEnvelopeBatch,
        *,
        crl: Optional[SignedCRL] = None,
        target_peer_id: Optional[str] = None,
    ) -> SyncPushResult:
        endpoint = self._resolve_target(target_peer_id)
        frame_obj: Dict[str, Any] = {"lan_envelope": serialize_envelope(envelope)}
        if crl is not None:
            frame_obj["crl"] = serialize_crl(crl)
        wire_bytes = json.dumps(frame_obj, separators=(",", ":"), sort_keys=True).encode("utf-8")
        self._record_wire_frame(wire_bytes)

        parsed = json.loads(wire_bytes.decode("utf-8"))
        decoded_env = deserialize_envelope(parsed["lan_envelope"])
        decoded_crl = deserialize_crl(parsed["crl"]) if parsed.get("crl") else None
        res, _ = endpoint.accept_envelope(
            decoded_env,
            channel=SyncChannelKind.LAN_DIRECT,
            crl=decoded_crl,
        )
        return res

    def pull_envelopes(
        self,
        peer_device_id: str,
        *,
        after_seq: int = 0,
        limit: int = 50,
        target_peer_id: Optional[str] = None,
    ) -> SyncPullPage:
        endpoint = self._resolve_target(target_peer_id)
        return endpoint.get_pull_page(
            peer_device_id=peer_device_id,
            after_seq=after_seq,
            limit=limit,
        )

    def broadcast_crl(self, crl: SignedCRL) -> int:
        wire_bytes = json.dumps({"lan_crl": serialize_crl(crl)}, separators=(",", ":"), sort_keys=True).encode("utf-8")
        self._record_wire_frame(wire_bytes)
        decoded_crl = deserialize_crl(json.loads(wire_bytes.decode("utf-8"))["lan_crl"])

        with self._lock:
            endpoints = [ep for _, _, ep in self._peers.values()]
        delivered = 0
        for ep in endpoints:
            ep.accept_crl(decoded_crl)
            delivered += 1
        return delivered


__all__ = [
    "InteractiveSASPairingCoordinator",
    "LANDirectSyncChannel",
    "PairingChallenge",
    "PairingReceipt",
    "PrivateHTTPSyncChannel",
    "PrivateWebSocketSyncChannel",
    "SQLiteSyncOutbox",
    "SyncBenchmarkStats",
    "SyncChannelKind",
    "SyncNetworkChannel",
    "SyncNodeEndpoint",
    "SyncPullPage",
    "SyncPushResult",
    "deserialize_crl",
    "deserialize_envelope",
    "deserialize_wrapped_epoch_key",
    "is_private_network_host",
    "serialize_crl",
    "serialize_enrollment_token",
    "serialize_envelope",
    "serialize_wrapped_epoch_key",
    "wire_frame_contains_plaintext",
]
