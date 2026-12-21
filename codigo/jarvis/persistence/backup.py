"""
Gestor de Copias de Seguridad Multi-DB Atómico (BackupManager).
Fase III — Programa D + Fase 4 (P1: Paquete Multi-DB SHA-256, Restore Vivo sin WinError 32
e integrity_ok cacheado en manifest.json).
"""

import hashlib
import json
import logging
import os
import shutil
import sqlite3
import tempfile
import threading
import time
import uuid
from typing import Any, Dict, List, Optional, Set, Tuple

from jarvis.memory.governance import MemoryGovernanceController
from .contracts import BackupMetadata
from .database_registry import DatabaseRegistry
from .snapshot import SnapshotEngine
from .sqlite_utils import open_sqlite

_logger = logging.getLogger(__name__)


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _is_forbidden_secret_key_path(path: str) -> bool:
    """Garantiza que jamás se empaquete JARVIS_SECRET_MASTER_KEY ni archivos .vault_key."""
    if not path:
        return True
    norm = os.path.normcase(os.path.abspath(path))
    base = os.path.basename(norm).lower()
    if base == ".vault_key" or base.endswith(".vault_key") or "master_key" in base or "master.key" in base:
        return True
    env_key_file = os.environ.get("JARVIS_SECRET_MASTER_KEY_FILE", "").strip()
    if env_key_file and os.path.normcase(os.path.abspath(env_key_file)) == norm:
        return True
    return False


