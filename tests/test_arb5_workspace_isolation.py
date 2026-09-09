import unittest
import time
from jarvis.events.contracts import SystemEvent
from jarvis.events.event_store import InMemoryEventStore

class TestArb5WorkspaceIsolation(unittest.TestCase):
    def setUp(self):
        from jarvis.events.workspace_registry import WorkspaceRegistry
        WorkspaceRegistry.register("Workspace-A")
        WorkspaceRegistry.register("Workspace-B")
        WorkspaceRegistry.register("Workspace-C")
        self.store = InMemoryEventStore()

    def tearDown(self):

        from jarvis.events.workspace_registry import WorkspaceRegistry

        # WorkspaceRegistry.clear()

    def test_h01_eventstore_workspace_leak(self):
        # Workspace A crea evento A1
        event_a1 = SystemEvent(
            event_id="evt_A1",
            timestamp=time.time(),
            correlation_id="corr_A",
            causation_id=None,
            aggregate_id="agg_A",
            aggregate_type="Agent",
            event_type="TestEvent",
            payload={"data": "A"},
            metadata={},
            workspace_id="Workspace-A"
        )
        self.store.append(event_a1)

        # Workspace B crea evento B1
        event_b1 = SystemEvent(
            event_id="evt_B1",
            timestamp=time.time(),
            correlation_id="corr_B",
            causation_id=None,
            aggregate_id="agg_B",
            aggregate_type="Agent",
            event_type="TestEvent",
            payload={"data": "B"},
            metadata={},
            workspace_id="Workspace-B"
        )
        self.store.append(event_b1)

        # Si el EventStore carece de protección por defecto en `list()`, 
        # esto devolverá ambos eventos, exponiendo B1 a Workspace A si no filtra localmente.
        # Demostramos el defecto intentando usar la API con workspace explícito (que actualmente no existe)
        # O si llamamos list(), debería exigir el workspace.
        
        # En la implementación vulnerable actual, store.list() no recibe argumentos y devuelve todos.
        try:
            # Una llamada a list() sin workspace debe lanzar error o requerirlo explícitamente.
            # En la versión segura lanzará ValueError o TypeError si el parámetro no existe.
            # Asumiremos que la firma exige workspace_id="Global" u obliga a pasarlo.
            events_a = self.store.list(workspace_id="Workspace-A")
            self.assertEqual(len(events_a), 1)
            self.assertEqual(events_a[0].event_id, "evt_A1")
            
            events_b = self.store.query(event_type="TestEvent", workspace_id="Workspace-B")
            self.assertEqual(len(events_b), 1)
            self.assertEqual(events_b[0].event_id, "evt_B1")

            # workspace vacío/inválido debe dar 0 o fallar
            events_empty = self.store.list(workspace_id="Workspace-C")
            self.assertEqual(len(events_empty), 0)

        except TypeError:
            # Esta es la demostración del fallo: las firmas no aceptan workspace_id
            # Para fines del test, queremos que esto falle (fail the test) antes de parchear, 
            # y pase (no except) después de parchear.
            self.fail("VULNERABILIDAD CONFIRMADA: Las firmas de list() y query() no aceptan workspace_id.")

if __name__ == '__main__':
    unittest.main()
