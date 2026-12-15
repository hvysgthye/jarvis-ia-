"""
Migrador de Esquema SQLite v1 -> v2 para Memory Engine 2.0 (ADR-016, ADR-023, MIGRATION-012).

Asegura:
- Backup online automático previo a la migración (PRAGMA wal_checkpoint + sqlite3.backup).
- Creación idempotente de las 6 tablas de Fase 12 sin alterar datos v1 existentes.
- Tabla `memory_tombstones` estrictamente libre de columnas de contenido/PII.
- Validación `PRAGMA integrity_check` y restauración determinista `rollback_to_backup()`.
"""

from dataclasses import dataclass
import hashlib
import os
import sqlite3
import time
from typing import Callable, List, Optional, Tuple
import uuid


class MigrationError(RuntimeError):
    """Error lanzado cuando una migración de esquema falla y dispara rollback."""

    def __init__(self, message: str, *, backup_path: Optional[str] = None, rolled_back: bool = False):
        super().__init__(message)
        self.backup_path = backup_path
        self.rolled_back = rolled_back


@dataclass(frozen=True)
class MigrationReport:
    db_path: str
    from_version: int
    to_version: int
    backup_path: Optional[str]
    applied_tables: Tuple[str, ...]
    integrity_ok: bool
    already_applied: bool
    rolled_back: bool = False
    error: Optional[str] = None


_V2_DDL_STATEMENTS: Tuple[Tuple[str, str], ...] = (
    (
        "memory_schema_migrations",
        """
        CREATE TABLE IF NOT EXISTS memory_schema_migrations (
            version INTEGER PRIMARY KEY,
            applied_at REAL NOT NULL,
            checksum TEXT NOT NULL,
            status TEXT NOT NULL
        )
        """,
    ),
    (
        "memory_record_keys",
        """
        CREATE TABLE IF NOT EXISTS memory_record_keys (
            memory_id TEXT PRIMARY KEY,
            workspace_id TEXT NOT NULL,
            user_id TEXT NOT NULL DEFAULT 'default_user',
            dek_epoch INTEGER NOT NULL DEFAULT 1,
            privacy_classification TEXT NOT NULL DEFAULT 'PRIVATE',
            provenance TEXT NOT NULL DEFAULT 'USER_EXPLICIT',
            validation_status TEXT NOT NULL DEFAULT 'PROVISIONAL',
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        )
        """,
    ),
    (
        "memory_relations",
        """
        CREATE TABLE IF NOT EXISTS memory_relations (
            relation_id TEXT PRIMARY KEY,
            workspace_id TEXT NOT NULL,
            source_memory_id TEXT NOT NULL,
            target_memory_id TEXT NOT NULL,
            relation_type TEXT NOT NULL,
            weight REAL NOT NULL DEFAULT 1.0,
            created_at REAL NOT NULL
        )
        """,
    ),
    (
        "memory_tombstones",
        """
        CREATE TABLE IF NOT EXISTS memory_tombstones (
            tombstone_id TEXT PRIMARY KEY,
            memory_id TEXT NOT NULL,
            workspace_id TEXT NOT NULL,
            deleted_at REAL NOT NULL,
            epoch INTEGER NOT NULL DEFAULT 1
        )
        """,
    ),
    (
        "sync_device_registry",
        """
        CREATE TABLE IF NOT EXISTS sync_device_registry (
            device_id TEXT PRIMARY KEY,
            workspace_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            ed25519_public_key BLOB NOT NULL,
            x25519_public_key BLOB NOT NULL,
            sas_code TEXT NOT NULL,
            sas_verified INTEGER NOT NULL DEFAULT 0,
            epoch INTEGER NOT NULL DEFAULT 1,
            revoked INTEGER NOT NULL DEFAULT 0,
            registered_at REAL NOT NULL,
            revoked_at REAL
        )
        """,
    ),
    (
        "sync_peer_cursors",
        """
        CREATE TABLE IF NOT EXISTS sync_peer_cursors (
            peer_device_id TEXT NOT NULL,
            workspace_id TEXT NOT NULL,
            last_epoch INTEGER NOT NULL DEFAULT 1,
            last_seq INTEGER NOT NULL DEFAULT 0,
            updated_at REAL NOT NULL,
            PRIMARY KEY (peer_device_id, workspace_id)
        )
        """,
    ),
)

