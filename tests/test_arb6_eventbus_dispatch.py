import unittest
import time
import threading
from jarvis.events.event_bus import SystemEventBus
from jarvis.events.event_store import InMemoryEventStore
from jarvis.events.subscribers import EventSubscriber
from jarvis.events.contracts import SystemEvent
import uuid

class SlowSubscriber(EventSubscriber):
    def __init__(self, delay=1.0):
        self.delay = delay
        self.processed = 0
    
    def handle_event(self, event: SystemEvent) -> None:
        time.sleep(self.delay)
        self.processed += 1

class FastSubscriber(EventSubscriber):
    def __init__(self):
        self.processed = 0
    
    def handle_event(self, event: SystemEvent) -> None:
        self.processed += 1

class ErrorSubscriber(EventSubscriber):
    def handle_event(self, event: SystemEvent) -> None:
        raise ValueError("Simulated subscriber crash")


class TestArb6EventBusDispatch(unittest.TestCase):
    def test_h04_dispatch_does_not_block_publisher(self):
        store = InMemoryEventStore()
        bus = SystemEventBus(store=store)
        
        slow_sub = SlowSubscriber(delay=0.25)
        bus.subscribe("*", slow_sub)
        
        event = SystemEvent(
            event_id="evt_test", timestamp=time.time(), correlation_id="c1", causation_id="c1",
            aggregate_id="agg1", aggregate_type="Test", event_type="TestEvent",
            payload={}, metadata={}, workspace_id="ws1"
        )
        
        start_time = time.time()
        bus.publish(event)
        end_time = time.time()
        
        publish_duration = end_time - start_time
        self.assertLess(publish_duration, 0.15, "VULNERABILITY: publish() is blocking the thread!")
        
        # Now wait for the slow subscriber to finish in the background
        time.sleep(0.35)
        self.assertEqual(slow_sub.processed, 1, "Subscriber didn't process the event in the background")
        bus.stop()

    def test_h04_error_in_subscriber_does_not_crash_worker(self):
        store = InMemoryEventStore()
        bus = SystemEventBus(store=store)
        bus.start()
        
        err_sub = ErrorSubscriber()
        fast_sub = FastSubscriber()
        
        bus.subscribe("*", err_sub)
        bus.subscribe("*", fast_sub)
        
        event = SystemEvent(
            event_id="evt_err", timestamp=time.time(), correlation_id="c2", causation_id="c2",
            aggregate_id="agg1", aggregate_type="Test", event_type="TestEvent",
            payload={}, metadata={}, workspace_id="ws1"
        )
        
        bus.publish(event)
        time.sleep(0.1) # Wait for processing
        
        self.assertEqual(fast_sub.processed, 1, "Fast subscriber didn't run because error subscriber crashed the worker!")
        bus.stop()

if __name__ == '__main__':
    unittest.main()
