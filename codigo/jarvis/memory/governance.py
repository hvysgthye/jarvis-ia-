"""
Controlador de Gobernanza y Borrado Físico Verificable para Memory Engine 2.0 (ADR-015, ADR-016, ADR-023).

Responsabilidades:
- Gestión de Record DEK por recuerdo usando AES-256-GCM en `memory_record_keys`.
- Borrado físico verificable (`hard_delete`): PRAGMA secure_delete=ON, destrucción de DEK,
  eliminación de `vector_memory` y `memory_relations`, purga + rebuild de `vector_memory_fts`,
  VACUUM + `PRAGMA wal_checkpoint(TRUNCATE)`, tombstone sin contenido en `memory_tombstones`
  y escritura persistente en journal externo de tombstones.
- Prueba forense de borrado (`verify_deletion_proof` -> `DeletionVerificationReport`)
  con escaneo binario de `.db` y `.db-wal`.
- `replay_tombstones_post_restore()` para evitar resurrección de recuerdos tras restaurar backups.
"""

from dataclasses import dataclass
import json
import os
import sqlite3
import threading
import time
from typing import Dict, List, Optional, Sequence, Tuple
import uuid

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .contracts import (
    DeletionVerificationReport,
    MemoryProvenance,
    PrivacyClassification,
    ValidationStatus,
)

_NONCE_SIZE = 12


@dataclass(frozen=True)
class TombstoneRecord:
    tombstone_id: str
    memory_id: str
    workspace_id: str
    deleted_at: float
    epoch: int


@dataclass(frozen=True)
class TombstoneReplayReport:
    db_path: str
    tombstones_seen: int
    replayed_count: int
    purged_memory_ids: Tuple[str, ...]
    wal_truncated: bool
    integrity_ok: bool


