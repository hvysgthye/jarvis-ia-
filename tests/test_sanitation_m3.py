"""
Sanitation tests for M3-A (metrics worker queue safety) and M3-B (runtime shutdown observability).
Repository Sanitation — Council Review.
"""
import sys
import os
import queue
import sqlite3
import tempfile
import threading
import time
import unittest


class TestM3AMetricsWorkerQueueSafety(unittest.TestCase):
    """M3-A: Every item dequeued by queue.get() must call task_done() exactly once,
    even when the INSERT fails. Prevents queue.join() deadlock."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test_metrics.db")

    def tearDown(self):
        self.tmp.cleanup()

    def _make_engine(self):
        import sys as _sys
        _sys.path.insert(0, "codigo")
        from jarvis.observability.metrics import SQLiteMetricsEngine
        return SQLiteMetricsEngine(db_path=self.db_path)

    def test_task_done_called_on_successful_insert(self):
        """Happy path: task_done() is called and queue.join() completes."""
        engine = self._make_engine()
        engine.record_metric("test.metric", 1.0, "ms")
        # join() must complete within 2 seconds
        completed = threading.Event()
        def do_join():
            engine._queue.join()
            completed.set()
        t = threading.Thread(target=do_join, daemon=True)
        t.start()
        t.join(timeout=2.0)
        self.assertTrue(completed.is_set(), "queue.join() blocked after successful INSERT")
        engine._shutdown()

    def test_task_done_called_on_failed_insert(self):
        """M3-A critical: task_done() must be called even when INSERT fails.
        Before the fix, queue.join() would block indefinitely."""
        engine = self._make_engine()
        # Corrupt the DB schema so INSERT fails
        conn = sqlite3.connect(self.db_path)
        conn.execute("DROP TABLE IF EXISTS system_metrics")
        conn.commit()
        conn.close()

        # Capture stderr to verify the error was logged
        import io
        old_stderr = sys.stderr
        sys.stderr = io.StringIO()

        engine.record_metric("bad.metric", 99.0, "count")

        # queue.join() must complete (not deadlock) within 3 seconds
        completed = threading.Event()
        def do_join():
            engine._queue.join()
            completed.set()
        t = threading.Thread(target=do_join, daemon=True)
        t.start()
        t.join(timeout=3.0)

        stderr_output = sys.stderr.getvalue()
        sys.stderr = old_stderr

        self.assertTrue(completed.is_set(),
            "DEADLOCK DETECTED: queue.join() blocked after INSERT failure (M3-A not fixed)")
        self.assertIn("SQLiteMetricsEngine", stderr_output,
            "Expected error report on stderr when INSERT fails")
        engine._shutdown()

    def test_worker_continues_after_single_failure(self):
        """Worker must continue processing after one failed item."""
        engine = self._make_engine()
        # First item: good
        engine.record_metric("good.metric", 1.0, "ms")
        time.sleep(0.3)  # let worker process it
        # Corrupt schema
        conn = sqlite3.connect(self.db_path)
        conn.execute("DROP TABLE IF EXISTS system_metrics")
        conn.commit()
        conn.close()
        # Second item: will fail INSERT
        engine.record_metric("bad.metric", 2.0, "ms")
        # Third item: also fails (schema still gone) — but worker must still call task_done
        engine.record_metric("bad.metric2", 3.0, "ms")

        completed = threading.Event()
        def do_join():
            engine._queue.join()
            completed.set()
        t = threading.Thread(target=do_join, daemon=True)
        t.start()
        t.join(timeout=4.0)
        self.assertTrue(completed.is_set(), "Worker stalled after sequential failures")
        engine._shutdown()

    def test_shutdown_completes_after_queue_drained(self):
        """shutdown() must complete even if queue had failed items."""
        engine = self._make_engine()
        engine.record_metric("shutdown.test", 1.0)
        engine._queue.join()  # drain first
        engine._shutdown()  # must not hang
        self.assertTrue(True)  # reached here = no deadlock


class TestM3BRuntimeShutdownObservability(unittest.TestCase):
    """M3-B: RuntimeEngine.shutdown() must reach STOPPED state even when
    CoreEngine.shutdown() raises. The exception must be logged (not silenced)."""

    def test_stopped_state_reached_when_core_engine_raises(self):
        """Fail-safe: STOPPED is reached regardless of CoreEngine.shutdown() failure."""
        import sys as _sys
        _sys.path.insert(0, "codigo")
        from jarvis.runtime.engine import RuntimeEngine
        from jarvis.runtime.contracts import RuntimeState
        from jarvis.bootstrap.container import DependencyContainer

        container = DependencyContainer()

        class BoomCoreEngine:
            def shutdown(self):
                raise RuntimeError("Simulated CoreEngine failure")
            def start(self):
                pass

        container.register_instance("CoreEngine", BoomCoreEngine())

        from jarvis.events import InMemoryEventStore
        from jarvis.events.event_bus import SystemEventBus
        store = InMemoryEventStore()
        bus = SystemEventBus(store=store)
        bus.start()
        container.register_instance("SystemEventBus", bus)

        runtime = RuntimeEngine(container=container, event_bus=bus)
        runtime._state = RuntimeState.RUNNING

        # Shutdown must not raise and must reach STOPPED
        try:
            runtime.shutdown()
        except Exception as e:
            self.fail(f"shutdown() raised unexpectedly: {e}")

        self.assertEqual(runtime._state, RuntimeState.STOPPED,
            "STOPPED state must be reached even when CoreEngine.shutdown() raises")
        bus.stop()

    def test_debug_log_emitted_when_core_engine_raises(self):
        """M3-B: Exception in CoreEngine.shutdown() must produce a debug log entry."""
        import sys as _sys
        _sys.path.insert(0, "codigo")
        import logging
        from jarvis.runtime.engine import RuntimeEngine
        from jarvis.runtime.contracts import RuntimeState
        from jarvis.bootstrap.container import DependencyContainer
        from jarvis.events import InMemoryEventStore
        from jarvis.events.event_bus import SystemEventBus

        class BoomCoreEngine:
            def shutdown(self):
                raise RuntimeError("Deliberate shutdown error")
            def start(self):
                pass

        container = DependencyContainer()
        store = InMemoryEventStore()
        bus = SystemEventBus(store=store)
        bus.start()
        container.register_instance("CoreEngine", BoomCoreEngine())
        container.register_instance("SystemEventBus", bus)

        log_records = []
        handler = logging.handlers_test_helper = type(
            "H", (logging.Handler,),
            {"emit": lambda self, r: log_records.append(r)}
        )()
        handler.setLevel(logging.DEBUG)
        runtime_logger = logging.getLogger("jarvis.runtime.engine")
        runtime_logger.addHandler(handler)
        runtime_logger.setLevel(logging.DEBUG)

        runtime = RuntimeEngine(container=container, event_bus=bus)
        runtime._state = RuntimeState.RUNNING
        runtime.shutdown()

        runtime_logger.removeHandler(handler)
        bus.stop()

        debug_msgs = [r.getMessage() for r in log_records if r.levelno == logging.DEBUG]
        self.assertTrue(
            any("CoreEngine.shutdown" in m or "non-critical" in m for m in debug_msgs),
            f"Expected debug log about CoreEngine.shutdown() failure. Got: {debug_msgs}"
        )


if __name__ == "__main__":
    unittest.main()
