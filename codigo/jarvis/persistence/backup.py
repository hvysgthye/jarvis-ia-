"""
Gestor de Copias de Seguridad (BackupManager).
Fase III — Programa D.
"""

import os
import sqlite3
import time
import uuid
from typing import Dict, List, Optional
from .contracts import BackupMetadata, SnapshotData
from .snapshot import SnapshotEngine


class BackupManager:
    """Administrador de backups Full, Incrementales y SQLite Online (PRAGMA integrity_check + WAL)."""

    def __init__(
        self,
        snapshot_engine: Optional[SnapshotEngine] = None,
        db_path: Optional[str] = None,
        backup_dir: Optional[str] = None,
        max_backups: int = 7,
    ):
        self._snapshot_engine = snapshot_engine
        self._db_path = db_path
        self._backup_dir = backup_dir
        self._max_backups = max(1, int(max_backups))
        self._backups: Dict[str, BackupMetadata] = {}

    def create_backup(self, backup_type: str = "FULL", snapshot_ids: List[str] = None) -> BackupMetadata:
        b_id = f"bak_{uuid.uuid4().hex[:8]}"
        meta = BackupMetadata(
            backup_id=b_id,
            backup_type=backup_type,
            snapshots_included=snapshot_ids or [],
            timestamp=time.time()
        )
        self._backups[b_id] = meta
        return meta

    def get_backup(self, backup_id: str) -> Optional[BackupMetadata]:
        return self._backups.get(backup_id)

    @staticmethod
    def verify_sqlite_integrity(db_path: str) -> bool:
        """Verifica integridad física/lógica del archivo SQLite mediante PRAGMA integrity_check."""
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

    def backup_sqlite(
        self,
        source_db_path: Optional[str] = None,
        backup_dir: Optional[str] = None,
        max_backups: Optional[int] = None,
    ) -> str:
        """Ejecuta un respaldo online seguro (wal_checkpoint + sqlite3.backup) con retención acotada."""
        src_path = source_db_path or self._db_path
        dest_dir = backup_dir or self._backup_dir
        retention = max(1, int(max_backups if max_backups is not None else self._max_backups))

        if not src_path or not os.path.exists(src_path):
            raise FileNotFoundError(f"Source SQLite database not found: {src_path}")
        if not dest_dir:
            dest_dir = os.path.join(os.path.dirname(os.path.abspath(src_path)), "backups")
        os.makedirs(dest_dir, exist_ok=True)

        stamp = int(time.time() * 1_000_000)
        base_name = os.path.splitext(os.path.basename(src_path))[0]
        dest_path = os.path.join(dest_dir, f"{base_name}_backup_{stamp}_{uuid.uuid4().hex[:6]}.db")

        src_conn = sqlite3.connect(src_path, timeout=10.0)
        try:
            src_conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            dst_conn = sqlite3.connect(dest_path, timeout=10.0)
            try:
                src_conn.backup(dst_conn)
            finally:
                dst_conn.close()
        finally:
            src_conn.close()

        if not self.verify_sqlite_integrity(dest_path):
            raise RuntimeError(f"SQLite backup integrity verification failed: {dest_path}")

        self._prune_old_backups(dest_dir, base_name, retention)
        return dest_path

    def restore_sqlite(self, backup_file_path: str, target_db_path: str) -> None:
        """Restaura una base SQLite verificando integridad previa mediante sqlite3.backup()."""
        if not os.path.exists(backup_file_path):
            raise FileNotFoundError(f"Backup file not found: {backup_file_path}")
        if not self.verify_sqlite_integrity(backup_file_path):
            raise ValueError(f"Backup file failed PRAGMA integrity_check: {backup_file_path}")

        parent = os.path.dirname(os.path.abspath(target_db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)

        src_conn = sqlite3.connect(backup_file_path, timeout=10.0)
        try:
            dst_conn = sqlite3.connect(target_db_path, timeout=10.0)
            try:
                src_conn.backup(dst_conn)
            finally:
                dst_conn.close()
        finally:
            src_conn.close()

    @staticmethod
    def _prune_old_backups(backup_dir: str, base_name: str, max_backups: int) -> None:
        prefix = f"{base_name}_backup_"
        candidates: List[tuple] = []
        for entry in os.listdir(backup_dir):
            if entry.startswith(prefix) and entry.endswith(".db"):
                full_path = os.path.join(backup_dir, entry)
                if os.path.isfile(full_path):
                    candidates.append((os.stat(full_path).st_mtime_ns, entry, full_path))
        candidates.sort(key=lambda item: (item[0], item[1]))
        while len(candidates) > max_backups:
            _, _, oldest_path = candidates.pop(0)
            try:
                os.remove(oldest_path)
            except OSError:
                pass
