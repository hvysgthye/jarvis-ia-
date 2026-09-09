import unittest
import time
import uuid
from typing import Optional
from jarvis.events.contracts import SystemEvent
from jarvis.events.event_bus import SystemEventBus
from jarvis.events.event_store import InMemoryEventStore
from jarvis.events.subscribers import EventSubscriber
from jarvis.agents.contracts import AgentTaskRequest, ExecutionContext
from jarvis.agents.executor import AgentExecutor
from jarvis.agents.tool_registry import ToolRegistry
from jarvis.memory.engine import MemoryEngine
from jarvis.memory.contracts import MemoryQuery

class DummySubscriber(EventSubscriber):
    def __init__(self):
        self.events = []
    def handle_event(self, event: SystemEvent) -> None:
        self.events.append(event)

class TestArb5CausationWorkspace(unittest.TestCase):
    def setUp(self):
        from jarvis.events.workspace_registry import WorkspaceRegistry
        WorkspaceRegistry.register("Workspace-Z")
        WorkspaceRegistry.register("Workspace-Mem")
        self.store = InMemoryEventStore()
        self.bus = SystemEventBus(store=self.store)
        self.sub = DummySubscriber()
        self.bus.subscribe("*", self.sub)

        # Agent Setup
        self.registry = ToolRegistry()
        self.executor = AgentExecutor(tool_registry=self.registry, event_bus=self.bus)

        # Memory Setup
        self.memory = MemoryEngine(event_bus=self.bus)

    def tearDown(self):

        from jarvis.events.workspace_registry import WorkspaceRegistry

        # WorkspaceRegistry.clear()

    def test_h02_h03_agent_executor_workspace_causation(self):
        # Misión original
        mission_event_id = "evt_Mission123"
        task_req = AgentTaskRequest(
            task_id="task_1",
            mission_id="mission_1",
            agent_type="ResearchAgent",
            objective="Test",
            execution_context=ExecutionContext(
                workspace_id="Workspace-Z",
                user_id="user_1"
            )
        )

        self.executor.run_execution_cycle(task_req)
        
        import time
        time.sleep(0.1)
        self.bus.stop()
        
        # Debe haber eventos generados
        events = self.sub.events
        self.assertTrue(len(events) > 0)
        
        started_event = next((e for e in events if e.event_type == "AgentExecutionStarted"), None)
        self.assertIsNotNone(started_event)

        # H-02: Workspace debe ser Workspace-Z, no "default"
        if started_event.workspace_id == "default":
            self.fail("H-02 VULNERABILIDAD: AgentExecutor utiliza workspace_id='default' ignorando el ExecutionContext.")
        self.assertEqual(started_event.workspace_id, "Workspace-Z")

        # H-03: Causation ID debe ser el id del evento anterior (AgentPlanningStarted)
        planning_event = next((e for e in events if e.event_type == "AgentPlanningStarted"), None)
        if started_event.causation_id is None:
            self.fail("H-03 VULNERABILIDAD: AgentExecutor omite causation_id (es None).")
        
        self.assertEqual(started_event.causation_id, planning_event.event_id)

    def test_h02_h03_memory_engine_workspace_causation(self):
        query = MemoryQuery(
            query_text="Test query",
            workspace_id="Workspace-Mem",
            limit=5,
            causation_id="evt_test_causation"
        )
        # Se genera un evento de MemoryRead
        self.memory.query_context(query)

        import time
        time.sleep(0.1)
        self.bus.stop()

        events = self.sub.events
        self.assertTrue(len(events) > 0)
        read_event = next((e for e in events if e.event_type == "MemoryRead"), None)
        self.assertIsNotNone(read_event)

        # H-02
        if read_event.workspace_id == "default":
            self.fail("H-02 VULNERABILIDAD: MemoryEngine utiliza workspace_id='default'.")
        self.assertEqual(read_event.workspace_id, "Workspace-Mem")

        # El correlation_id no debe ser el workspace_id
        if read_event.correlation_id == "Workspace-Mem":
            self.fail("VULNERABILIDAD: correlation_id sobrescrito con el workspace_id.")
            
        if read_event.causation_id is None:
            self.fail("H-03 VULNERABILIDAD: MemoryEngine omite causation_id (es None).")

if __name__ == '__main__':
    unittest.main()
