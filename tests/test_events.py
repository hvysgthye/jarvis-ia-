import unittest
from jarvis.events.contracts import SystemEvent
from jarvis.events.event_store import InMemoryEventStore
from jarvis.events.event_bus import SystemEventBus
from jarvis.events.subscribers import EventSubscriber
import time

class DummySubscriber(EventSubscriber):
    def __init__(self):
        self.received = []

    def handle_event(self, event: SystemEvent) -> None:
        self.received.append(event)

class FaultySubscriber(EventSubscriber):
    def handle_event(self, event: SystemEvent) -> None:
        raise ValueError("Simulated fault")

class TestEvents(unittest.TestCase):
    def setUp(self):
        from jarvis.events.workspace_registry import WorkspaceRegistry
        WorkspaceRegistry.register("ws1")
        self.store = InMemoryEventStore()
        self.bus = SystemEventBus(store=self.store)

    def tearDown(self):

        from jarvis.events.workspace_registry import WorkspaceRegistry

        # WorkspaceRegistry.clear()

    def test_01_event_immutability(self):
        """Verifica que un SystemEvent no pueda modificarse después de crearse (frozen=True)."""
        evt = SystemEvent(
            event_id="e1", timestamp=time.time(), correlation_id="c1", causation_id=None,
            aggregate_id="a1", aggregate_type="Type", event_type="TestEvent",
            payload={"key": "value"}, metadata={}, workspace_id="ws1"
        )
        with self.assertRaises(Exception):
            evt.event_type = "NewType"
            
    def test_02_pub_sub_routing(self):
        """Verifica que el bus enruta correctamente los eventos a los suscriptores."""
        sub1 = DummySubscriber()
        sub2 = DummySubscriber()
        global_sub = DummySubscriber()
        
        self.bus.subscribe("TestEvent", sub1)
        self.bus.subscribe("OtherEvent", sub2)
        self.bus.subscribe("*", global_sub)
        
        evt = SystemEvent(
            event_id="e1", timestamp=time.time(), correlation_id="c1", causation_id=None,
            aggregate_id="a1", aggregate_type="Type", event_type="TestEvent",
            payload={}, metadata={}, workspace_id="ws1"
        )
        self.bus.publish(evt)
        
        time.sleep(0.1)
        self.bus.stop()
        
        self.assertEqual(len(sub1.received), 1)
        self.assertEqual(len(sub2.received), 0)
        self.assertEqual(len(global_sub.received), 1)

    def test_03_subscriber_isolation(self):
        """Verifica que un suscriptor defectuoso no rompa el bus."""
        faulty = FaultySubscriber()
        good = DummySubscriber()
        
        self.bus.subscribe("TestEvent", faulty)
        self.bus.subscribe("TestEvent", good)
        
        evt = SystemEvent(
            event_id="e1", timestamp=time.time(), correlation_id="c1", causation_id=None,
            aggregate_id="a1", aggregate_type="Type", event_type="TestEvent",
            payload={}, metadata={}, workspace_id="ws1"
        )
        
        # Esto no debe lanzar excepción
        self.bus.publish(evt)
        
        time.sleep(0.1)
        self.bus.stop()
        
        # El bueno debe haber recibido el evento
        self.assertEqual(len(good.received), 1)

    def test_04_event_store(self):
        """Verifica que los eventos se almacenen correctamente."""
        evt = SystemEvent(
            event_id="e1", timestamp=time.time(), correlation_id="c1", causation_id=None,
            aggregate_id="a1", aggregate_type="Type", event_type="TestEvent",
            payload={}, metadata={}, workspace_id="ws1"
        )
        self.bus.publish(evt)
        
        events = self.store.list("ws1")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].event_id, "e1")

if __name__ == '__main__':
    unittest.main()
