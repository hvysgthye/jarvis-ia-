"""
Utilidades centralizadas de conexión SQLite para JARVIS IA (P1-1 / Fase 4+).

Garantías:
- `open_sqlite(db_path, timeout=15.0)` configura `PRAGMA busy_timeout = 15000` y `PRAGMA synchronous = NORMAL`.
- `PRAGMA journal_mode = WAL` se ejecuta ÚNICAMENTE cuando `enable_wal=True` (inicialización de esquema),
  nunca en cada lectura/escritura recurrente, evitando contención `SQLITE_BUSY` bajo carga concurrente.
- `try_vacuum_and_checkpoint(conn)` evita fallos `database is locked` cuando existen lectores activos,
  degradando a checkpoint WAL seguro sin abortar la operación.
"""

import logging
import os
import sqlite3
from typing import Optional

_logger = logging.getLogger(__name__)


def open_sqlite(
    db_path: str,
    *,
    timeout: float = 15.0,
    busy_timeout_ms: Optional[int] = None,
    isolation_level: Optional[str] = "",
    check_same_thread: bool = True,
    enable_wal: bool = False,
    synchronous: Optional[str] = "NORMAL",
    foreign_keys: bool = False,
    secure_delete: bool = False,
) -> sqlite3.Connection:
    """Abre una conexión SQLite endurecida con `busy_timeout` consistente y WAL solo en inicialización."""
    eff_timeout = max(0.1, float(timeout))
    eff_busy_ms = int(busy_timeout_ms) if busy_timeout_ms is not None else int(eff_timeout * 1000)

    if enable_wal and db_path and db_path != ":memory:" and not str(db_path).startswith("file:"):
        parent = os.path.dirname(os.path.abspath(db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)

    conn = sqlite3.connect(
        db_path,
        timeout=eff_timeout,
        isolation_level=isolation_level,
        check_same_thread=check_same_thread,
    )
    try:
        conn.execute(f"PRAGMA busy_timeout = {eff_busy_ms}")
        if enable_wal and db_path != ":memory:":
            conn.execute("PRAGMA journal_mode = WAL")
        if synchronous:
            conn.execute(f"PRAGMA synchronous = {synchronous}")
        if foreign_keys:
            conn.execute("PRAGMA foreign_keys = ON")
        if secure_delete:
            conn.execute("PRAGMA secure_delete = ON")
    except Exception:
        conn.close()
        raise
    return conn


def try_vacuum_and_checkpoint(
    conn: sqlite3.Connection,
    *,
    allow_vacuum: bool = True,
) -> bool:
    """
    Intenta compactación física `VACUUM` y `PRAGMA wal_checkpoint(TRUNCATE)` sin fallar
    por `database is locked` cuando hay lectores concurrentes activos.
    Retorna True si `VACUUM` se completó, False si se omitió o degradó por contención.
    """
    vacuum_ok = False
    if allow_vacuum:
        try:
            conn.execute("VACUUM")
            vacuum_ok = True
        except sqlite3.OperationalError as exc:
            _logger.warning(
                "Skipping blocking VACUUM under active SQLite contention (degrading to checkpoint): %s",
                exc,
            )
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except sqlite3.OperationalError as exc:
        _logger.warning("PRAGMA wal_checkpoint(TRUNCATE) deferred due to contention: %s", exc)
        try:
            conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
        except sqlite3.OperationalError as passive_exc:
            _logger.debug("PRAGMA wal_checkpoint(PASSIVE) skipped: %s", passive_exc)
    return vacuum_ok
