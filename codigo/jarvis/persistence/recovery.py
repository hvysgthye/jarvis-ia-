"""
Motor de Recuperación tras Fallos (RecoveryEngine).
Fase III — Programa D.
"""

from typing import Optional
from .snapshot import SnapshotEngine
from .contracts import SnapshotData


class RecoveryEngine:
    """Restaurador de estado para reanudar el Runtime o Misiones interrumpiéndose."""

    def __init__(self, snapshot_engine: SnapshotEngine):
        self._snapshot_engine = snapshot_engine

    def recover_latest_snapshot(self, snapshot_id: str) -> Optional[SnapshotData]:
        return self._snapshot_engine.get_snapshot(snapshot_id)
