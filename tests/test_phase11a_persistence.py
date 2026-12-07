import tempfile
import unittest
import os
import time
from types import MappingProxyType
from jarvis.events.contracts import SystemEvent
from jarvis.events.exceptions import WorkspaceAccessDeniedException, EventStorageException
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.events.persistent_event_store import PersistentEventStore

class TestPhase11APersistence(unittest.TestCase):
    def setUp(self):
        import uuid
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, "test.db")
            
        WorkspaceRegistry._authorized_workspaces.add("ws_test")
        WorkspaceRegistry._authorized_workspaces.add("ws_other")

    def tearDown(self):
        try:
            if hasattr(self, "store1"):
                self.store1.close()
            if hasattr(self, "store2"):
                self.store2.close()
            if hasattr(self, "store"):
                self.store.close()
            if hasattr(self, "provider1"):
                self.provider1.close()
            if hasattr(self, "provider2"):
                self.provider2.close()
            if hasattr(self, "provider"):
                self.provider.close()
        except Exception:
            pass
        if hasattr(self, "temp_dir"):
            try:
                self.temp_dir.cleanup()
            except Exception:
                pass


    def test_f11_a_persistent_event_recovery(self):
        # Create store, append event
        self.store1 = PersistentEventStore(self.db_path)
        evt = SystemEvent(
            event_id="evt_123",
            workspace_id="ws_test",
            causation_id="cause_1",
            correlation_id="corr_1",
            aggregate_id="agg_1",
            aggregate_type="AggType",
            event_type="TestEvent",
            timestamp=100.0,
            payload={"data": "hello"},
            metadata={"meta": "world"},
            version="1.0.0"
        )
        self.store1.append(evt)
        
        # Destroy store1 instance
        del self.store1
        
        # Create new instance (reboot simulation)
        self.store2 = PersistentEventStore(self.db_path)
        recovered = self.store2.get("evt_123", "ws_test")
        
        self.assertIsNotNone(recovered)
        self.assertEqual(recovered.event_id, "evt_123")
        self.assertEqual(recovered.workspace_id, "ws_test")
        self.assertEqual(recovered.causation_id, "cause_1")
        self.assertEqual(recovered.correlation_id, "corr_1")
        self.assertEqual(recovered.aggregate_id, "agg_1")
        self.assertEqual(recovered.aggregate_type, "AggType")
        self.assertEqual(recovered.event_type, "TestEvent")
        self.assertEqual(recovered.payload["data"], "hello")
        self.assertEqual(recovered.metadata["meta"], "world")
        self.assertEqual(recovered.version, "1.0.0")

    def test_f11_c_persistent_workspace_isolation(self):
        self.store = PersistentEventStore(self.db_path)
        evt1 = SystemEvent(event_id="evt_w1", workspace_id="ws_test", causation_id="c1", correlation_id="c1", aggregate_id="a", aggregate_type="t", event_type="E", timestamp=1.0, payload={}, metadata={})
        evt2 = SystemEvent(event_id="evt_w2", workspace_id="ws_other", causation_id="c2", correlation_id="c2", aggregate_id="a", aggregate_type="t", event_type="E", timestamp=2.0, payload={}, metadata={})
        
        self.store.append(evt1)
        self.store.append(evt2)
        
        # list() should isolate
        list_ws_test = self.store.list("ws_test")
        self.assertEqual(len(list_ws_test), 1)
        self.assertEqual(list_ws_test[0].event_id, "evt_w1")
        
        # get() with wrong workspace should return None
        self.assertIsNone(self.store.get("evt_w2", "ws_test"))
        
        # Null/invalid workspace throws exception
        with self.assertRaises(WorkspaceAccessDeniedException):
            self.store.list(None)

    def test_event_ordering(self):
        self.store = PersistentEventStore(self.db_path)
        evt1 = SystemEvent(event_id="evt_1", workspace_id="ws_test", causation_id="c", correlation_id="c", aggregate_id="a", aggregate_type="t", event_type="E", timestamp=2.0, payload={}, metadata={})
        evt2 = SystemEvent(event_id="evt_2", workspace_id="ws_test", causation_id="c", correlation_id="c", aggregate_id="a", aggregate_type="t", event_type="E", timestamp=1.0, payload={}, metadata={})
        
        self.store.append(evt1)
        self.store.append(evt2)
        
        res = self.store.list("ws_test")
        # Should be ordered by timestamp ascending
        self.assertEqual(res[0].event_id, "evt_2")
        self.assertEqual(res[1].event_id, "evt_1")

if __name__ == '__main__':
    unittest.main()