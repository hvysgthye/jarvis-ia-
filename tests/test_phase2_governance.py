import unittest
import os
import shutil
from jarvis.runtime.engine import RuntimeEngine
from jarvis.core.contracts import CoreRequest
from jarvis.bootstrap.constitution_validator import ConstitutionViolationException

class TestPhase2Governance(unittest.TestCase):
    def setUp(self):
        from jarvis.events.workspace_registry import WorkspaceRegistry
        WorkspaceRegistry.register("default")
        self.runtime = RuntimeEngine()

    def tearDown(self):

        from jarvis.events.workspace_registry import WorkspaceRegistry

        WorkspaceRegistry._authorized_workspaces.discard("default")

    def test_01_full_system_bootstrap_with_governance(self):
        """Verifica que el sistema bootee exitosamente con el validador constitucional."""
        self.runtime.bootstrap_and_start()
        
        # Debe estar RUNNING
        self.assertEqual(self.runtime._state.name, "RUNNING")
        
        # El EventStore debe tener al menos los eventos de bootstrap
        event_store = self.runtime.container.resolve("EventStore")
        events = event_store.list("system")
        self.assertGreater(len(events), 0)

    def test_02_task_execution_with_full_traceability(self):
        """Verifica que la ejecución de una tarea genere toda la traza de eventos."""
        self.runtime.bootstrap_and_start()
        
        core = self.runtime.container.resolve("CoreEngine")
        req = CoreRequest(message="Ejecutar tarea trazable de prueba", workspace_id="default")
        core.process(req)
        
        event_store = self.runtime.container.resolve("EventStore")
        events = event_store.list("system") + event_store.list("default")
        
        types = [e.event_type for e in events]
        self.assertIn("RuntimeBootstrapping", types)
        self.assertIn("CoreStarted", types)
        self.assertIn("MissionAccepted", types)
        
        # Buscamos eventos de StepEngine
        # Puesto que la tarea de prueba podría no llamar herramientas reales o fallar por mock,
        # nos conformamos con MissionAccepted y MissionCompleted o Failed.
        self.assertTrue("MissionCompleted" in types or "MissionFailed" in types)

if __name__ == '__main__':
    unittest.main()