_V2_INDEX_STATEMENTS: Tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS idx_mem_keys_ws_user ON memory_record_keys(workspace_id, user_id)",
    "CREATE INDEX IF NOT EXISTS idx_mem_rel_ws_src ON memory_relations(workspace_id, source_memory_id)",
    "CREATE INDEX IF NOT EXISTS idx_mem_tomb_ws_mem ON memory_tombstones(workspace_id, memory_id)",
    "CREATE INDEX IF NOT EXISTS idx_sync_dev_ws ON sync_device_registry(workspace_id, revoked)",
)

_V2_CHECKSUM = hashlib.sha256(
    "\n".join(stmt for _, stmt in _V2_DDL_STATEMENTS).encode("utf-8")
).hexdigest()

_V3_HLC_COLUMNS: Tuple[Tuple[str, str], ...] = (
    ("hlc_physical_ms", "INTEGER NOT NULL DEFAULT 0"),
    ("hlc_logical", "INTEGER NOT NULL DEFAULT 0"),
    ("hlc_device_id", "TEXT NOT NULL DEFAULT ''"),
)

_V3_OUTBOX_DDL = """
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

_V3_INDEX_STATEMENTS: Tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS idx_sync_outbox_ws_status ON sync_outbox_queue(workspace_id, status, hlc_physical_ms, hlc_logical)",
    "CREATE INDEX IF NOT EXISTS idx_mem_keys_hlc ON memory_record_keys(workspace_id, hlc_physical_ms, hlc_logical)",
)

_V3_CHECKSUM = hashlib.sha256(
    (_V3_OUTBOX_DDL + "\n" + "\n".join(f"{c}:{t}" for c, t in _V3_HLC_COLUMNS)).encode("utf-8")
).hexdigest()

_V4_DDL_STATEMENTS: Tuple[Tuple[str, str], ...] = (
    (
        "rag_documents",
        """
        CREATE TABLE IF NOT EXISTS rag_documents (
            document_id TEXT PRIMARY KEY,
            workspace_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            relative_path TEXT NOT NULL,
            doc_format TEXT NOT NULL,
            doc_sha256 TEXT NOT NULL,
            chunker_version TEXT NOT NULL,
            privacy_classification TEXT NOT NULL DEFAULT 'PRIVATE',
            dek_epoch INTEGER NOT NULL DEFAULT 1,
            chunk_count INTEGER NOT NULL DEFAULT 0,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        )
        """,
    ),
    (
        "rag_chunks",
        """
        CREATE TABLE IF NOT EXISTS rag_chunks (
            chunk_id TEXT PRIMARY KEY,
            source_id TEXT NOT NULL,
            document_id TEXT NOT NULL,
            workspace_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            chunk_index INTEGER NOT NULL,
            chunk_sha256 TEXT NOT NULL,
            page_start INTEGER,
            page_end INTEGER,
            line_start INTEGER NOT NULL,
            line_end INTEGER NOT NULL,
            heading_path TEXT NOT NULL DEFAULT '',
            content TEXT NOT NULL,
            untrusted_flagged INTEGER NOT NULL DEFAULT 0,
            injection_signals TEXT NOT NULL DEFAULT '[]',
            created_at REAL NOT NULL,
            UNIQUE(workspace_id, user_id, document_id, source_id)
        )
        """,
    ),
    (
        "rag_chunks_fts",
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS rag_chunks_fts USING fts5(
            source_id UNINDEXED,
            document_id UNINDEXED,
            workspace_id UNINDEXED,
            user_id UNINDEXED,
            content
        )
        """,
    ),
    (
        "rag_embeddings",
        """
        CREATE TABLE IF NOT EXISTS rag_embeddings (
            chunk_id TEXT PRIMARY KEY,
            source_id TEXT NOT NULL,
            document_id TEXT NOT NULL,
            workspace_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            model_id TEXT NOT NULL,
            dimensions INTEGER NOT NULL,
            vector_json TEXT NOT NULL,
            created_at REAL NOT NULL
        )
        """,
    ),
)