class MemoryGovernanceController:
    """Gestiona claves DEK por recuerdo, borrado físico verificable y replay de tombstones."""

    def __init__(
        self,
        db_path: str,
        *,
        tombstone_journal_path: Optional[str] = None,
        master_key: Optional[bytes] = None,
    ):
        if not db_path or db_path == ":memory:" or str(db_path).startswith("file:"):
            raise ValueError("MemoryGovernanceController requiere una ruta de archivo SQLite persistente.")
        self.db_path = os.path.abspath(db_path)
        self.tombstone_journal_path = (
            os.path.abspath(tombstone_journal_path)
            if tombstone_journal_path
            else f"{self.db_path}.tombstones.jsonl"
        )
        if master_key is not None:
            if len(master_key) != 32:
                raise ValueError("master_key debe tener exactamente 32 bytes (AES-256).")
            self._master_key = bytes(master_key)
        else:
            self._master_key = AESGCM.generate_key(bit_length=256)
        self._lock = threading.RLock()

    @staticmethod
    def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type IN ('table', 'view') AND name = ?",
            (table_name,),
        ).fetchone()
        return row is not None

    @staticmethod
    def _ensure_wrapped_dek_column(conn: sqlite3.Connection) -> None:
        if not MemoryGovernanceController._table_exists(conn, "memory_record_keys"):
            return
        cols = {row[1] for row in conn.execute("PRAGMA table_info(memory_record_keys)").fetchall()}
        if "wrapped_dek" not in cols:
            conn.execute("ALTER TABLE memory_record_keys ADD COLUMN wrapped_dek BLOB")

    def _wrap_dek(self, workspace_id: str, memory_id: str, dek_epoch: int, dek: bytes) -> bytes:
        nonce = os.urandom(_NONCE_SIZE)
        aad = f"dek:{workspace_id}:{memory_id}:{dek_epoch}".encode("utf-8")
        ct = AESGCM(self._master_key).encrypt(nonce, dek, aad)
        return nonce + ct

    def _unwrap_dek(self, workspace_id: str, memory_id: str, dek_epoch: int, wrapped: bytes) -> bytes:
        if len(wrapped) <= _NONCE_SIZE:
            raise ValueError("wrapped_dek corrupto o truncado.")
        nonce = wrapped[:_NONCE_SIZE]
        ct = wrapped[_NONCE_SIZE:]
        aad = f"dek:{workspace_id}:{memory_id}:{dek_epoch}".encode("utf-8")
        return AESGCM(self._master_key).decrypt(nonce, ct, aad)

    def provision_record_dek(
        self,
        workspace_id: str,
        memory_id: str,
        *,
        user_id: str = "default_user",
        dek_epoch: int = 1,
        privacy_classification: PrivacyClassification = PrivacyClassification.PRIVATE,
        provenance: MemoryProvenance = MemoryProvenance.USER_EXPLICIT,
        validation_status: ValidationStatus = ValidationStatus.PROVISIONAL,
    ) -> bytes:
        """Genera y almacena una Record DEK (AES-256-GCM) envuelta en `memory_record_keys`."""
        dek = AESGCM.generate_key(bit_length=256)
        wrapped = self._wrap_dek(workspace_id, memory_id, dek_epoch, dek)
        now = time.time()

        with self._lock:
            conn = sqlite3.connect(self.db_path, timeout=10.0)
            try:
                conn.execute("PRAGMA secure_delete = ON")
                self._ensure_wrapped_dek_column(conn)
                with conn:
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO memory_record_keys (
                            memory_id, workspace_id, user_id, dek_epoch,
                            privacy_classification, provenance, validation_status,
                            created_at, updated_at, wrapped_dek
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            memory_id,
                            workspace_id,
                            user_id,
                            int(dek_epoch),
                            privacy_classification.value,
                            provenance.value,
                            validation_status.value,
                            now,
                            now,
                            wrapped,
                        ),
                    )
            finally:
                conn.close()
        return dek

    def get_record_dek(self, workspace_id: str, memory_id: str) -> Optional[bytes]:
        """Recupera y desenvuelve la Record DEK de `memory_record_keys`, o None si no existe."""
        with self._lock:
            conn = sqlite3.connect(self.db_path, timeout=10.0)
            try:
                if not self._table_exists(conn, "memory_record_keys"):
                    return None
                self._ensure_wrapped_dek_column(conn)
                row = conn.execute(
                    """
                    SELECT wrapped_dek, dek_epoch
                    FROM memory_record_keys
                    WHERE memory_id = ? AND workspace_id = ?
                    """,
                    (memory_id, workspace_id),
                ).fetchone()
            finally:
                conn.close()
        if not row or row[0] is None:
            return None
        return self._unwrap_dek(workspace_id, memory_id, int(row[1]), bytes(row[0]))

    def encrypt_record_payload(self, workspace_id: str, memory_id: str, plaintext: bytes) -> bytes:
        """Cifra un payload con la Record DEK (AES-256-GCM), provisionándola si no existe."""
        dek = self.get_record_dek(workspace_id, memory_id)
        if dek is None:
            dek = self.provision_record_dek(workspace_id, memory_id)
        nonce = os.urandom(_NONCE_SIZE)
        aad = f"record:{workspace_id}:{memory_id}".encode("utf-8")
        return nonce + AESGCM(dek).encrypt(nonce, plaintext, aad)

    def decrypt_record_payload(self, workspace_id: str, memory_id: str, ciphertext_blob: bytes) -> bytes:
        """Descifra un payload con su Record DEK; falla si la DEK fue destruida."""
        dek = self.get_record_dek(workspace_id, memory_id)
        if dek is None:
            raise KeyError(f"Record DEK no encontrada o destruida para {workspace_id}/{memory_id}")
        if len(ciphertext_blob) <= _NONCE_SIZE:
            raise ValueError("ciphertext_blob corrupto o truncado.")
        nonce = ciphertext_blob[:_NONCE_SIZE]
        ct = ciphertext_blob[_NONCE_SIZE:]
        aad = f"record:{workspace_id}:{memory_id}".encode("utf-8")
        return AESGCM(dek).decrypt(nonce, ct, aad)

    def _append_tombstone_journal(self, record: TombstoneRecord) -> None:
        parent = os.path.dirname(self.tombstone_journal_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        entry = {
            "tombstone_id": record.tombstone_id,
            "memory_id": record.memory_id,
            "workspace_id": record.workspace_id,
            "deleted_at": record.deleted_at,
            "epoch": record.epoch,
        }
        line = json.dumps(entry, separators=(",", ":"), sort_keys=True) + "\n"
        with open(self.tombstone_journal_path, "a", encoding="utf-8") as fh:
            fh.write(line)
            fh.flush()
            os.fsync(fh.fileno())

    def _read_journal_tombstones(self) -> List[TombstoneRecord]:
        if not os.path.exists(self.tombstone_journal_path):
            return []
        records: List[TombstoneRecord] = []
        with open(self.tombstone_journal_path, "r", encoding="utf-8") as fh:
            for raw_line in fh:
                line = raw_line.strip()
                if not line:
                    continue
                data = json.loads(line)
                records.append(
                    TombstoneRecord(
                        tombstone_id=str(data["tombstone_id"]),
                        memory_id=str(data["memory_id"]),
                        workspace_id=str(data["workspace_id"]),
                        deleted_at=float(data["deleted_at"]),
                        epoch=int(data.get("epoch", 1)),
                    )
                )
        return records

    @staticmethod
    def _wal_is_truncated(db_path: str) -> bool:
        wal_path = f"{db_path}-wal"
        if not os.path.exists(wal_path):
            return True
        return os.path.getsize(wal_path) == 0

    @staticmethod
    def _scan_binary_occurrences(db_path: str, witness_strings: Sequence[str]) -> int:
        if not witness_strings:
            return 0
        needles = [w.encode("utf-8") for w in witness_strings if w]
        if not needles:
            return 0
        total = 0
        for target in (db_path, f"{db_path}-wal"):
            if not os.path.exists(target):
                continue
            with open(target, "rb") as fh:
                raw = fh.read()
            for needle in needles:
                total += raw.count(needle)
        return total

    def hard_delete(
        self,
        workspace_id: str,
        memory_id: str,
        *,
        epoch: Optional[int] = None,
        witness_strings: Sequence[str] = (),
    ) -> DeletionVerificationReport:
        """Ejecuta borrado físico verificable completo conforme a ADR-016."""
        deleted_at = time.time()
        tombstone_id = f"tomb_{uuid.uuid4().hex[:12]}"

        with self._lock:
            conn = sqlite3.connect(self.db_path, timeout=10.0)
            try:
                conn.execute("PRAGMA secure_delete = ON")
                effective_epoch = int(epoch) if epoch is not None else 1

                if self._table_exists(conn, "memory_record_keys"):
                    row = conn.execute(
                        "SELECT dek_epoch FROM memory_record_keys WHERE memory_id = ? AND workspace_id = ?",
                        (memory_id, workspace_id),
                    ).fetchone()
                    if row and epoch is None:
                        effective_epoch = int(row[0])

                with conn:
                    if self._table_exists(conn, "memory_record_keys"):
                        conn.execute(
                            "DELETE FROM memory_record_keys WHERE memory_id = ? AND workspace_id = ?",
                            (memory_id, workspace_id),
                        )

                    if self._table_exists(conn, "memory_relations"):
                        conn.execute(
                            """
                            DELETE FROM memory_relations
                            WHERE workspace_id = ?
                              AND (source_memory_id = ? OR target_memory_id = ?)
                            """,
                            (workspace_id, memory_id, memory_id),
                        )

                    if self._table_exists(conn, "vector_memory"):
                        conn.execute(
                            "DELETE FROM vector_memory WHERE memory_id = ? AND workspace_id = ?",
                            (memory_id, workspace_id),
                        )

                    if self._table_exists(conn, "vector_memory_fts"):
                        conn.execute(
                            "DELETE FROM vector_memory_fts WHERE memory_id = ? AND workspace_id = ?",
                            (memory_id, workspace_id),
                        )
                        conn.execute(
                            "INSERT INTO vector_memory_fts(vector_memory_fts) VALUES('rebuild')"
                        )

                    if self._table_exists(conn, "memory_tombstones"):
                        conn.execute(
                            """
                            INSERT OR REPLACE INTO memory_tombstones
                                (tombstone_id, memory_id, workspace_id, deleted_at, epoch)
                            VALUES (?, ?, ?, ?, ?)
                            """,
                            (tombstone_id, memory_id, workspace_id, deleted_at, effective_epoch),
                        )

                # Compactación física para eliminar slack space residual y truncado de WAL
                conn.execute("VACUUM")
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            finally:
                conn.close()

            tombstone = TombstoneRecord(
                tombstone_id=tombstone_id,
                memory_id=memory_id,
                workspace_id=workspace_id,
                deleted_at=deleted_at,
                epoch=effective_epoch,
            )
            self._append_tombstone_journal(tombstone)

        return self.verify_deletion_proof(
            workspace_id=workspace_id,
            memory_id=memory_id,
            witness_strings=witness_strings,
        )

    def verify_deletion_proof(
        self,
        workspace_id: str,
        memory_id: str,
        *,
        witness_strings: Sequence[str] = (),
    ) -> DeletionVerificationReport:
        """Verifica 0 filas, 0 hits FTS5, WAL truncado, tombstone presente y 0 ocurrencias binarias."""
        with self._lock:
            conn = sqlite3.connect(self.db_path, timeout=10.0)
            try:
                conn.execute("PRAGMA secure_delete = ON")
                secure_delete_on = int(conn.execute("PRAGMA secure_delete").fetchone()[0]) == 1

                vmem_count = 0
                if self._table_exists(conn, "vector_memory"):
                    vmem_count = int(
                        conn.execute(
                            "SELECT COUNT(*) FROM vector_memory WHERE memory_id = ? AND workspace_id = ?",
                            (memory_id, workspace_id),
                        ).fetchone()[0]
                    )

                dek_count = 0
                if self._table_exists(conn, "memory_record_keys"):
                    dek_count = int(
                        conn.execute(
                            "SELECT COUNT(*) FROM memory_record_keys WHERE memory_id = ? AND workspace_id = ?",
                            (memory_id, workspace_id),
                        ).fetchone()[0]
                    )

                rel_count = 0
                if self._table_exists(conn, "memory_relations"):
                    rel_count = int(
                        conn.execute(
                            """
                            SELECT COUNT(*) FROM memory_relations
                            WHERE workspace_id = ?
                              AND (source_memory_id = ? OR target_memory_id = ?)
                            """,
                            (workspace_id, memory_id, memory_id),
                        ).fetchone()[0]
                    )

                fts_hits = 0
                if self._table_exists(conn, "vector_memory_fts"):
                    fts_hits = int(
                        conn.execute(
                            "SELECT COUNT(*) FROM vector_memory_fts WHERE memory_id = ? AND workspace_id = ?",
                            (memory_id, workspace_id),
                        ).fetchone()[0]
                    )
                    for witness in witness_strings:
                        token = witness.strip()
                        if token:
                            try:
                                fts_hits += int(
                                    conn.execute(
                                        "SELECT COUNT(*) FROM vector_memory_fts WHERE content MATCH ? AND workspace_id = ?",
                                        (f'"{token}"', workspace_id),
                                    ).fetchone()[0]
                                )
                            except sqlite3.OperationalError:
                                pass

                tomb_row = None
                if self._table_exists(conn, "memory_tombstones"):
                    tomb_row = conn.execute(
                        """
                        SELECT deleted_at, epoch
                        FROM memory_tombstones
                        WHERE memory_id = ? AND workspace_id = ?
                        ORDER BY epoch DESC, deleted_at DESC
                        LIMIT 1
                        """,
                        (memory_id, workspace_id),
                    ).fetchone()
            finally:
                conn.close()

            wal_truncated = self._wal_is_truncated(self.db_path)
            binary_hits = self._scan_binary_occurrences(self.db_path, witness_strings)

            tombstone_emitted = tomb_row is not None
            deleted_at = float(tomb_row[0]) if tomb_row else 0.0
            tombstone_epoch = int(tomb_row[1]) if tomb_row else 0

            dek_destroyed = dek_count == 0
            fts5_purged = fts_hits == 0
            verified_clean = (
                vmem_count == 0
                and dek_destroyed
                and rel_count == 0
                and fts5_purged
                and wal_truncated
                and tombstone_emitted
                and binary_hits == 0
            )

            return DeletionVerificationReport(
                memory_id=memory_id,
                workspace_id=workspace_id,
                dek_rotated_or_destroyed=dek_destroyed,
                secure_delete_enabled=secure_delete_on,
                fts5_purged=fts5_purged,
                wal_checkpoint_truncated=wal_truncated,
                tombstone_emitted=tombstone_emitted,
                tombstone_epoch=tombstone_epoch,
                deleted_at=deleted_at,
                verified_clean=verified_clean,
            )

    def replay_tombstones_post_restore(self) -> TombstoneReplayReport:
        """Re-aplica todos los tombstones (journal externo + tabla) tras restaurar un backup (ADR-023)."""
        if not os.path.exists(self.db_path):
            raise FileNotFoundError(f"SQLite database not found: {self.db_path}")

        with self._lock:
            merged: Dict[Tuple[str, str], TombstoneRecord] = {}
            for rec in self._read_journal_tombstones():
                key = (rec.workspace_id, rec.memory_id)
                prev = merged.get(key)
                if prev is None or (rec.epoch, rec.deleted_at) > (prev.epoch, prev.deleted_at):
                    merged[key] = rec

            conn = sqlite3.connect(self.db_path, timeout=10.0)
            try:
                if self._table_exists(conn, "memory_tombstones"):
                    rows = conn.execute(
                        "SELECT tombstone_id, memory_id, workspace_id, deleted_at, epoch FROM memory_tombstones"
                    ).fetchall()
                    for tomb_id, mem_id, ws_id, del_at, ep in rows:
                        rec = TombstoneRecord(
                            tombstone_id=str(tomb_id),
                            memory_id=str(mem_id),
                            workspace_id=str(ws_id),
                            deleted_at=float(del_at),
                            epoch=int(ep),
                        )
                        key = (rec.workspace_id, rec.memory_id)
                        prev = merged.get(key)
                        if prev is None or (rec.epoch, rec.deleted_at) > (prev.epoch, prev.deleted_at):
                            merged[key] = rec

                if not merged:
                    integrity_row = conn.execute("PRAGMA integrity_check").fetchone()
                    integrity_ok = bool(integrity_row and str(integrity_row[0]).lower() == "ok")
                    return TombstoneReplayReport(
                        db_path=self.db_path,
                        tombstones_seen=0,
                        replayed_count=0,
                        purged_memory_ids=(),
                        wal_truncated=self._wal_is_truncated(self.db_path),
                        integrity_ok=integrity_ok,
                    )

                conn.execute("PRAGMA secure_delete = ON")
                has_keys = self._table_exists(conn, "memory_record_keys")
                has_rel = self._table_exists(conn, "memory_relations")
                has_vmem = self._table_exists(conn, "vector_memory")
                has_fts = self._table_exists(conn, "vector_memory_fts")
                has_tomb = self._table_exists(conn, "memory_tombstones")
                has_rag_docs = self._table_exists(conn, "rag_documents")
                has_rag_chunks = self._table_exists(conn, "rag_chunks")
                has_rag_fts = self._table_exists(conn, "rag_chunks_fts")
                has_rag_emb = self._table_exists(conn, "rag_embeddings")

                purged_ids: List[str] = []
                with conn:
                    for rec in merged.values():
                        removed_any = False
                        if has_keys:
                            cur = conn.execute(
                                "DELETE FROM memory_record_keys WHERE memory_id = ? AND workspace_id = ?",
                                (rec.memory_id, rec.workspace_id),
                            )
                            removed_any = removed_any or cur.rowcount > 0
                        if has_rel:
                            cur = conn.execute(
                                """
                                DELETE FROM memory_relations
                                WHERE workspace_id = ?
                                  AND (source_memory_id = ? OR target_memory_id = ?)
                                """,
                                (rec.workspace_id, rec.memory_id, rec.memory_id),
                            )
                            removed_any = removed_any or cur.rowcount > 0
                        if has_vmem:
                            cur = conn.execute(
                                "DELETE FROM vector_memory WHERE memory_id = ? AND workspace_id = ?",
                                (rec.memory_id, rec.workspace_id),
                            )
                            removed_any = removed_any or cur.rowcount > 0
                        if has_fts:
                            cur = conn.execute(
                                "DELETE FROM vector_memory_fts WHERE memory_id = ? AND workspace_id = ?",
                                (rec.memory_id, rec.workspace_id),
                            )
                            removed_any = removed_any or cur.rowcount > 0
                        if has_rag_emb:
                            cur = conn.execute(
                                "DELETE FROM rag_embeddings WHERE document_id = ? AND workspace_id = ?",
                                (rec.memory_id, rec.workspace_id),
                            )
                            removed_any = removed_any or cur.rowcount > 0
                        if has_rag_fts:
                            cur = conn.execute(
                                "DELETE FROM rag_chunks_fts WHERE document_id = ? AND workspace_id = ?",
                                (rec.memory_id, rec.workspace_id),
                            )
                            removed_any = removed_any or cur.rowcount > 0
                        if has_rag_chunks:
                            cur = conn.execute(
                                "DELETE FROM rag_chunks WHERE document_id = ? AND workspace_id = ?",
                                (rec.memory_id, rec.workspace_id),
                            )
                            removed_any = removed_any or cur.rowcount > 0
                        if has_rag_docs:
                            cur = conn.execute(
                                "DELETE FROM rag_documents WHERE document_id = ? AND workspace_id = ?",
                                (rec.memory_id, rec.workspace_id),
                            )
                            removed_any = removed_any or cur.rowcount > 0
                        if has_tomb:
                            conn.execute(
                                """
                                INSERT OR REPLACE INTO memory_tombstones
                                    (tombstone_id, memory_id, workspace_id, deleted_at, epoch)
                                VALUES (?, ?, ?, ?, ?)
                                """,
                                (
                                    rec.tombstone_id,
                                    rec.memory_id,
                                    rec.workspace_id,
                                    rec.deleted_at,
                                    rec.epoch,
                                ),
                            )
                        if removed_any:
                            purged_ids.append(rec.memory_id)

                    if has_fts:
                        conn.execute(
                            "INSERT INTO vector_memory_fts(vector_memory_fts) VALUES('rebuild')"
                        )
                    if has_rag_fts:
                        conn.execute(
                            "INSERT INTO rag_chunks_fts(rag_chunks_fts) VALUES('rebuild')"
                        )

                conn.execute("VACUUM")
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                integrity_row = conn.execute("PRAGMA integrity_check").fetchone()
                integrity_ok = bool(integrity_row and str(integrity_row[0]).lower() == "ok")
            finally:
                conn.close()

            return TombstoneReplayReport(
                db_path=self.db_path,
                tombstones_seen=len(merged),
                replayed_count=len(purged_ids),
                purged_memory_ids=tuple(sorted(purged_ids)),
                wal_truncated=self._wal_is_truncated(self.db_path),
                integrity_ok=integrity_ok,
            )
