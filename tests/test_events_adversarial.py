import unittest
from jarvis.events.contracts import SystemEvent
from jarvis.events.event_bus import SystemEventBus, EventStorageException, CRITICAL_EVENTS
from jarvis.events.event_store import InMemoryEventStore
from jarvis.events.subscribers import EventSubscriber
import time

class FaultySubscriber(EventSubscriber):
    def handle_event(self, event: SystemEvent) -> None:
        raise ValueError("Simulated fault")

class TestEventsAdversarial(unittest.TestCase):
    def setUp(self):
        from jarvis.events.workspace_registry import WorkspaceRegistry
        WorkspaceRegistry.register("default")

    def tearDown(self):

        from jarvis.events.workspace_registry import WorkspaceRegistry

        WorkspaceRegistry._authorized_workspaces.discard("default")

    def test_deep_immutability(self):
        data = {
            "nested": {"x": 1},
            "list": [1, 2, 3]
        }
        event = SystemEvent(
            event_id="e1",
            timestamp=time.time(),
            correlation_id="c1",
            causation_id=None,
            aggregate_id="a1",
            aggregate_type="Agent",
            event_type="TestEvent",
            payload=data,
            metadata={},
            workspace_id="default"
        )
        
        # Test outer mutability
        with self.assertRaises(Exception):
            event.payload["nested"] = {}
            
        # Test deep nested dictionary mutability
        with self.assertRaises(Exception):
            event.payload["nested"]["x"] = 2
            
        # Test deep list mutability
        with self.assertRaises(Exception):
            event.payload["list"][0] = 999
            
        # Test external reference mutability
        data["nested"]["x"] = 999
        self.assertEqual(event.payload["nested"]["x"], 1, "External reference modified the event payload")

    def test_subscriber_failure_isolation(self):
        store = InMemoryEventStore()
        bus = SystemEventBus(store=store)
        bus.subscribe("*", FaultySubscriber())
        
        event = SystemEvent(
            event_id="e1",
            timestamp=time.time(),
            correlation_id="c1",
            causation_id=None,
            aggregate_id="a1",
            aggregate_type="Agent",
            event_type="TestEvent",
            payload={},
            metadata={},
            workspace_id="default"
        )
        
        # Should not raise exception
        bus.publish(event)
        
        # Event should still be stored
        self.assertEqual(len(store.list("default")), 1)

    def test_eventstore_fail_closed_critical(self):
        class FaultyStore(InMemoryEventStore):
            def append(self, event):
                raise IOError("Disk full")
                
        bus = SystemEventBus(store=FaultyStore())
        
        event = SystemEvent(
            event_id="e1",
            timestamp=time.time(),
            correlation_id="c1",
            causation_id=None,
            aggregate_id="a1",
            aggregate_type="Agent",
            event_type="RuntimeStopped",  # A critical event
            payload={},
            metadata={},
            workspace_id="default"
        )
        
        with self.assertRaises(EventStorageException):
            bus.publish(event)

    def test_eventstore_fail_open_non_critical(self):
        class FaultyStore(InMemoryEventStore):
            def append(self, event):
                raise IOError("Disk full")
                
        bus = SystemEventBus(store=FaultyStore())
        
        event = SystemEvent(
            event_id="e1",
            timestamp=time.time(),
            correlation_id="c1",
            causation_id=None,
            aggregate_id="a1",
            aggregate_type="Agent",
            event_type="DebugInfoLog",  # Non-critical event
            payload={},
            metadata={},
            workspace_id="default"
        )
        
        # Should not raise exception
        bus.publish(event)
