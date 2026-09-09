import unittest
import os
import time
from unittest.mock import patch
from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.container import DependencyContainer, DependencyContainerException
from jarvis.events.persistent_event_store import PersistentEventStore
from jarvis.events.event_store import InMemoryEventStore
from jarvis.memory.persistent_vector_provider import PersistentVectorProvider
from jarvis.adapters.openai_adapter import OpenAIAdapter

class TestPhase12ProductionWiring(unittest.TestCase):
    def setUp(self):
        from jarvis.events.workspace_registry import WorkspaceRegistry
        WorkspaceRegistry._authorized_workspaces.add('ws1')
    def tearDown(self):
        from jarvis.events.workspace_registry import WorkspaceRegistry
        if 'ws1' in WorkspaceRegistry._authorized_workspaces:
            WorkspaceRegistry._authorized_workspaces.remove('ws1')
    def setUp(self):
        from jarvis.events.workspace_registry import WorkspaceRegistry
        WorkspaceRegistry._authorized_workspaces.add('ws1')
    def tearDown(self):
        from jarvis.events.workspace_registry import WorkspaceRegistry
        if 'ws1' in WorkspaceRegistry._authorized_workspaces:
            WorkspaceRegistry._authorized_workspaces.remove('ws1')
    def test_f12_e_production_di_integration(self):
        """Demostrar que bajo configuracion de produccion, el contenedor instancia verdaderos adapters y persistencia."""
        with patch.dict(os.environ, {
            "JARVIS_ENV": "production",
            "JARVIS_INFRA_MODE": "real",
            "JARVIS_LLM_PROVIDER": "openai",
            "OPENAI_API_KEY": "sk-test",
            "JARVIS_DB_PATH": "test_events.db",
            "JARVIS_VECTOR_DB_PATH": "test_vectors.db"
        }):
            config = SystemConfiguration.from_env()
            container = DependencyContainer.build_default(config)
            
            # Verificar EventStore
            event_store = container.resolve("EventStore")
            self.assertIsInstance(event_store, PersistentEventStore)
            
            # Verificar VectorProvider
            mem_engine = container.resolve("MemoryEngine")
            self.assertIsInstance(mem_engine._provider, PersistentVectorProvider)
            
            # Verificar LLM Adapter
            cog_engine = container.resolve("CognitiveEngine")
            self.assertIsInstance(cog_engine.reasoning._adapter, OpenAIAdapter)
            
    def test_f12_g_missing_production_configuration(self):
        """Fail-Closed si se requiere infra real pero faltan credenciales."""
        with patch.dict(os.environ, {
            "JARVIS_INFRA_MODE": "real",
            "JARVIS_LLM_PROVIDER": "openai"
        }, clear=True):
            config = SystemConfiguration.from_env()
            with self.assertRaises(ValueError) as ctx:
                DependencyContainer.build_default(config)
            self.assertIn("OPENAI_API_KEY missing", str(ctx.exception))
            
    def test_f12_f_restart_recovery_end_to_end(self):
        """Recrear container, insertar un evento crtico, cerrar, abrir de nuevo, y recuperar."""
        db_path = "f12f_recovery.db"
        vec_path = "f12f_vectors.db"
        
        try:
            if os.path.exists(db_path): os.remove(db_path)
        except PermissionError: pass
        try:
            if os.path.exists(vec_path): os.remove(vec_path)
        except PermissionError: pass
        
        with patch.dict(os.environ, {
            "JARVIS_INFRA_MODE": "real",
            "JARVIS_LLM_PROVIDER": "mock", # Usamos mock LLM para no gastar API keys en el test base
            "JARVIS_DB_PATH": db_path,
            "JARVIS_VECTOR_DB_PATH": vec_path
        }):
            config = SystemConfiguration.from_env()
            container1 = DependencyContainer.build_default(config)
            
            from jarvis.events.contracts import SystemEvent
            import uuid
            evt1 = SystemEvent(
                event_id=f"evt_{uuid.uuid4().hex[:8]}",
                timestamp=time.time(),
                correlation_id="corr1",
                causation_id="cause1",
                aggregate_id="agg1",
                aggregate_type="Test",
                event_type="TestRecoveryEvent",
                payload={"data": 42},
                metadata={},
                workspace_id="ws1"
            )
            
            bus1 = container1.resolve("SystemEventBus")
            bus1.publish(evt1)
            bus1.stop()
            
            # Restart
            container2 = DependencyContainer.build_default(config)
            store2 = container2.resolve("EventStore")
            
            evts = store2.list("ws1")
            found = [e for e in evts if e.event_id == evt1.event_id]
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0].payload["data"], 42)
            
        try:
            if os.path.exists(db_path): os.remove(db_path)
        except PermissionError: pass
        try:
            if os.path.exists(vec_path): os.remove(vec_path)
        except PermissionError: pass

if __name__ == "__main__":
    unittest.main()