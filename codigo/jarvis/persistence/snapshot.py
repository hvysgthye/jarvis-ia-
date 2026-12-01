"""
Motor de Snapshots del Sistema (SnapshotEngine).
Fase III — Programa D.
"""

import time
import uuid
from typing import Any, Dict, List, Optional
from .contracts import SchemaVersion, SnapshotData


class SnapshotEngine:
    """Generador y gestor de snapshots del estado del Runtime."""

    def __init__(self):
        self._snapshots: Dict[str, SnapshotData] = {}

    def create_snapshot(self, runtime_id: str, state_name: str, payload: Dict[str, Any]) -> SnapshotData:
        snap_id = f"snap_{uuid.uuid4().hex[:8]}"
        snap = SnapshotData(
            snapshot_id=snap_id,
            runtime_id=runtime_id,
            state_name=state_name,
            payload=payload,
            timestamp=time.time()
        )
        self._snapshots[snap_id] = snap
        return snap

    def get_snapshot(self, snapshot_id: str) -> Optional[SnapshotData]:
        return self._snapshots.get(snapshot_id)

    def get_latest_snapshot_by_runtime(self, runtime_id: str) -> Optional[SnapshotData]:
        matches = [snap for snap in self._snapshots.values() if snap.runtime_id == runtime_id]
        if not matches:
            return None
        return max(matches, key=lambda snap: snap.timestamp)
