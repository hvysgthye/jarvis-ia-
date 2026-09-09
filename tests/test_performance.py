"""
Pruebas Unitarias de Rendimiento Enterprise (codigo/performance/).
Fase III — Programa F.
"""

import sys
import unittest
import time
from pathlib import Path

# Añadir directorio 'codigo' al path
codigo_path = Path(__file__).resolve().parent.parent / "codigo"
if str(codigo_path) not in sys.path:
    sys.path.insert(0, str(codigo_path))

from jarvis.performance import (
    LazyLoader,
    MissionScheduler,
    ScheduledTask,
    ToolCache,
    PerformanceReport,
)


class TestEnterprisePerformance(unittest.TestCase):

    def test_01_mission_scheduler_priority_queue(self):
        scheduler = MissionScheduler()
        task_low = ScheduledTask(task_id="t_low", priority=1, timestamp=time.time())
        task_high = ScheduledTask(task_id="t_high", priority=10, timestamp=time.time())

        scheduler.enqueue_task(task_low)
        scheduler.enqueue_task(task_high)

        first_out = scheduler.dequeue_next_task()
        self.assertEqual(first_out.task_id, "t_high")

    def test_02_tool_cache_lru_and_ttl(self):
        cache = ToolCache(capacity=2, ttl_seconds=1.0)
        cache.put("query_1", "Resultado 1")
        cache.put("query_2", "Resultado 2")

        self.assertEqual(cache.get("query_1"), "Resultado 1")

        # Exceder capacidad para eviction LRU
        cache.put("query_3", "Resultado 3")
        self.assertIsNone(cache.get("query_2"))  # query_2 debió ser descartado

    def test_03_lazy_loader(self):
        loaded = []

        def heavy_factory():
            loaded.append(True)
            return "HeavyInstance"

        loader = LazyLoader(heavy_factory)
        self.assertFalse(loader.is_loaded)

        inst = loader.get_instance()
        self.assertEqual(inst, "HeavyInstance")
        self.assertTrue(loader.is_loaded)
        self.assertEqual(len(loaded), 1)

    def test_04_performance_report_dataclass(self):
        rep = PerformanceReport(
            report_id="rep_perf_01",
            mission_throughput_per_sec=120.0,
            average_latency_ms=15.2,
            cache_hit_ratio=0.85,
            cpu_usage_percent=12.4,
            memory_usage_mb=128.0,
            timestamp=time.time()
        )
        self.assertEqual(rep.report_id, "rep_perf_01")
        self.assertEqual(rep.cache_hit_ratio, 0.85)

    def test_05_cache_hit_ratio_metric(self):
        cache = ToolCache()
        cache.put("k1", "v1")
        cache.get("k1")  # Hit
        cache.get("k2")  # Miss
        self.assertEqual(cache.hit_ratio, 0.5)


if __name__ == "__main__":
    unittest.main()
