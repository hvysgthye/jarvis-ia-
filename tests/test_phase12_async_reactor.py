import unittest
import time
import uuid
import threading
from jarvis.events.contracts import SystemEvent
from jarvis.events.subscribers import EventSubscriber, SubscriberPool
from jarvis.events.event_bus import SystemEventBus, EventBusBackpressureException

class SlowIOSubscriber(EventSubscriber):
    def __init__(self, delay=2.0):
        self.delay = delay
        self.handled = []
        self._lock = threading.Lock()
        
    @property
    def pool_type(self) -> SubscriberPool:
        return SubscriberPool.IO_BOUND
        
    def handle_event(self, event: SystemEvent) -> None:
        time.sleep(self.delay)
        with self._lock:
            self.handled.append(event)
            
class FastSubscriber(EventSubscriber):
    def __init__(self):
        self.handled = []
        self._lock = threading.Lock()
        
    @property
    def pool_type(self) -> SubscriberPool:
        return SubscriberPool.FAST
        
    def handle_event(self, event: SystemEvent) -> None:
        with self._lock:
            self.handled.append(event)

class LineageCheckingSubscriber(EventSubscriber):
    def __init__(self):
        self.handled = []
        
    @property
    def pool_type(self) -> SubscriberPool:
        return SubscriberPool.CPU_BOUND
        
    def handle_event(self, event: SystemEvent) -> None:
        # Check lineage
        self.handled.append((event.workspace_id, event.correlation_id, event.causation_id))

class TestPhase12AsyncReactor(unittest.TestCase):
    def setUp(self):
        self.bus = SystemEventBus(num_partitions=2)
        self.bus.start()
        
    def tearDown(self):
        self.bus.stop()
        
    def _create_event(self, ws, event_type="Test"):
        return SystemEvent(
            event_id=f"evt_{uuid.uuid4().hex[:8]}",
            timestamp=time.time(),
            correlation_id="corr",
            causation_id="cause",
            aggregate_id="agg",
            aggregate_type="Test",
            event_type=event_type,
            payload={},
            metadata={},
            workspace_id=ws
        )

    def test_f12_a_slow_subscriber_isolation(self):
        """F12-A: Un subscriber IO_BOUND lento no bloquea el procesamiento FAST elegible."""
        slow = SlowIOSubscriber(delay=0.5)
        fast = FastSubscriber()
        self.bus.subscribe("SlowEvt", slow)
        self.bus.subscribe("FastEvt", fast)
        
        ws = "ws_test_a"
        evt1 = self._create_event(ws, "SlowEvt")
        evt2 = self._create_event(ws, "FastEvt")
        
        t0 = time.time()
        self.bus.publish(evt1)
        self.bus.publish(evt2)
        
        # Wait a little bit for FAST to process
        time.sleep(0.15)
        
        self.assertEqual(len(fast.handled), 1)
        self.assertEqual(len(slow.handled), 0) # Still sleeping
        
        dt = time.time() - t0
        self.assertLess(dt, 0.45, "Publishing and FAST execution should not wait for IO_BOUND.")
        
    def test_f12_b_bounded_pool_saturation(self):
        """F12-B: Saturar el pool produce backpressure explicito."""
        # Force a tiny queue for the test
        self.bus.max_io_queue_size = 1
        self.bus._io_queues[0].maxsize = 1
        self.bus._io_queues[1].maxsize = 1
        
        slow = SlowIOSubscriber(delay=0.35)
        self.bus.subscribe("SlowEvt", slow)
        
        ws = "ws_test_b"
        evt = self._create_event(ws, "SlowEvt")
        
        # First goes in and starts processing (removes from queue)
        self.bus.publish(evt)
        time.sleep(0.05) # Let the worker take it
        
        # Second fills the queue
        self.bus.publish(evt)
        
        # Third overflows the queue and should raise Backpressure
        with self.assertRaises(EventBusBackpressureException):
            self.bus.publish(evt)
            
    def test_f12_c_lineage_after_delegation(self):
        """F12-C: Verificar que Lineage sigue intacto."""
        sub = LineageCheckingSubscriber()
        self.bus.subscribe("LineageEvt", sub)
        
        evt = SystemEvent(
            event_id="evt_123",
            timestamp=time.time(),
            correlation_id="corr_99",
            causation_id="cause_88",
            aggregate_id="agg",
            aggregate_type="Test",
            event_type="LineageEvt",
            payload={},
            metadata={},
            workspace_id="ws_lineage"
        )
        self.bus.publish(evt)
        time.sleep(0.5)
        
        self.assertEqual(len(sub.handled), 1)
        self.assertEqual(sub.handled[0], ("ws_lineage", "corr_99", "cause_88"))
        
    def test_f12_d_ordering_preservation(self):
        """F12-D: Delegar trabajo asincrono no rompe el orden exigido."""
        fast = FastSubscriber()
        self.bus.subscribe("OrdEvt", fast)
        
        ws = "ws_ord"
        evts = [self._create_event(ws, "OrdEvt") for _ in range(50)]
        
        for e in evts:
            self.bus.publish(e)
            
        deadline = time.time() + 1.0
        while len(fast.handled) < 50 and time.time() < deadline:
            time.sleep(0.01)
        
        # Verify order
        self.assertEqual(len(fast.handled), 50)
        for i in range(50):
            self.assertEqual(fast.handled[i].event_id, evts[i].event_id)
            
    def test_f12_h_clean_shutdown(self):
        """F12-H: Shutdown sin futures huerfanos."""
        slow = SlowIOSubscriber(delay=0.25)
        self.bus.subscribe("ShutdownEvt", slow)
        
        evt = self._create_event("ws_shut", "ShutdownEvt")
        self.bus.publish(evt)
        
        # Stop should wait for the event to finish
        t0 = time.time()
        self.bus.stop()
        dt = time.time() - t0
        
        self.assertGreaterEqual(dt, 0.2)
        self.assertEqual(len(slow.handled), 1)

if __name__ == "__main__":
    unittest.main()