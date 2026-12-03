"""
Persistent Event Store for ARB-11-A.

Implements durable storage for SystemEvents using SQLite.
"""

import json
import os
import sqlite3
import threading
from collections.abc import Mapping
from typing import Any, List, Optional, Sequence, Tuple
from .contracts import SystemEvent
from .event_store import EventStore
from .exceptions import WorkspaceAccessDeniedException, EventStorageException
from .workspace_registry import WorkspaceRegistry


def _normalize_payload(obj: Any) -> Any:
    """Convierte recursivamente MappingProxyType, tuple, set y frozenset a tipos JSON nativos."""
    if isinstance(obj, Mapping):
        return {str(k): _normalize_payload(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set, frozenset)):
        return [_normalize_payload(item) for item in obj]
    if isinstance(obj, (str, int, float, bool)) or obj is None:
        return obj
    return str(obj)

class PersistentEventStore(EventStore):
    def __init__(self, db_path: str = "events.db"):
        self.db_path = db_path
        self._local = threading.local()
        self._lock = threading.RLock()
        self._connections: List[sqlite3.Connection] = []
        self._closed = False
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        with self._lock:
            if self._closed:
                raise EventStorageException("PersistentEventStore is closed.")
            if not hasattr(self._local, "conn"):
                # WAL mode allows better concurrency; track all thread connections for deterministic close()
                conn = sqlite3.connect(self.db_path, isolation_level=None, check_same_thread=False)
                conn.execute("PRAGMA journal_mode=WAL")
                self._local.conn = conn
                self._connections.append(conn)
            return self._local.conn

    def _init_db(self):
        if self.db_path and self.db_path != ":memory:" and not str(self.db_path).startswith("file:"):
            parent = os.path.dirname(os.path.abspath(self.db_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS system_events (
                    event_id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL,
                    causation_id TEXT,
                    correlation_id TEXT NOT NULL,
                    aggregate_id TEXT NOT NULL,
                    aggregate_type TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    timestamp REAL NOT NULL,
                    payload TEXT NOT NULL,
                    metadata TEXT NOT NULL,
                    version TEXT NOT NULL
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_workspace ON system_events(workspace_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_type_workspace ON system_events(event_type, workspace_id)")
            conn.commit()
        except sqlite3.Error as e:
            raise EventStorageException(f"Failed to initialize persistent store: {e}")
        finally:
            conn.close()

    def _validate_workspace(self, workspace_id: Optional[str]) -> None:
        if workspace_id is None:
            raise WorkspaceAccessDeniedException("WORKSPACE MISSING: Contexto de aislamiento no proveido.")
        if not isinstance(workspace_id, str):
            raise WorkspaceAccessDeniedException("WORKSPACE INVALID: El tipo de workspace_id debe ser str.")
        if not workspace_id.strip():
            raise WorkspaceAccessDeniedException("WORKSPACE INVALID: Contexto vacio prohibido.")
        if not WorkspaceRegistry.is_authorized(workspace_id):
            raise WorkspaceAccessDeniedException(f"WORKSPACE ACCESS DENIED: '{workspace_id}' no esta en la whitelist.")

    def append(self, event: SystemEvent) -> None:
        self._validate_workspace(event.workspace_id)
        with self._lock:
            conn = self._get_conn()
            try:
                conn.execute(
                    "INSERT INTO system_events (event_id, workspace_id, causation_id, correlation_id, aggregate_id, aggregate_type, event_type, timestamp, payload, metadata, version) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        event.event_id,
                        event.workspace_id,
                        event.causation_id,
                        event.correlation_id,
                        event.aggregate_id,
                        event.aggregate_type,
                        event.event_type,
                        event.timestamp,
                        json.dumps(_normalize_payload(event.payload)) if event.payload else "{}",
                        json.dumps(_normalize_payload(event.metadata)) if event.metadata else "{}",
                        event.version,
                    ),
                )
            except sqlite3.IntegrityError:
                from .exceptions import EventAlreadyExistsException
                raise EventAlreadyExistsException(f"El evento {event.event_id} ya existe en el repositorio persistente.")
            except sqlite3.Error as e:
                raise EventStorageException(f"Failed to append event: {e}")

    def persist_security_alert(self, event: SystemEvent) -> None:
        if event.event_type != 'SecurityAlert':
            raise ValueError('Only SecurityAlert events are allowed via this bypass.')
        with self._lock:
            conn = self._get_conn()
            try:
                conn.execute(
                    "INSERT INTO system_events (event_id, workspace_id, causation_id, correlation_id, aggregate_id, aggregate_type, event_type, timestamp, payload, metadata, version) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        event.event_id,
                        event.workspace_id,
                        event.causation_id,
                        event.correlation_id,
                        event.aggregate_id,
                        event.aggregate_type,
                        event.event_type,
                        event.timestamp,
                        json.dumps(_normalize_payload(event.payload)) if event.payload else "{}",
                        json.dumps(_normalize_payload(event.metadata)) if event.metadata else "{}",
                        event.version,
                    ),
                )
            except sqlite3.IntegrityError:
                from .exceptions import EventAlreadyExistsException
                raise EventAlreadyExistsException(f"El evento {event.event_id} ya existe en el repositorio persistente.")
            except sqlite3.Error as e:
                raise EventStorageException(f"Failed to append security alert: {e}")

    def _row_to_event(self, row) -> SystemEvent:
        event_id, workspace_id, causation_id, correlation_id, aggregate_id, aggregate_type, event_type, timestamp, payload, metadata, version = row
        try:
            parsed_payload = json.loads(payload)
            parsed_metadata = json.loads(metadata)
        except json.JSONDecodeError:
            raise EventStorageException(f"Corrupted payload for event {event_id}")
            
        return SystemEvent(
            event_id=event_id,
            workspace_id=workspace_id,
            causation_id=causation_id,
            correlation_id=correlation_id,
            aggregate_id=aggregate_id,
            aggregate_type=aggregate_type,
            event_type=event_type,
            timestamp=timestamp,
            payload=parsed_payload,
            metadata=parsed_metadata,
            version=version
        )

    def get(self, event_id: str, workspace_id: Optional[str] = None) -> Optional[SystemEvent]:
        self._validate_workspace(workspace_id)
        with self._lock:
            conn = self._get_conn()
            try:
                cursor = conn.execute("SELECT * FROM system_events WHERE event_id = ? AND workspace_id = ?", (event_id, workspace_id))
                row = cursor.fetchone()
                if row:
                    return self._row_to_event(row)
            except sqlite3.Error as e:
                raise EventStorageException(f"Failed to get event: {e}")
            return None

    def list(self, workspace_id: Optional[str] = None) -> List[SystemEvent]:
        self._validate_workspace(workspace_id)
        with self._lock:
            conn = self._get_conn()
            try:
                cursor = conn.execute("SELECT * FROM system_events WHERE workspace_id = ? ORDER BY timestamp ASC", (workspace_id,))
                return [self._row_to_event(row) for row in cursor.fetchall()]
            except sqlite3.Error as e:
                raise EventStorageException(f"Failed to list events: {e}")

    def query(self, event_type: str, workspace_id: Optional[str] = None) -> List[SystemEvent]:
        self._validate_workspace(workspace_id)
        with self._lock:
            conn = self._get_conn()
            try:
                cursor = conn.execute("SELECT * FROM system_events WHERE event_type = ? AND workspace_id = ? ORDER BY timestamp ASC", (event_type, workspace_id))
                return [self._row_to_event(row) for row in cursor.fetchall()]
            except sqlite3.Error as e:
                raise EventStorageException(f"Failed to query events: {e}")

    def check_correlation_exists(self, correlation_id: str) -> bool:
        with self._lock:
            conn = self._get_conn()
            cursor = conn.cursor()
            cursor.execute("SELECT 1 FROM system_events WHERE correlation_id = ? LIMIT 1", (correlation_id,))
            return cursor.fetchone() is not None

    def get_events_by_correlation(self, correlation_id: str, workspace_id: str) -> List[SystemEvent]:
        self._validate_workspace(workspace_id)
        with self._lock:
            conn = self._get_conn()
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM system_events WHERE workspace_id = ? AND correlation_id = ? ORDER BY timestamp ASC", (workspace_id, correlation_id))
            return [self._row_to_event(r) for r in cursor.fetchall()]

    def get_events_after_rowid(
        self,
        last_rowid: int,
        workspace_id: Optional[str] = None,
        event_types: Optional[Sequence[str]] = None,
    ) -> List[Tuple[int, SystemEvent]]:
        """ARB-19 Gate 2: Recupera pares (rowid, SystemEvent) posteriores a last_rowid en orden estricto."""
        if workspace_id is not None:
            self._validate_workspace(workspace_id)

        query = (
            "SELECT rowid, event_id, workspace_id, causation_id, correlation_id, "
            "aggregate_id, aggregate_type, event_type, timestamp, payload, metadata, version "
            "FROM system_events WHERE rowid > ?"
        )
        params: List[Any] = [int(last_rowid)]

        if workspace_id is not None:
            query += " AND workspace_id = ?"
            params.append(workspace_id)

        if event_types:
            types_list = [str(t) for t in event_types if t]
            if types_list:
                placeholders = ",".join("?" for _ in types_list)
                query += f" AND event_type IN ({placeholders})"
                params.extend(types_list)

        query += " ORDER BY rowid ASC"

        with self._lock:
            conn = self._get_conn()
            try:
                rows = conn.execute(query, tuple(params)).fetchall()
            except sqlite3.Error as e:
                raise EventStorageException(f"Failed to replay events after rowid {last_rowid}: {e}")

        results: List[Tuple[int, SystemEvent]] = []
        for row in rows:
            rowid = int(row[0])
            evt = self._row_to_event(row[1:])
            results.append((rowid, evt))
        return results

    def get_events_after(
        self,
        last_rowid: int,
        event_types: Optional[Sequence[str]] = None,
        workspace_id: Optional[str] = None,
    ) -> List[Tuple[int, SystemEvent]]:
        """Alias compatible con CognitiveMemoryEngine.replay_from_store()."""
        return self.get_events_after_rowid(
            last_rowid=last_rowid,
            workspace_id=workspace_id,
            event_types=event_types,
        )

    def close(self):
        with self._lock:
            self._closed = True
            for conn in self._connections:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
            self._connections.clear()
            if hasattr(self._local, "conn"):
                delattr(self._local, "conn")
