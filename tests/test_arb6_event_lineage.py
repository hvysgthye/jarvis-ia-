from jarvis.events.workspace_registry import WorkspaceRegistry
import unittest
import sys
import os
sys.path.insert(0, os.path.abspath('codigo'))
from jarvis.core.engine import CoreEngine
from jarvis.core.contracts import CoreRequest
from jarvis.events.event_bus import SystemEventBus
from jarvis.events.event_store import InMemoryEventStore
from jarvis.events.subscribers import EventSubscriber
from jarvis.events.contracts import SystemEvent
import uuid
from unittest.mock import MagicMock

class TrackerSubscriber(EventSubscriber):
    def __init__(self):
        self.events = []
    
    def handle_event(self, event: SystemEvent) -> None:
        self.events.append(event)

class TestArb6EventLineage(unittest.TestCase):
    def tearDown(self):
        from jarvis.events.workspace_registry import WorkspaceRegistry
        WorkspaceRegistry._authorized_workspaces.discard("tenant_1")
    def test_h03_causation_chain(self):
        from jarvis.events.workspace_registry import WorkspaceRegistry
        WorkspaceRegistry.register("tenant_1")
        store = InMemoryEventStore()
        bus = SystemEventBus(store=store)
        tracker = TrackerSubscriber()
        bus.subscribe("*", tracker)
        
        # We need a proper container but since this is CoreEngine, we can just instantiate it with mocks.
        # However, it's easier to mock out the dependencies.
        services = MagicMock()
        from jarvis.core.lifecycle import CoreState
        services.lifecycle = MagicMock()
        services.lifecycle.state = CoreState.READY
        services.intent_analyzer = MagicMock()
        services.context_manager = MagicMock()
        services.task_router = MagicMock()
        services.orchestrator = MagicMock()
        services.gatekeeper = MagicMock()
        services.event_bus = bus
        
        engine = CoreEngine(services=services)
        
        req = CoreRequest(
            request_id=str(uuid.uuid4()),
            user_id="test",
            message="Do something",
            workspace_id="tenant_1"
        )
        
        engine.process(req)
        
        # Wait for the async bus to process events
        import time
        time.sleep(0.1)
        bus.stop()

        accepted_event = None
        for e in tracker.events:
            if e.event_type == "MissionAccepted":
                accepted_event = e
                break
                
        self.assertIsNotNone(accepted_event, "MissionAccepted was not published!")
        self.assertEqual(accepted_event.correlation_id, req.request_id)
        self.assertIsNotNone(accepted_event.causation_id, "VULNERABILITY: causation_id is None in MissionAccepted!")
        self.assertEqual(accepted_event.causation_id, req.request_id, "causation_id should be the request_id for the root mission event")

if __name__ == '__main__':
    unittest.main()
