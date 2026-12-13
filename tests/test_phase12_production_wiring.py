import os
import tempfile
import time
import unittest
import uuid
from unittest.mock import patch

from jarvis.adapters.gemini_adapter import GeminiAdapter
from jarvis.adapters.model_router import ModelRouter
from jarvis.adapters.ollama_adapter import OllamaAdapter
from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.container import DependencyContainer
from jarvis.events.persistent_event_store import PersistentEventStore
from jarvis.memory.persistent_vector_provider import PersistentVectorProvider


class TestPhase12ProductionWiring(unittest.TestCase):
    def setUp(self):
        from jarvis.events.workspace_registry import WorkspaceRegistry
        WorkspaceRegistry._authorized_workspaces.add("ws1")
        self.temp_dir = tempfile.TemporaryDirectory()

    def tearDown(self):
        from jarvis.events.workspace_registry import WorkspaceRegistry
        for attr in ("bus1", "container1", "container2"):
            try:
                obj = getattr(self, attr, None)
                if obj is not None:
                    if hasattr(obj, "stop"):
                        obj.stop()
                    if hasattr(obj, "shutdown_resources"):
                        obj.shutdown_resources()
                    if hasattr(obj, "close"):
                        obj.close()
            except Exception:
                pass
        try:
            self.temp_dir.cleanup()
        except Exception:
            pass
        WorkspaceRegistry._authorized_workspaces.discard("ws1")

    def test_f12_e_production_di_integration(self):
        """En producción real, DI inyecta GeminiAdapter / ModelRouter + persistencia SQLite real."""
        db_path = os.path.join(self.temp_dir.name, "events.db")
        vec_path = os.path.join(self.temp_dir.name, "vectors.db")
        tel_path = os.path.join(self.temp_dir.name, "telemetry.db")

        with patch.dict(
            os.environ,
            {
                "JARVIS_ENV": "production",
                "JARVIS_INFRA_MODE": "real",
                "JARVIS_AUTH_ENABLED": "true",
                "JARVIS_SECRET_MASTER_KEY": "prod-master-key-external-32bytes!",
                "JARVIS_API_TOKEN": "prod-bootstrap-token-32bytes-ok!",
                "JARVIS_LLM_PROVIDER": "gemini",
                "GEMINI_API_KEY": "AIza-test-key",
                "JARVIS_DB_PATH": db_path,
                "JARVIS_VECTOR_DB_PATH": vec_path,
                "JARVIS_TELEMETRY_DB_PATH": tel_path,
            },
            clear=True,
        ):
            config = SystemConfiguration.from_env()
            self.container1 = DependencyContainer.build_default(config)

            event_store = self.container1.resolve("EventStore")
            self.assertIsInstance(event_store, PersistentEventStore)

            mem_engine = self.container1.resolve("MemoryEngine")
            self.assertIsInstance(mem_engine._provider, PersistentVectorProvider)

            cog_engine = self.container1.resolve("CognitiveEngine")
            self.assertIsInstance(cog_engine.reasoning._adapter, GeminiAdapter)

        # Router dual Gemini + Ollama también resuelve ModelRouter real
        with patch.dict(
            os.environ,
            {
                "JARVIS_ENV": "production",
                "JARVIS_INFRA_MODE": "real",
                "JARVIS_AUTH_ENABLED": "true",
                "JARVIS_SECRET_MASTER_KEY": "prod-master-key-external-32bytes!",
                "JARVIS_API_TOKEN": "prod-bootstrap-token-32bytes-ok!",
                "JARVIS_LLM_PROVIDER": "router",
                "JARVIS_PRIMARY_PROVIDER": "gemini",
                "JARVIS_LLM_FALLBACK_PROVIDER": "ollama",
                "GEMINI_API_KEY": "AIza-test-key",
                "OLLAMA_BASE_URL": "http://localhost:11434",
                "JARVIS_DB_PATH": os.path.join(self.temp_dir.name, "events2.db"),
                "JARVIS_VECTOR_DB_PATH": os.path.join(self.temp_dir.name, "vectors2.db"),
                "JARVIS_TELEMETRY_DB_PATH": os.path.join(self.temp_dir.name, "telemetry2.db"),
            },
            clear=True,
        ):
            config_r = SystemConfiguration.from_env()
            self.container2 = DependencyContainer.build_default(config_r)
            router = self.container2.resolve("ModelRouter")
            self.assertIsInstance(router, ModelRouter)
            self.assertIsInstance(router.adapters[0], GeminiAdapter)
            self.assertIsInstance(router.adapters[1], OllamaAdapter)

    def test_f12_g_missing_production_configuration(self):
        """Fail-Closed si se requiere Gemini real sin GEMINI_API_KEY o si se intenta usar un proveedor retirado."""
        with patch.dict(
            os.environ,
            {
                "JARVIS_INFRA_MODE": "real",
                "JARVIS_LLM_PROVIDER": "gemini",
            },
            clear=True,
        ):
            config = SystemConfiguration.from_env()
            with self.assertRaises(ValueError) as ctx:
                DependencyContainer.build_default(config)
            self.assertIn("GEMINI_API_KEY missing", str(ctx.exception))

        with patch.dict(
            os.environ,
            {
                "JARVIS_INFRA_MODE": "real",
                "JARVIS_LLM_PROVIDER": "openai",
            },
            clear=True,
        ):
            config_old = SystemConfiguration.from_env()
            with self.assertRaises(ValueError) as ctx_old:
                DependencyContainer.build_default(config_old)
            self.assertIn("retirado", str(ctx_old.exception))

    def test_f12_f_restart_recovery_end_to_end(self):
        """Recrear container, insertar un evento critico, cerrar, abrir de nuevo, y recuperar."""
        db_path = os.path.join(self.temp_dir.name, "recovery.db")
        vec_path = os.path.join(self.temp_dir.name, "recovery_vectors.db")
        tel_path = os.path.join(self.temp_dir.name, "recovery_telemetry.db")

        with patch.dict(
            os.environ,
            {
                "JARVIS_INFRA_MODE": "real",
                "JARVIS_LLM_PROVIDER": "mock",
                "JARVIS_DB_PATH": db_path,
                "JARVIS_VECTOR_DB_PATH": vec_path,
                "JARVIS_TELEMETRY_DB_PATH": tel_path,
            },
        ):
            config = SystemConfiguration.from_env()
            self.container1 = DependencyContainer.build_default(config)

            from jarvis.events.contracts import SystemEvent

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
                workspace_id="ws1",
            )

            self.bus1 = self.container1.resolve("SystemEventBus")
            self.bus1.publish(evt1)
            self.bus1.stop()
            self.container1.shutdown_resources()

            self.container2 = DependencyContainer.build_default(config)
            store2 = self.container2.resolve("EventStore")

            evts = store2.list("ws1")
            found = [e for e in evts if e.event_id == evt1.event_id]
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0].payload["data"], 42)
