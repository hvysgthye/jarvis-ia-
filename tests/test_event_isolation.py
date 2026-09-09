import unittest
import time
from jarvis.events.contracts import SystemEvent
from jarvis.events.event_bus import SystemEventBus
from jarvis.events.event_store import InMemoryEventStore

class TestEventIsolation(unittest.TestCase):
    def test_workspace_isolation(self):
        from jarvis.events.workspace_registry import WorkspaceRegistry
        WorkspaceRegistry.register("Workspace-A")
        WorkspaceRegistry.register("Workspace-B")
        store = InMemoryEventStore()
        bus = SystemEventBus(store=store)

        event_A1 = SystemEvent(
            event_id="eA1",
            timestamp=time.time(),
            correlation_id="cA",
            causation_id=None,
            aggregate_id="a1",
            aggregate_type="Agent",
            event_type="TestEvent",
            payload={},
            metadata={},
            workspace_id="Workspace-A"
        )
        event_A2 = SystemEvent(
            event_id="eA2",
            timestamp=time.time(),
            correlation_id="cA",
            causation_id="eA1",
            aggregate_id="a1",
            aggregate_type="Agent",
            event_type="TestEvent",
            payload={},
            metadata={},
            workspace_id="Workspace-A"
        )
        event_B1 = SystemEvent(
            event_id="eB1",
            timestamp=time.time(),
            correlation_id="cB",
            causation_id=None,
            aggregate_id="a1",
            aggregate_type="Agent",
            event_type="TestEvent",
            payload={},
            metadata={},
            workspace_id="Workspace-B"
        )

        bus.publish(event_A1)
        bus.publish(event_A2)
        bus.publish(event_B1)

        # Assuming store.list() allows filtering or we just filter manually for now
        # The prompt says: "Las consultas/replays de A no pueden devolver eventos de B."
        events_A = store.list("Workspace-A")
        events_B = store.list("Workspace-B")

        self.assertEqual(len(events_A), 2)
        self.assertEqual(len(events_B), 1)
        
        # Test causation chain
        self.assertEqual(events_A[1].causation_id, "eA1")
        self.assertEqual(events_A[1].correlation_id, "cA")
