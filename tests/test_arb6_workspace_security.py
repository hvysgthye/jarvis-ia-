import unittest
from jarvis.events.event_store import InMemoryEventStore
from jarvis.events.contracts import SystemEvent
import time

class TestArb6WorkspaceSecurity(unittest.TestCase):
    def setUp(self):
        from jarvis.events.workspace_registry import WorkspaceRegistry
        WorkspaceRegistry.register("workspace_A")
        WorkspaceRegistry.register("workspace_B")
        self.store = InMemoryEventStore()
        # Insert events for workspace A and B
        self.store.append(SystemEvent(
            event_id="evt_A1", timestamp=time.time(), correlation_id="c1", causation_id=None,
            aggregate_id="agg1", aggregate_type="Test", event_type="TestEvent",
            payload={"data": "A"}, metadata={}, workspace_id="workspace_A"
        ))
        self.store.append(SystemEvent(
            event_id="evt_B1", timestamp=time.time(), correlation_id="c2", causation_id=None,
            aggregate_id="agg2", aggregate_type="Test", event_type="TestEvent",
            payload={"data": "B"}, metadata={}, workspace_id="workspace_B"
        ))

    def tearDown(self):

        from jarvis.events.workspace_registry import WorkspaceRegistry

        # WorkspaceRegistry.clear()

    def test_h01_no_cross_workspace_access(self):
        # A cannot read B
        events_A = self.store.list("workspace_A")
        self.assertEqual(len(events_A), 1)
        self.assertEqual(events_A[0].workspace_id, "workspace_A")

        # B cannot read A
        events_B = self.store.list("workspace_B")
        self.assertEqual(len(events_B), 1)
        self.assertEqual(events_B[0].workspace_id, "workspace_B")

    def test_h01_no_system_global_admin_backdoor(self):
        # Backdoor check: SYSTEM_GLOBAL_ADMIN should NOT get all events
        from jarvis.events.exceptions import WorkspaceAccessDeniedException
        with self.assertRaises(WorkspaceAccessDeniedException):
            self.store.list("SYSTEM_GLOBAL_ADMIN")

    def test_h01_no_wildcard_backdoor(self):
        from jarvis.events.exceptions import WorkspaceAccessDeniedException
        with self.assertRaises(WorkspaceAccessDeniedException):
            self.store.list("*")
        with self.assertRaises(WorkspaceAccessDeniedException):
            self.store.list("")
        
        # Test query
        with self.assertRaises(WorkspaceAccessDeniedException):
            self.store.query("TestEvent", "SYSTEM_GLOBAL_ADMIN")
        with self.assertRaises(WorkspaceAccessDeniedException):
            self.store.query("TestEvent", "*")

        # Test get
        with self.assertRaises(WorkspaceAccessDeniedException):
            self.store.get("evt_A1", "SYSTEM_GLOBAL_ADMIN")
        with self.assertRaises(WorkspaceAccessDeniedException):
            self.store.get("evt_B1", "*")

if __name__ == '__main__':
    unittest.main()
