from jarvis.events.workspace_registry import WorkspaceRegistry
import unittest
import time
from jarvis.events.event_store import InMemoryEventStore
from jarvis.events.contracts import SystemEvent
import warnings
from jarvis.events.exceptions import WorkspaceAccessDeniedException

class TestArb6BackwardCompatibility(unittest.TestCase):
    def tearDown(self):
        from jarvis.events.workspace_registry import WorkspaceRegistry
        WorkspaceRegistry._authorized_workspaces.discard("default")
    def test_h08_event_store_legacy_api(self):
        from jarvis.events.workspace_registry import WorkspaceRegistry
        WorkspaceRegistry.register("default")
        store = InMemoryEventStore()
        
        event = SystemEvent(
            event_id="evt_legacy", timestamp=time.time(), correlation_id="c1", causation_id="c1",
            aggregate_id="agg1", aggregate_type="Test", event_type="TestEvent",
            payload={}, metadata={}, workspace_id="default"
        )
        store.append(event)
        
        # Test legacy API calls without workspace_id
        # These should raise WorkspaceAccessDeniedException now!
        with self.assertRaises(WorkspaceAccessDeniedException):
            store.get("evt_legacy")
            
        with self.assertRaises(WorkspaceAccessDeniedException):
            store.list()
            
        with self.assertRaises(WorkspaceAccessDeniedException):
            store.query("TestEvent")

if __name__ == '__main__':
    unittest.main()
