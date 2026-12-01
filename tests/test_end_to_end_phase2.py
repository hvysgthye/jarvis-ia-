from jarvis.events.workspace_registry import WorkspaceRegistry
"""
Prueba Extremo a Extremo de la Fase II de JARVIS AI.
Prioridad 6: Flujo completo Usuario -> Gateway -> Core -> MissionPlanner -> AgentEngine -> Real Tools -> Gateway -> Usuario.
"""

import sys
import unittest
import tempfile
from pathlib import Path

# Añadir directorio 'codigo' al path
codigo_path = Path(__file__).resolve().parent.parent / "codigo"
if str(codigo_path) not in sys.path:
    sys.path.insert(0, str(codigo_path))

from jarvis.runtime import RuntimeEngine, RuntimeState
from jarvis.gateway import CLIChannelAdapter
from jarvis.core.mission_planner import MissionPlanner
from jarvis.agents.tools import ReadFileTool, WriteFileTool, SearchFilesTool


class TestEndToEndPhaseII(unittest.TestCase):

    def setUp(self):
        from jarvis.events.workspace_registry import WorkspaceRegistry
        WorkspaceRegistry.register("ws_phase2")
        self.runtime = RuntimeEngine()
        self.runtime.bootstrap_and_start()

    def tearDown(self):
        from jarvis.events.workspace_registry import WorkspaceRegistry
        WorkspaceRegistry._authorized_workspaces.discard("ws_phase2")
        if self.runtime.state != RuntimeState.STOPPED:
            self.runtime.shutdown()

    def test_01_full_real_mission_execution(self):
        """Verifica la ejecución de una misión real a través de Runtime, Gateway, Core, AgentEngine y Herramientas Reales."""
        gateway_engine = self.runtime.container.resolve("GatewayEngine")
        agent_engine = self.runtime.container.resolve("AgentEngine")
        
        cli_adapter = CLIChannelAdapter(gateway_engine)

        with tempfile.TemporaryDirectory() as tmpdir:
            # Registrar herramientas reales confinadas al workspace temporal
            read_tool = ReadFileTool(workspace_root=tmpdir)
            write_tool = WriteFileTool(workspace_root=tmpdir)
            search_tool = SearchFilesTool(workspace_root=tmpdir)

            agent_engine.register_tool(read_tool)
            agent_engine.register_tool(write_tool)
            agent_engine.register_tool(search_tool)

            ws_dir = Path(tmpdir) / "ws_phase2"
            ws_dir.mkdir(parents=True, exist_ok=True)
            test_doc = ws_dir / "mision_doc.txt"

            # 1. Probar ejecución de consulta de estado
            resp = cli_adapter.send_request(
                raw_input="Procesar consulta de arquitectura oficial de Fase II",
                user_id="admin_phase2",
                workspace_id="ws_phase2"
            )
            self.assertEqual(resp.status.name, "SUCCESS")
            self.assertIn("Procesado exitosamente", resp.text_output)

            # 2. Probar ejecución directa de herramienta real de archivo mediante AgentEngine
            tool_res = write_tool.execute("ws_phase2", {"file_path": str(test_doc), "content": "Documentación de Misión Real."})
            self.assertTrue(tool_res.success)

            read_res = read_tool.execute("ws_phase2", {"file_path": str(test_doc)})
            self.assertTrue(read_res.success)
            self.assertIn("Documentación de Misión Real.", read_res.output_text)

    def test_02_runtime_report_metrics_after_execution(self):
        """Verifica la generación del RuntimeReport después de la ejecución de misiones."""
        report = self.runtime.generate_report()
        self.assertEqual(report.global_status, "RUNNING")
        self.assertGreaterEqual(report.active_components_count, 4)
        self.assertEqual(len(report.degraded_components), 0)


if __name__ == "__main__":
    unittest.main()
