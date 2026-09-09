import unittest
from jarvis.runtime.engine import RuntimeEngine
from jarvis.core.contracts import CoreRequest

class TestEventIntegration(unittest.TestCase):
    def setUp(self):
        from jarvis.events.workspace_registry import WorkspaceRegistry
        WorkspaceRegistry.register("default")
        self.runtime = RuntimeEngine()

    def tearDown(self):

        from jarvis.events.workspace_registry import WorkspaceRegistry

        WorkspaceRegistry._authorized_workspaces.discard("default")

    def test_01_event_emission_on_bootstrap(self):
        """Verifica que RuntimeEngine emita eventos durante su ciclo de vida."""
        self.runtime.bootstrap_and_start()
        
        # Validamos que el EventStore del container tenga los eventos
        event_store = self.runtime.container.resolve("EventStore")
        events = event_store.list("system")
        
        event_types = [e.event_type for e in events]
        self.assertIn("RuntimeBootstrapping", event_types)
        self.assertIn("RuntimeReady", event_types)
        self.assertIn("RuntimeRunning", event_types)
        
    def test_02_event_emission_on_core_processing(self):
        """Verifica que CoreEngine emita eventos al procesar una solicitud."""
        self.runtime.bootstrap_and_start()
        
        core_engine = self.runtime.container.resolve("CoreEngine")
        req = CoreRequest(message="Ejecuta una tarea de prueba", workspace_id="default")
        core_engine.process(req)
        
        event_store = self.runtime.container.resolve("EventStore")
        events = event_store.list("default")
        event_types = [e.event_type for e in events]
        
        self.assertIn("MissionAccepted", event_types)
        self.assertIn("MissionCompleted", event_types)

if __name__ == '__main__':
    unittest.main()
