"""
Programador Orientado a Rendimiento (MissionScheduler).
Fase III — Programa F.
"""

import time
import heapq
from typing import List, Optional
from .contracts import ScheduledTask


class MissionScheduler:
    """Programador de tareas con colas de prioridad y despacho equitativo (Fair Scheduling)."""

    def __init__(self):
        self._heap: List[tuple] = []  # (-priority, timestamp, task)

    def enqueue_task(self, task: ScheduledTask) -> None:
        heapq.heappush(self._heap, (-task.priority, task.timestamp, task))

    def dequeue_next_task(self) -> Optional[ScheduledTask]:
        if not self._heap:
            return None
        _, _, task = heapq.heappop(self._heap)
        return task

    def queue_size(self) -> int:
        return len(self._heap)
