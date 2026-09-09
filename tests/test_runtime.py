from jarvis.events.workspace_registry import WorkspaceRegistry
"""
Pruebas Unitarias del Subsistema de Runtime Operacional (codigo/runtime/).
Misión 022 & Fase II.
"""

import sys
import unittest
import time
from pathlib import Path

# Añadir directorio 'codigo' al path
codigo_path = Path(__file__).resolve().parent.parent / "codigo"
if str(codigo_path) not in sys.path:
    sys.path.insert(0, str(codigo_path))

from jarvis.runtime import (
    RuntimeEngine,
    RuntimeState,
    HealthStatus,
    RuntimeReport,
)
from jarvis.gateway import CLIChannelAdapter


class TestRuntimeEngine(unittest.TestCase):

    def setUp(self):
        self.runtime = RuntimeEngine()

    def tearDown(self):
        from jarvis.events.workspace_registry import WorkspaceRegistry
        WorkspaceRegistry._authorized_workspaces.discard("workspace_runtime")
        if self.runtime.state != RuntimeState.STOPPED:
            self.runtime.shutdown()

    def test_01_bootstrap_and_start_lifecycle(self):
        """Verifica la secuencia completa de arranque del RuntimeEngine."""
        self.assertEqual(self.runtime.state, RuntimeState.CREATED)

        self.runtime.bootstrap_and_start()
        self.assertEqual(self.runtime.state, RuntimeState.RUNNING)

    def test_02_runtime_report_generation(self):
        """Verifica la generación del RuntimeReport inmutable y sus métricas de salud."""
        self.runtime.bootstrap_and_start()
        report = self.runtime.generate_report()

        self.assertIsInstance(report, RuntimeReport)
        self.assertEqual(report.global_status, "RUNNING")
        self.assertGreaterEqual(report.uptime_seconds, 0.0)
        self.assertGreaterEqual(report.active_components_count, 4)
        self.assertIn("GatewayEngine", report.health_map)
        self.assertIn("CoreEngine", report.health_map)

    def test_03_end_to_end_request_execution_under_running_runtime(self):
        from jarvis.events.workspace_registry import WorkspaceRegistry
        WorkspaceRegistry.register("workspace_runtime")
        """Verifica el procesamiento exitoso de una solicitud mientras el Runtime está en RUNNING."""
        self.runtime.bootstrap_and_start()

        gateway_engine = self.runtime.container.resolve("GatewayEngine")
        cli_adapter = CLIChannelAdapter(gateway_engine)

        resp = cli_adapter.send_request(
            raw_input="¿Cuál es el estado del Runtime?",
            user_id="user_admin",
            workspace_id="workspace_runtime"
        )

        self.assertEqual(resp.status.name, "SUCCESS")
        self.assertIn("Procesado exitosamente", resp.text_output)

    def test_04_orderly_shutdown_sequence(self):
        """Verifica que el apagado ordenado inverso transicione a STOPPED."""
        self.runtime.bootstrap_and_start()
        self.assertEqual(self.runtime.state, RuntimeState.RUNNING)

        self.runtime.shutdown()
        self.assertEqual(self.runtime.state, RuntimeState.STOPPED)


if __name__ == "__main__":
    unittest.main()