class BackupManager:
    """Administrador de backups Full, SQLite Online y Bundles Multi-DB Verificados (SHA-256 + WAL)."""

    def __init__(
        self,
        snapshot_engine: Optional[SnapshotEngine] = None,
        db_path: Optional[str] = None,
        backup_dir: Optional[str] = None,
        max_backups: int = 7,
        extra_db_paths: Optional[Dict[str, str]] = None,
        vault_path: Optional[str] = None,
        tombstone_paths: Optional[List[str]] = None,
        database_registry: Optional[DatabaseRegistry] = None,
    ):
        self._snapshot_engine = snapshot_engine
        self._database_registry: Optional[DatabaseRegistry] = database_registry
        self._db_path = db_path or (database_registry.events if database_registry is not None else None)
        self._backup_dir = backup_dir
        self._max_backups = max(1, int(max_backups))
        merged_extra: Dict[str, str] = {}
        if database_registry is not None:
            merged_extra.update(database_registry.extra_dbs())
        if extra_db_paths:
            merged_extra.update(extra_db_paths)
        self._extra_db_paths: Dict[str, str] = merged_extra
        self._vault_path: Optional[str] = vault_path
        self._tombstone_paths: List[str] = list(tombstone_paths or [])
        self._backups: Dict[str, BackupMetadata] = {}
        self._integrity_cache: Dict[Tuple[str, int, int], bool] = {}
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._interval_seconds: float = 21600.0
        self._last_backup_at: Optional[float] = None
        self._last_backup_file: Optional[str] = None
        self._last_error: Optional[str] = None

    def create_backup(self, backup_type: str = "FULL", snapshot_ids: List[str] = None) -> BackupMetadata:
        b_id = f"bak_{uuid.uuid4().hex}"
        meta = BackupMetadata(
            backup_id=b_id,
            backup_type=backup_type,
            snapshots_included=snapshot_ids or [],
            timestamp=time.time(),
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
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = open_sqlite(db_path, timeout=15.0)
            row = conn.execute("PRAGMA integrity_check").fetchone()
            return bool(row and str(row[0]).lower() == "ok")
        except sqlite3.Error:
            return False
        finally:
            if conn is not None:
                conn.close()

    def _cached_integrity(self, full_path: str, st: os.stat_result) -> bool:
        key = (full_path, int(st.st_mtime_ns), int(st.st_size))
        with self._lock:
            cached = self._integrity_cache.get(key)
        if cached is not None:
            return cached
        ok = self.verify_sqlite_integrity(full_path)
        with self._lock:
            if len(self._integrity_cache) > 512:
                self._integrity_cache.clear()
            self._integrity_cache[key] = ok
        return ok

    def _resolve_backup_dir(self, backup_dir: Optional[str] = None, ref_db: Optional[str] = None) -> str:
        dest_dir = backup_dir or self._backup_dir
        if not dest_dir:
            anchor = ref_db or self._db_path
            if anchor:
                dest_dir = os.path.join(os.path.dirname(os.path.abspath(anchor)), "backups")
            else:
                dest_dir = os.path.abspath(os.path.join("data", "backups"))
        os.makedirs(dest_dir, exist_ok=True)
        return dest_dir

    @staticmethod
    def _online_copy_sqlite(src_path: str, dest_path: str) -> None:
        parent = os.path.dirname(os.path.abspath(dest_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        src_conn = open_sqlite(src_path, timeout=15.0)
        try:
            try:
                src_conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error:
                pass
            dst_conn = open_sqlite(dest_path, timeout=15.0)
            try:
                src_conn.backup(dst_conn)
            finally:
                dst_conn.close()
        finally:
            src_conn.close()

    @staticmethod
    def _live_restore_sqlite(backup_file_path: str, target_db_path: str) -> None:
        """
        Restaura en vivo sobre el archivo destino mediante `sqlite3.Connection.backup()` +
        `PRAGMA wal_checkpoint(TRUNCATE)` (evitando `WinError 32` en Windows e inodos huérfanos en Linux).
        Si el archivo destino está físicamente corrupto (no es SQLite válido), cae a reemplazo atómico seguro.
        """
        parent = os.path.dirname(os.path.abspath(target_db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        src_conn = open_sqlite(backup_file_path, timeout=15.0)
        try:
            try:
                dst_conn = open_sqlite(target_db_path, timeout=15.0)
                try:
                    src_conn.backup(dst_conn)
                    try:
                        dst_conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                    except sqlite3.Error:
                        pass
                    return
                finally:
                    dst_conn.close()
            except sqlite3.DatabaseError:
                # Destino físicamente corrupto (encabezado SQLite destruido): restaurar vía archivo temporal atómico
                tmp_target = f"{target_db_path}.restore_{uuid.uuid4().hex}"
                tmp_conn = sqlite3.connect(tmp_target, timeout=10.0)
                try:
                    src_conn.backup(tmp_conn)
                except Exception:
                    tmp_conn.close()
                    if os.path.exists(tmp_target):
                        try:
                            os.remove(tmp_target)
                        except OSError:
                            pass
                    raise
                else:
                    tmp_conn.close()
                for sidecar in (f"{target_db_path}-wal", f"{target_db_path}-shm"):
                    if os.path.exists(sidecar):
                        try:
                            os.remove(sidecar)
                        except OSError:
                            pass
                os.replace(tmp_target, target_db_path)
        finally:
            src_conn.close()

    def backup_sqlite(
        self,
        source_db_path: Optional[str] = None,
        backup_dir: Optional[str] = None,
        max_backups: Optional[int] = None,
    ) -> str:
        """Ejecuta un respaldo online seguro (wal_checkpoint + sqlite3.backup) con retención acotada."""
        src_path = source_db_path or self._db_path
        retention = max(1, int(max_backups if max_backups is not None else self._max_backups))

        if not src_path or not os.path.exists(src_path):
            raise FileNotFoundError(f"Source SQLite database not found: {src_path}")
        dest_dir = self._resolve_backup_dir(backup_dir, ref_db=src_path)

        stamp = int(time.time() * 1_000_000)
        base_name = os.path.splitext(os.path.basename(src_path))[0]
        dest_path = os.path.join(dest_dir, f"{base_name}_backup_{stamp}_{uuid.uuid4().hex[:6]}.db")

        self._online_copy_sqlite(src_path, dest_path)

        if not self.verify_sqlite_integrity(dest_path):
            raise RuntimeError(f"SQLite backup integrity verification failed: {dest_path}")

        try:
            st = os.stat(dest_path)
            with self._lock:
                self._integrity_cache[(dest_path, int(st.st_mtime_ns), int(st.st_size))] = True
        except OSError:
            pass

        self._prune_old_backups(dest_dir, base_name, retention)
        with self._lock:
            self._last_backup_at = time.time()
            self._last_backup_file = dest_path
            self._last_error = None
        return dest_path

    def restore_sqlite(
        self,
        backup_file_path: str,
        target_db_path: str,
        tombstone_journal_path: Optional[str] = None,
    ) -> None:
        """Restaura en vivo una base SQLite verificando integridad previa y re-aplicando tombstones (ADR-023)."""
        if not os.path.exists(backup_file_path):
            raise FileNotFoundError(f"Backup file not found: {backup_file_path}")
        if not self.verify_sqlite_integrity(backup_file_path):
            raise ValueError(f"Backup file failed PRAGMA integrity_check: {backup_file_path}")

        self._live_restore_sqlite(backup_file_path, target_db_path)

        governance = MemoryGovernanceController(
            db_path=target_db_path,
            tombstone_journal_path=tombstone_journal_path,
        )
        governance.replay_tombstones_post_restore()

    def _collect_bundle_sources(
        self,
        extra_db_paths: Optional[Dict[str, str]] = None,
        vault_path: Optional[str] = None,
        tombstone_paths: Optional[List[str]] = None,
    ) -> Tuple[Dict[str, str], List[str], Optional[str]]:
        db_map: Dict[str, str] = {}
        seen_realpaths: Set[str] = set()

        def _register_db(label: str, path: Optional[str]) -> None:
            if not path or not os.path.isfile(path) or _is_forbidden_secret_key_path(path):
                return
            norm_path = os.path.normpath(os.path.abspath(path))
            real_key = os.path.normcase(os.path.realpath(norm_path))
            if real_key in seen_realpaths:
                return
            seen_realpaths.add(real_key)
            db_map[str(label)] = norm_path

        if self._database_registry is not None:
            for label, path in self._database_registry.as_dict().items():
                _register_db(label, path)
        elif self._db_path:
            _register_db("jarvis", self._db_path)

        for label, path in {**self._extra_db_paths, **(extra_db_paths or {})}.items():
            _register_db(str(label), path)

        seen_tombs: set[str] = set()
        tomb_list: List[str] = []
        candidate_tombs = list(self._tombstone_paths) + list(tombstone_paths or [])
        for dbp in db_map.values():
            candidate_tombs.append(f"{dbp}.tombstones.jsonl")
        for tp in candidate_tombs:
            if tp and os.path.isfile(tp) and not _is_forbidden_secret_key_path(tp):
                ap = os.path.normpath(os.path.abspath(tp))
                if ap not in seen_tombs:
                    seen_tombs.add(ap)
                    tomb_list.append(ap)

        resolved_vault = vault_path or self._vault_path
        if resolved_vault and os.path.isfile(resolved_vault) and not _is_forbidden_secret_key_path(resolved_vault):
            resolved_vault = os.path.normpath(os.path.abspath(resolved_vault))
        else:
            resolved_vault = None

        return db_map, tomb_list, resolved_vault

    def create_multi_db_bundle(
        self,
        *,
        backup_dir: Optional[str] = None,
        max_backups: Optional[int] = None,
        extra_db_paths: Optional[Dict[str, str]] = None,
        vault_path: Optional[str] = None,
        tombstone_paths: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        Empaqueta en un bundle atómico verificado (`manifest.json` con SHA-256 + `PRAGMA integrity_check`)
        todas las bases SQLite activas (`jarvis.db`, `vector.db`, `telemetry.db`, `rag.db`, etc.),
        `.tombstones.jsonl` y `oauth_vault.json`, excluyendo siempre `JARVIS_SECRET_MASTER_KEY` / `.vault_key`.
        """
        db_map, tomb_list, resolved_vault = self._collect_bundle_sources(
            extra_db_paths=extra_db_paths,
            vault_path=vault_path,
            tombstone_paths=tombstone_paths,
        )
        if not db_map:
            raise FileNotFoundError("No active SQLite databases found for multi-DB backup bundle.")

        dest_dir = self._resolve_backup_dir(backup_dir)
        retention = max(1, int(max_backups if max_backups is not None else self._max_backups))
        stamp = int(time.time() * 1_000_000)
        bundle_id = f"jarvis_bundle_{stamp}_{uuid.uuid4().hex}"
        tmp_dir = os.path.join(dest_dir, f".{bundle_id}.staging")
        final_dir = os.path.join(dest_dir, bundle_id)
        os.makedirs(tmp_dir, exist_ok=True)

        manifest_files: List[Dict[str, Any]] = []
        try:
            for label, src_db in sorted(db_map.items()):
                fname = f"{label}__{os.path.basename(src_db)}"
                dst_db = os.path.join(tmp_dir, fname)
                self._online_copy_sqlite(src_db, dst_db)
                if not self.verify_sqlite_integrity(dst_db):
                    raise RuntimeError(f"PRAGMA integrity_check failed for '{label}' ({src_db})")
                manifest_files.append(
                    {
                        "name": fname,
                        "label": label,
                        "kind": "sqlite_db",
                        "original_path": src_db,
                        "sha256": _sha256_file(dst_db),
                        "size_bytes": int(os.path.getsize(dst_db)),
                        "integrity_ok": True,
                    }
                )

            for idx, src_tomb in enumerate(tomb_list):
                fname = f"tombstones_{idx}__{os.path.basename(src_tomb)}"
                dst_tomb = os.path.join(tmp_dir, fname)
                shutil.copy2(src_tomb, dst_tomb)
                manifest_files.append(
                    {
                        "name": fname,
                        "label": f"tombstones_{idx}",
                        "kind": "tombstones",
                        "original_path": src_tomb,
                        "sha256": _sha256_file(dst_tomb),
                        "size_bytes": int(os.path.getsize(dst_tomb)),
                        "integrity_ok": True,
                    }
                )

            if resolved_vault is not None:
                fname = f"vault__{os.path.basename(resolved_vault)}"
                dst_vault = os.path.join(tmp_dir, fname)
                shutil.copy2(resolved_vault, dst_vault)
                manifest_files.append(
                    {
                        "name": fname,
                        "label": "oauth_vault",
                        "kind": "oauth_vault",
                        "original_path": resolved_vault,
                        "sha256": _sha256_file(dst_vault),
                        "size_bytes": int(os.path.getsize(dst_vault)),
                        "integrity_ok": True,
                    }
                )

            manifest: Dict[str, Any] = {
                "bundle_id": bundle_id,
                "created_at": time.time(),
                "integrity_ok": True,
                "files": manifest_files,
            }
            manifest_path = os.path.join(tmp_dir, "manifest.json")
            with open(manifest_path, "w", encoding="utf-8") as fh:
                json.dump(manifest, fh, indent=2, sort_keys=True)
            os.replace(tmp_dir, final_dir)
        except Exception:
            shutil.rmtree(tmp_dir, ignore_errors=True)
            raise

        self._prune_old_bundles(dest_dir, retention)
        with self._lock:
            self._last_backup_at = float(manifest["created_at"])
            self._last_backup_file = final_dir
            self._last_error = None
        return {**manifest, "path": final_dir}

    def _registered_restore_targets(self) -> Set[str]:
        """Conjunto canónico (realpath + normcase) de todas las rutas registradas en este BackupManager."""
        allowed: Set[str] = set()
        db_paths: List[str] = []
        if self._database_registry is not None:
            for p in self._database_registry.as_dict().values():
                if p:
                    db_paths.append(p)
        if self._db_path:
            db_paths.append(self._db_path)
        for p in self._extra_db_paths.values():
            if p:
                db_paths.append(p)
        for dbp in db_paths:
            real_db = os.path.realpath(os.path.abspath(dbp))
            allowed.add(os.path.normcase(real_db))
            allowed.add(os.path.normcase(os.path.realpath(os.path.abspath(f"{real_db}.tombstones.jsonl"))))
        for tp in self._tombstone_paths:
            if tp:
                allowed.add(os.path.normcase(os.path.realpath(os.path.abspath(tp))))
        if self._vault_path:
            allowed.add(os.path.normcase(os.path.realpath(os.path.abspath(self._vault_path))))
        return allowed

    def restore_bundle(
        self,
        bundle_path: str,
        *,
        target_overrides: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """
        Verifica fail-closed todos los SHA-256, rutas registradas e integridad SQLite de un bundle multi-DB
        antes de restaurar; toma un respaldo temporal de rollback antes de Fase 2 para revertir
        automáticamente ante fallo parcial, y restaura en vivo mediante `sqlite3.Connection.backup()`.
        """
        if not bundle_path or not os.path.isdir(bundle_path):
            raise FileNotFoundError(f"Backup bundle directory not found: {bundle_path}")
        manifest_path = os.path.join(bundle_path, "manifest.json")
        if not os.path.isfile(manifest_path):
            raise ValueError(f"Missing manifest.json in backup bundle: {bundle_path}")

        with open(manifest_path, "r", encoding="utf-8") as fh:
            manifest = json.load(fh)
        files = manifest.get("files")
        if not isinstance(files, list) or not files:
            raise ValueError("Invalid or empty backup bundle manifest.")

        overrides = dict(target_overrides or {})
        registered_targets = self._registered_restore_targets()
        verified_entries: List[Tuple[Dict[str, Any], str, str]] = []

        # Fase 1: Verificación fail-closed completa (SHA-256, integridad y allowlist de destinos)
        for entry in files:
            fname = str(entry.get("name") or "")
            if not fname or "/" in fname or "\\" in fname or ".." in fname:
                raise ValueError(f"Invalid filename in bundle manifest: {fname!r}")
            src_file = os.path.join(bundle_path, fname)
            if not os.path.isfile(src_file):
                raise FileNotFoundError(f"Bundle file missing: {src_file}")
            expected_sha = str(entry.get("sha256") or "")
            actual_sha = _sha256_file(src_file)
            if not expected_sha or actual_sha != expected_sha:
                raise ValueError(
                    f"SHA-256 mismatch in backup bundle for '{fname}': expected={expected_sha}, actual={actual_sha}"
                )
            kind = str(entry.get("kind") or "")
            if kind == "sqlite_db" and not self.verify_sqlite_integrity(src_file):
                raise ValueError(f"SQLite integrity check failed for bundle file '{fname}'")

            label = str(entry.get("label") or "")
            used_override = (label in overrides) or (fname in overrides)
            raw_target = overrides.get(label) or overrides.get(fname) or str(entry.get("original_path") or "")
            if not raw_target or _is_forbidden_secret_key_path(raw_target):
                raise ValueError(f"Invalid restore target for '{fname}': {raw_target!r}")
            real_target = os.path.realpath(os.path.abspath(raw_target))
            if _is_forbidden_secret_key_path(real_target):
                raise ValueError(f"Forbidden restore target for '{fname}': {real_target!r}")
            if not used_override:
                if not registered_targets or os.path.normcase(real_target) not in registered_targets:
                    raise ValueError(
                        f"Unregistered restore target rejected for '{fname}': {raw_target!r}"
                    )
            verified_entries.append((entry, src_file, real_target))

        # Pre-Fase 2: Crear respaldo temporal de rollback de todos los destinos vivos
        rollback_dir = tempfile.mkdtemp(prefix="jarvis_restore_rollback_")
        rollback_items: List[Tuple[str, str, Optional[str]]] = []
        try:
            for idx, (entry, _src_file, target_path) in enumerate(verified_entries):
                kind = str(entry.get("kind") or "")
                if os.path.isfile(target_path):
                    snap_path = os.path.join(rollback_dir, f"rollback_{idx}_{os.path.basename(target_path)}")
                    if kind == "sqlite_db":
                        try:
                            self._online_copy_sqlite(target_path, snap_path)
                        except sqlite3.Error:
                            shutil.copy2(target_path, snap_path)
                    else:
                        shutil.copy2(target_path, snap_path)
                    rollback_items.append((kind, target_path, snap_path))
                else:
                    rollback_items.append((kind, target_path, None))

            # Fase 2: Restaurar tombstones y oauth_vault primero, luego SQLite en vivo + replay tombstones
            restored_tombstones: Dict[str, str] = {}
            restored_files: List[Dict[str, Any]] = []

            try:
                for entry, src_file, target_path in verified_entries:
                    kind = str(entry.get("kind") or "")
                    if kind in ("tombstones", "oauth_vault"):
                        parent = os.path.dirname(os.path.abspath(target_path))
                        if parent:
                            os.makedirs(parent, exist_ok=True)
                        tmp_copy = f"{target_path}.tmp_{uuid.uuid4().hex}"
                        shutil.copy2(src_file, tmp_copy)
                        os.replace(tmp_copy, target_path)
                        if kind == "tombstones":
                            restored_tombstones[os.path.normcase(target_path)] = target_path
                        restored_files.append({"label": entry.get("label"), "kind": kind, "target": target_path})

                for entry, src_file, target_path in verified_entries:
                    if str(entry.get("kind") or "") != "sqlite_db":
                        continue
                    self._live_restore_sqlite(src_file, target_path)
                    expected_tomb_key = os.path.normcase(
                        os.path.realpath(os.path.abspath(f"{target_path}.tombstones.jsonl"))
                    )
                    tomb_path = restored_tombstones.get(expected_tomb_key)
                    if tomb_path is None and os.path.isfile(f"{target_path}.tombstones.jsonl"):
                        tomb_path = f"{target_path}.tombstones.jsonl"
                    if tomb_path:
                        gov = MemoryGovernanceController(db_path=target_path, tombstone_journal_path=tomb_path)
                        gov.replay_tombstones_post_restore()
                    restored_files.append({"label": entry.get("label"), "kind": "sqlite_db", "target": target_path})
            except Exception as restore_exc:
                _logger.error("Partial restore failure in bundle '%s'; rolling back: %s", bundle_path, restore_exc)
                for rb_kind, rb_target, rb_snap in reversed(rollback_items):
                    try:
                        if rb_snap is not None and os.path.isfile(rb_snap):
                            if rb_kind == "sqlite_db":
                                self._live_restore_sqlite(rb_snap, rb_target)
                            else:
                                tmp_rb = f"{rb_target}.rb_{uuid.uuid4().hex}"
                                shutil.copy2(rb_snap, tmp_rb)
                                os.replace(tmp_rb, rb_target)
                        elif rb_snap is None and os.path.isfile(rb_target):
                            os.remove(rb_target)
                    except Exception as rb_exc:  # noqa: BLE001
                        _logger.error("Rollback step failed for '%s': %s", rb_target, rb_exc)
                raise

            return {
                "bundle_id": manifest.get("bundle_id"),
                "restored_count": len(restored_files),
                "restored_files": restored_files,
                "integrity_ok": True,
            }
        finally:
            shutil.rmtree(rollback_dir, ignore_errors=True)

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

    @staticmethod
    def _prune_old_bundles(backup_dir: str, max_backups: int) -> None:
        candidates: List[tuple] = []
        for entry in os.listdir(backup_dir):
            if entry.startswith("jarvis_bundle_"):
                full_path = os.path.join(backup_dir, entry)
                if os.path.isdir(full_path):
                    candidates.append((os.stat(full_path).st_mtime_ns, entry, full_path))
        candidates.sort(key=lambda item: (item[0], item[1]))
        while len(candidates) > max_backups:
            _, _, oldest_path = candidates.pop(0)
            shutil.rmtree(oldest_path, ignore_errors=True)

    def list_sqlite_backups(self, backup_dir: Optional[str] = None) -> List[Dict[str, Any]]:
        """Lista respaldos SQLite y bundles multi-DB usando `integrity_ok` cacheado (sin re-escanear en cada GET)."""
        target_dir = backup_dir or self._backup_dir
        if not target_dir and self._db_path:
            target_dir = os.path.join(os.path.dirname(os.path.abspath(self._db_path)), "backups")
        if not target_dir or not os.path.isdir(target_dir):
            return []

        results: List[Tuple[int, str, Dict[str, Any]]] = []
        for entry in os.listdir(target_dir):
            full_path = os.path.join(target_dir, entry)
            if entry.endswith(".db") and os.path.isfile(full_path):
                try:
                    st = os.stat(full_path)
                except OSError:
                    continue
                results.append(
                    (
                        int(st.st_mtime_ns),
                        entry,
                        {
                            "filename": entry,
                            "path": full_path,
                            "kind": "sqlite_single",
                            "size_bytes": int(st.st_size),
                            "created_at": float(st.st_mtime),
                            "integrity_ok": self._cached_integrity(full_path, st),
                        },
                    )
                )
            elif entry.startswith("jarvis_bundle_") and os.path.isdir(full_path):
                manifest_path = os.path.join(full_path, "manifest.json")
                if not os.path.isfile(manifest_path):
                    continue
                try:
                    st = os.stat(manifest_path)
                    with open(manifest_path, "r", encoding="utf-8") as fh:
                        manifest = json.load(fh)
                    files = manifest.get("files") or []
                    total_size = sum(int(f.get("size_bytes", 0)) for f in files if isinstance(f, dict))
                except (OSError, ValueError):
                    continue
                results.append(
                    (
                        int(st.st_mtime_ns),
                        entry,
                        {
                            "filename": entry,
                            "bundle_id": str(manifest.get("bundle_id") or entry),
                            "path": full_path,
                            "kind": "multi_db_bundle",
                            "file_count": len(files),
                            "size_bytes": total_size,
                            "created_at": float(manifest.get("created_at") or st.st_mtime),
                            "integrity_ok": bool(manifest.get("integrity_ok", False)),
                        },
                    )
                )

        results.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return [item[2] for item in results]

    def start_periodic_backups(self, interval_seconds: float = 21600.0) -> None:
        """Inicia de forma idempotente el hilo daemon de backups periódicos SQLite."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._interval_seconds = max(0.05, float(interval_seconds))
            self._stop_event.clear()

            def _loop() -> None:
                while not self._stop_event.wait(self._interval_seconds):
                    try:
                        if self._extra_db_paths or self._vault_path:
                            self.create_multi_db_bundle()
                        else:
                            self.backup_sqlite()
                    except Exception as exc:  # noqa: BLE001
                        with self._lock:
                            self._last_error = str(exc)

            self._thread = threading.Thread(
                target=_loop,
                name="jarvis-sqlite-backup-scheduler",
                daemon=True,
            )
            self._thread.start()

    def stop_periodic_backups(self) -> None:
        """Detiene el programador periódico de respaldos y espera su cierre limpio."""
        self._stop_event.set()
        with self._lock:
            thread = self._thread
            self._thread = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)

    def close(self) -> None:
        """Cierra recursos del gestor de respaldos deteniendo el hilo periódico."""
        self.stop_periodic_backups()

    def get_scheduler_status(self) -> Dict[str, Any]:
        """Retorna el estado actual del programador periódico de respaldos."""
        with self._lock:
            running = bool(self._thread is not None and self._thread.is_alive())
            return {
                "running": running,
                "interval_seconds": self._interval_seconds,
                "last_backup_at": self._last_backup_at,
                "last_backup_file": self._last_backup_file,
                "last_error": self._last_error,
                "db_path": self._db_path,
            }