_V4_INDEX_STATEMENTS: Tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS idx_rag_docs_ws_user ON rag_documents(workspace_id, user_id)",
    "CREATE INDEX IF NOT EXISTS idx_rag_docs_ws_user_sha ON rag_documents(workspace_id, user_id, doc_sha256)",
    "CREATE INDEX IF NOT EXISTS idx_rag_chunks_ws_user_doc ON rag_chunks(workspace_id, user_id, document_id)",
    "CREATE INDEX IF NOT EXISTS idx_rag_chunks_ws_user_source ON rag_chunks(workspace_id, user_id, source_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_rag_chunks_scope_doc_source ON rag_chunks(workspace_id, user_id, document_id, source_id)",
    "CREATE INDEX IF NOT EXISTS idx_rag_emb_ws_user_doc ON rag_embeddings(workspace_id, user_id, document_id)",
)

_V4_CHECKSUM = hashlib.sha256(
    "\n".join(stmt for _, stmt in _V4_DDL_STATEMENTS).encode("utf-8")
).hexdigest()


class MemorySchemaMigrator:
    """Migrador determinista SQLite v1 -> v2 -> v3 -> v4 con backup previo, integrity_check y rollback."""

    TARGET_VERSION: int = 2
    V3_VERSION: int = 3
    V4_VERSION: int = 4
    PHASE12_TABLES: Tuple[str, ...] = tuple(name for name, _ in _V2_DDL_STATEMENTS)
    PHASE13_TABLES: Tuple[str, ...] = ("sync_outbox_queue",)
    PHASE14_RAG_TABLES: Tuple[str, ...] = tuple(name for name, _ in _V4_DDL_STATEMENTS)
    HLC_TARGET_TABLES: Tuple[str, ...] = ("memory_record_keys", "memory_tombstones")

    def __init__(self, db_path: str, backup_dir: Optional[str] = None):
        if not db_path or db_path == ":memory:" or str(db_path).startswith("file:"):
            raise ValueError("MemorySchemaMigrator requiere una ruta de archivo SQLite persistente.")
        self.db_path = os.path.abspath(db_path)
        self.backup_dir = (
            os.path.abspath(backup_dir)
            if backup_dir
            else os.path.join(os.path.dirname(self.db_path), "backups")
        )

    @staticmethod
    def verify_integrity(db_path: str) -> bool:
        """Ejecuta PRAGMA integrity_check sobre una base SQLite."""
        if not db_path or not os.path.exists(db_path):
            return False
        conn = sqlite3.connect(db_path, timeout=5.0)
        try:
            row = conn.execute("PRAGMA integrity_check").fetchone()
            return bool(row and str(row[0]).lower() == "ok")
        except sqlite3.Error:
            return False
        finally:
            conn.close()

    def get_current_version(self) -> int:
        """Retorna la versión actual de esquema (1 para bases v1 existentes, 2 para Fase 12)."""
        if not os.path.exists(self.db_path):
            raise FileNotFoundError(f"SQLite database not found: {self.db_path}")
        conn = sqlite3.connect(self.db_path, timeout=5.0)
        try:
            user_ver = int(conn.execute("PRAGMA user_version").fetchone()[0])
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if "memory_schema_migrations" in tables:
                row = conn.execute(
                    "SELECT MAX(version) FROM memory_schema_migrations WHERE status = 'APPLIED'"
                ).fetchone()
                if row and row[0] is not None:
                    return max(user_ver, int(row[0]))
            if user_ver > 0:
                return user_ver
            return 1 if "vector_memory" in tables else 0
        finally:
            conn.close()

    def _table_columns(self, conn: sqlite3.Connection, table_name: str) -> set:
        rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
        return {str(row[1]).lower() for row in rows}

    def _has_all_v3_columns(self) -> bool:
        conn = sqlite3.connect(self.db_path, timeout=5.0)
        try:
            existing_tables = {
                row[0]
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            if "sync_outbox_queue" not in existing_tables:
                return False
            for tbl in self.HLC_TARGET_TABLES:
                if tbl not in existing_tables:
                    return False
                cols = self._table_columns(conn, tbl)
                for col_name, _ in _V3_HLC_COLUMNS:
                    if col_name not in cols:
                        return False
            return True
        finally:
            conn.close()

    def migrate_v2_to_v3(
        self,
        *,
        inject_failure_hook: Optional[Callable[[sqlite3.Connection], None]] = None,
    ) -> MigrationReport:
        """Ejecuta migración idempotente v2 -> v3 (columnas HLC + `sync_outbox_queue`) con backup y rollback."""
        if not os.path.exists(self.db_path):
            raise FileNotFoundError(f"SQLite database not found: {self.db_path}")

        current_ver = self.get_current_version()
        if current_ver < self.TARGET_VERSION:
            self.migrate()
            current_ver = self.get_current_version()

        if current_ver >= self.V3_VERSION and self._has_all_v3_columns():
            if not self.verify_integrity(self.db_path):
                raise MigrationError("Database failed PRAGMA integrity_check on v3 verification.")
            return MigrationReport(
                db_path=self.db_path,
                from_version=current_ver,
                to_version=self.V3_VERSION,
                backup_path=None,
                applied_tables=(),
                integrity_ok=True,
                already_applied=True,
            )

        backup_path = self.create_backup()
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = sqlite3.connect(self.db_path, timeout=10.0)
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA secure_delete = ON")

            with conn:
                for tbl in self.HLC_TARGET_TABLES:
                    cols = self._table_columns(conn, tbl)
                    for col_name, col_def in _V3_HLC_COLUMNS:
                        if col_name not in cols:
                            conn.execute(f"ALTER TABLE {tbl} ADD COLUMN {col_name} {col_def}")

                conn.execute(_V3_OUTBOX_DDL)
                for idx_ddl in _V3_INDEX_STATEMENTS:
                    conn.execute(idx_ddl)

                if inject_failure_hook is not None:
                    inject_failure_hook(conn)

                conn.execute(
                    """
                    INSERT OR REPLACE INTO memory_schema_migrations
                        (version, applied_at, checksum, status)
                    VALUES (?, ?, ?, ?)
                    """,
                    (self.V3_VERSION, time.time(), _V3_CHECKSUM, "APPLIED"),
                )
                conn.execute(f"PRAGMA user_version = {self.V3_VERSION}")

            conn.close()
            conn = None

            if not self.verify_integrity(self.db_path):
                raise RuntimeError("PRAGMA integrity_check failed after v2 -> v3 migration.")

            return MigrationReport(
                db_path=self.db_path,
                from_version=current_ver,
                to_version=self.V3_VERSION,
                backup_path=backup_path,
                applied_tables=self.PHASE13_TABLES,
                integrity_ok=True,
                already_applied=False,
            )
        except Exception as exc:
            if conn is not None:
                try:
                    conn.rollback()
                except sqlite3.Error:
                    pass
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
            rolled_back = self.rollback_to_backup(backup_path)
            raise MigrationError(
                f"Migration v{current_ver} -> v{self.V3_VERSION} failed and rolled back: {exc}",
                backup_path=backup_path,
                rolled_back=rolled_back,
            ) from exc

    @staticmethod
    def _rag_chunks_unique_index_columns(conn: sqlite3.Connection) -> List[Tuple[str, ...]]:
        """Retorna las tuplas de columnas de todos los índices UNIQUE existentes en `rag_chunks`."""
        unique_col_sets: List[Tuple[str, ...]] = []
        idx_rows = conn.execute("PRAGMA index_list(rag_chunks)").fetchall()
        for row in idx_rows:
            # PRAGMA index_list: (seq, name, unique, origin, partial)
            idx_name = str(row[1])
            is_unique = bool(row[2])
            if not is_unique:
                continue
            escaped_name = idx_name.replace('"', '""')
            info_rows = conn.execute(f'PRAGMA index_info("{escaped_name}")').fetchall()
            cols = tuple(str(r[2]).lower() for r in sorted(info_rows, key=lambda item: int(item[0])))
            if cols:
                unique_col_sets.append(cols)
        return unique_col_sets

    @classmethod
    def _rag_chunks_has_legacy_global_unique(cls, conn: sqlite3.Connection) -> bool:
        """Detecta si `rag_chunks` todavía posee una restricción UNIQUE global solo sobre `source_id`."""
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='rag_chunks'"
        ).fetchone()
        if not exists:
            return False
        unique_sets = cls._rag_chunks_unique_index_columns(conn)
        return ("source_id",) in unique_sets

    @classmethod
    def _rag_chunks_has_scoped_unique(cls, conn: sqlite3.Connection) -> bool:
        """Verifica que `rag_chunks` tiene índice UNIQUE compuesto `(workspace_id, user_id, document_id, source_id)`."""
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='rag_chunks'"
        ).fetchone()
        if not exists:
            return False
        unique_sets = cls._rag_chunks_unique_index_columns(conn)
        return ("workspace_id", "user_id", "document_id", "source_id") in unique_sets

    @staticmethod
    def _rebuild_rag_chunks_scoped_unique(conn: sqlite3.Connection) -> None:
        """Reconstruye `rag_chunks` eliminando `UNIQUE(source_id)` global y aplicando el índice compuesto por scope."""
        conn.execute("DROP TABLE IF EXISTS rag_chunks_v4_migrated")
        conn.execute(
            """
            CREATE TABLE rag_chunks_v4_migrated (
                chunk_id TEXT PRIMARY KEY,
                source_id TEXT NOT NULL,
                document_id TEXT NOT NULL,
                workspace_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                chunk_index INTEGER NOT NULL,
                chunk_sha256 TEXT NOT NULL,
                page_start INTEGER,
                page_end INTEGER,
                line_start INTEGER NOT NULL,
                line_end INTEGER NOT NULL,
                heading_path TEXT NOT NULL DEFAULT '',
                content TEXT NOT NULL,
                untrusted_flagged INTEGER NOT NULL DEFAULT 0,
                injection_signals TEXT NOT NULL DEFAULT '[]',
                created_at REAL NOT NULL,
                UNIQUE(workspace_id, user_id, document_id, source_id)
            )
            """
        )
        conn.execute(
            """
            INSERT INTO rag_chunks_v4_migrated (
                chunk_id, source_id, document_id, workspace_id, user_id,
                chunk_index, chunk_sha256, page_start, page_end,
                line_start, line_end, heading_path, content,
                untrusted_flagged, injection_signals, created_at
            )
            SELECT
                chunk_id, source_id, document_id, workspace_id, user_id,
                chunk_index, chunk_sha256, page_start, page_end,
                line_start, line_end, heading_path, content,
                untrusted_flagged, injection_signals, created_at
            FROM rag_chunks
            """
        )
        conn.execute("DROP TABLE rag_chunks")
        conn.execute("ALTER TABLE rag_chunks_v4_migrated RENAME TO rag_chunks")

    def _has_all_v4_tables(self) -> bool:
        conn = sqlite3.connect(self.db_path, timeout=5.0)
        try:
            existing_tables = {
                row[0]
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            if not all(tbl in existing_tables for tbl in self.PHASE14_RAG_TABLES):
                return False
            if self._rag_chunks_has_legacy_global_unique(conn):
                return False
            if not self._rag_chunks_has_scoped_unique(conn):
                return False
            return True
        finally:
            conn.close()

    def migrate_v3_to_v4(
        self,
        *,
        inject_failure_hook: Optional[Callable[[sqlite3.Connection], None]] = None,
    ) -> MigrationReport:
        """Ejecuta migración idempotente v3 -> v4 (tablas RAG particionadas + FTS5 + UNIQUE compuesto) con backup y rollback."""
        if not os.path.exists(self.db_path):
            raise FileNotFoundError(f"SQLite database not found: {self.db_path}")

        current_ver = self.get_current_version()
        if current_ver < self.V3_VERSION:
            self.migrate_v2_to_v3()
            current_ver = self.get_current_version()

        if current_ver >= self.V4_VERSION and self._has_all_v4_tables():
            if not self.verify_integrity(self.db_path):
                raise MigrationError("Database failed PRAGMA integrity_check on v4 verification.")
            return MigrationReport(
                db_path=self.db_path,
                from_version=current_ver,
                to_version=self.V4_VERSION,
                backup_path=None,
                applied_tables=(),
                integrity_ok=True,
                already_applied=True,
            )

        backup_path = self.create_backup()
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = sqlite3.connect(self.db_path, timeout=10.0)
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA secure_delete = ON")

            with conn:
                for _, ddl in _V4_DDL_STATEMENTS:
                    conn.execute(ddl)
                if self._rag_chunks_has_legacy_global_unique(conn):
                    self._rebuild_rag_chunks_scoped_unique(conn)
                for idx_ddl in _V4_INDEX_STATEMENTS:
                    conn.execute(idx_ddl)

                if inject_failure_hook is not None:
                    inject_failure_hook(conn)

                conn.execute(
                    """
                    INSERT OR REPLACE INTO memory_schema_migrations
                        (version, applied_at, checksum, status)
                    VALUES (?, ?, ?, ?)
                    """,
                    (self.V4_VERSION, time.time(), _V4_CHECKSUM, "APPLIED"),
                )
                conn.execute(f"PRAGMA user_version = {self.V4_VERSION}")

            conn.close()
            conn = None

            if not self.verify_integrity(self.db_path):
                raise RuntimeError("PRAGMA integrity_check failed after v3 -> v4 migration.")

            return MigrationReport(
                db_path=self.db_path,
                from_version=current_ver,
                to_version=self.V4_VERSION,
                backup_path=backup_path,
                applied_tables=self.PHASE14_RAG_TABLES,
                integrity_ok=True,
                already_applied=False,
            )
        except Exception as exc:
            if conn is not None:
                try:
                    conn.rollback()
                except sqlite3.Error:
                    pass
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
            rolled_back = self.rollback_to_backup(backup_path)
            raise MigrationError(
                f"Migration v{current_ver} -> v{self.V4_VERSION} failed and rolled back: {exc}",
                backup_path=backup_path,
                rolled_back=rolled_back,
            ) from exc

    def _existing_tables(self) -> Tuple[str, ...]:
        conn = sqlite3.connect(self.db_path, timeout=5.0)
        try:
            rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            return tuple(sorted(str(row[0]) for row in rows))
        finally:
            conn.close()

    def create_backup(self) -> str:
        """Crea un backup consistente previo a la migración y valida PRAGMA integrity_check."""
        if not os.path.exists(self.db_path):
            raise FileNotFoundError(f"SQLite database not found: {self.db_path}")
        os.makedirs(self.backup_dir, exist_ok=True)
        stamp = int(time.time() * 1_000_000)
        base_name = os.path.splitext(os.path.basename(self.db_path))[0]
        backup_path = os.path.join(
            self.backup_dir, f"{base_name}_premigration_v2_{stamp}_{uuid.uuid4().hex[:6]}.db"
        )

        src_conn = sqlite3.connect(self.db_path, timeout=10.0)
        try:
            src_conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            dst_conn = sqlite3.connect(backup_path, timeout=10.0)
            try:
                src_conn.backup(dst_conn)
            finally:
                dst_conn.close()
        finally:
            src_conn.close()

        if not self.verify_integrity(backup_path):
            raise RuntimeError(f"Pre-migration backup failed integrity_check: {backup_path}")
        return backup_path

    def rollback_to_backup(self, backup_path: str) -> bool:
        """Restaura determinísticamente la base SQLite desde un backup íntegro."""
        if not backup_path or not os.path.exists(backup_path):
            raise FileNotFoundError(f"Backup file not found: {backup_path}")
        if not self.verify_integrity(backup_path):
            raise ValueError(f"Backup file failed PRAGMA integrity_check: {backup_path}")

        tmp_target = f"{self.db_path}.rollback_{uuid.uuid4().hex}"
        src_conn = sqlite3.connect(backup_path, timeout=10.0)
        try:
            dst_conn = sqlite3.connect(tmp_target, timeout=10.0)
            try:
                src_conn.backup(dst_conn)
            finally:
                dst_conn.close()
        except Exception:
            if os.path.exists(tmp_target):
                try:
                    os.remove(tmp_target)
                except OSError:
                    pass
            raise
        finally:
            src_conn.close()

        for sidecar in (f"{self.db_path}-wal", f"{self.db_path}-shm"):
            if os.path.exists(sidecar):
                try:
                    os.remove(sidecar)
                except OSError:
                    pass

        os.replace(tmp_target, self.db_path)
        if not self.verify_integrity(self.db_path):
            raise RuntimeError(f"Rolled-back database failed integrity_check: {self.db_path}")
        return True

    def migrate(
        self,
        *,
        inject_failure_hook: Optional[Callable[[sqlite3.Connection], None]] = None,
    ) -> MigrationReport:
        """Ejecuta migración idempotente v1 -> v2 con backup previo, integrity_check y rollback."""
        if not os.path.exists(self.db_path):
            raise FileNotFoundError(f"SQLite database not found: {self.db_path}")

        from_version = self.get_current_version()
        existing = set(self._existing_tables())
        missing = tuple(t for t in self.PHASE12_TABLES if t not in existing)

        if from_version >= self.TARGET_VERSION and not missing:
            integrity_ok = self.verify_integrity(self.db_path)
            if not integrity_ok:
                raise MigrationError("Database failed PRAGMA integrity_check on v2 verification.")
            return MigrationReport(
                db_path=self.db_path,
                from_version=from_version,
                to_version=self.TARGET_VERSION,
                backup_path=None,
                applied_tables=(),
                integrity_ok=True,
                already_applied=True,
            )

        backup_path = self.create_backup()
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = sqlite3.connect(self.db_path, timeout=10.0)
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA secure_delete = ON")

            with conn:
                for _table_name, ddl in _V2_DDL_STATEMENTS:
                    conn.execute(ddl)
                for idx_ddl in _V2_INDEX_STATEMENTS:
                    conn.execute(idx_ddl)

                if inject_failure_hook is not None:
                    inject_failure_hook(conn)

                conn.execute(
                    """
                    INSERT OR REPLACE INTO memory_schema_migrations
                        (version, applied_at, checksum, status)
                    VALUES (?, ?, ?, ?)
                    """,
                    (self.TARGET_VERSION, time.time(), _V2_CHECKSUM, "APPLIED"),
                )
                conn.execute(f"PRAGMA user_version = {self.TARGET_VERSION}")

            conn.close()
            conn = None

            if not self.verify_integrity(self.db_path):
                raise RuntimeError("PRAGMA integrity_check failed after v1 -> v2 migration.")

            return MigrationReport(
                db_path=self.db_path,
                from_version=from_version,
                to_version=self.TARGET_VERSION,
                backup_path=backup_path,
                applied_tables=missing if missing else self.PHASE12_TABLES,
                integrity_ok=True,
                already_applied=False,
            )
        except Exception as exc:
            if conn is not None:
                try:
                    conn.rollback()
                except sqlite3.Error:
                    pass
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
            rolled_back = self.rollback_to_backup(backup_path)
            raise MigrationError(
                f"Migration v{from_version} -> v{self.TARGET_VERSION} failed and rolled back: {exc}",
                backup_path=backup_path,
                rolled_back=rolled_back,
            ) from exc
