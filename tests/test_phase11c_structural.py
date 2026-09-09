import unittest
import time
from unittest.mock import patch, MagicMock
from jarvis.agents.engine import AgentEngine
from jarvis.agents.contracts import AgentTaskRequest, ExecutionContext
from jarvis.agents.capabilities.file_read import WorkspaceScopedFileReadCapability
from jarvis.events.event_bus import SystemEventBus
from jarvis.events.workspace_registry import WorkspaceRegistry

class TestPhase11CStructural(unittest.TestCase):
    def setUp(self):
        WorkspaceRegistry._authorized_workspaces.add("ws_test")

    def tearDown(self):
        if "ws_test" in WorkspaceRegistry._authorized_workspaces:
            WorkspaceRegistry._authorized_workspaces.remove("ws_test")

    def test_c3_c6_agent_cannot_execute_directly(self):
        bus = SystemEventBus()
        engine = AgentEngine(event_bus=bus)
        engine.register_capability(WorkspaceScopedFileReadCapability())
        
        req = AgentTaskRequest(
            task_id="t1", mission_id="m1", agent_type="WORKSPACE_FILE_READ", objective="Read data",
            execution_context=ExecutionContext(workspace_id="ws_test", user_id="u1"),
            parameters={"file_path": "/workspaces/ws_test/data.txt"}
        )
        
        events = []
        from jarvis.events.subscribers import EventSubscriber
        class TestSubscriber(EventSubscriber):
            def handle_event(self, evt):
                events.append(evt)
                
        bus.subscribe("*", TestSubscriber())
        
        result = engine._executor.run_execution_cycle(req)
        
        bus.stop() # Espera a que se vacien las colas asincronas
        
        self.assertFalse(result.success)
        self.assertIn("FILE NOT FOUND", result.error_message)
        
        event_types = [e.event_type for e in events]
        self.assertIn("CapabilityExecutionStarted", event_types)
        self.assertIn("CapabilityExecutionFailed", event_types)
        
        req_unknown = AgentTaskRequest(
            task_id="t2", mission_id="m1", agent_type="HACK_SYSTEM", objective="Hack",
            execution_context=ExecutionContext(workspace_id="ws_test", user_id="u1"),
            parameters={}
        )
        
        res_unknown = engine._executor.run_execution_cycle(req_unknown)
        self.assertFalse(res_unknown.success)
        self.assertIn("HACK_SYSTEM", res_unknown.error_message)
        
if __name__ == "__main__":
    unittest.main()