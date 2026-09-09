"""
Pruebas de Integración Oficial entre Gateway, Core y el Subsistema de Agentes.
Misión 020 — Integración del Subsistema de Agentes con el Core.
"""

import sys
import unittest
import time
from pathlib import Path

# Añadir directorio 'codigo' al path
codigo_path = Path(__file__).resolve().parent.parent / "codigo"
if str(codigo_path) not in sys.path:
    sys.path.insert(0, str(codigo_path))

from jarvis.gateway import GatewayEngine, CLIChannelAdapter
from jarvis.core import CoreEngine, CoreStatus, CoreState
from jarvis.agents import (
    AgentEngine,
    AgentTaskRequest,
    AgentTaskResult,
    AgentState,
    BaseTool,
    ToolResult,
    ExecutionContext,
)


class IntegrationTestTool(BaseTool):
    """Herramienta de integración determinista para verificar el flujo de comunicación."""

    def __init__(self, tool_id: str = "tool_integration", name: str = "Integration Tool", requires_confirmation: bool = False):
        super().__init__(tool_id=tool_id, name=name, description="Herramienta de integración oficial", requires_confirmation=requires_confirmation)

    def execute(self, workspace_id: str, parameters: dict) -> ToolResult:
        return ToolResult(
            call_id="call_integration",
            tool_name=self.name,
            success=True,
            output_text=f"Integración ejecutada exitosamente en workspace '{workspace_id}'."
        )


class TestIntegrationAgentsCoreGateway(unittest.TestCase):

    def setUp(self):
        self.core_engine = CoreEngine()
        self.gateway_engine = GatewayEngine(self.core_engine)
        self.cli_adapter = CLIChannelAdapter(self.gateway_engine)
        self.core_engine.start()

    def tearDown(self):
        if self.core_engine.state == CoreState.READY:
            self.core_engine.shutdown()

    def test_01_full_pipeline_cli_gateway_core_agents_success(self):
        """Verifica el flujo completo: CLI -> Gateway -> Core -> AgentEngine -> CoreResponse -> GatewayResponse."""
        resp = self.cli_adapter.send_request(
            raw_input="¿Cómo funciona la integración oficial de agentes?",
            user_id="user_admin",
            workspace_id="workspace_integration"
        )
        self.assertEqual(resp.status.name, "SUCCESS")
        self.assertIn("Procesado exitosamente", resp.text_output)
        self.assertEqual(resp.channel_id, "cli")

    def test_02_adr002_user_confirmation_interception_end_to_end(self):
        """Verifica que solicitudes críticas activen la confirmación del usuario (ADR-002) a través del Gateway."""
        resp = self.cli_adapter.send_request(
            raw_input="Por favor eliminar la base de datos de producción",
            user_id="user_admin",
            workspace_id="workspace_integration"
        )
        self.assertEqual(resp.status.name, "REQUIRES_USER_CONFIRMATION")
        self.assertIsNotNone(resp.confirmation_prompt)
        self.assertIn("autorización explícita", resp.confirmation_prompt.reason.lower())

    def test_03_agent_engine_standalone_dispatch_within_core_context(self):
        """Verifica el despacho directo de una AgentTaskRequest dentro del subsistema de agentes del Core."""
        tool = IntegrationTestTool()
        agent_engine = AgentEngine()
        agent_engine.register_tool(tool)

        task_req = AgentTaskRequest(
            task_id="task_int_001",
            mission_id="mission_int_001",
            agent_type="system_agent",
            objective="Verificar ejecución integrada de tarea",
            execution_context=ExecutionContext(
                workspace_id="workspace_integration",
                user_id="user_admin",
                permitted_tools=["tool_integration"]
            )
        )

        from jarvis.agents.capabilities.base import BaseCapability
        from jarvis.agents.capabilities.contracts import CapabilityResult
        class MockSystemAgent(BaseCapability):
            @property
            def capability_name(self) -> str: return "system_agent"
            def execute(self, req, ctx=None) -> CapabilityResult:
                return CapabilityResult(success=True, output_text="ok")
        agent_engine.register_capability(MockSystemAgent())

        res = agent_engine.execute_task(task_req)
        self.assertTrue(res.success)
        self.assertEqual(res.status_name, AgentState.SUCCESS.name)
        self.assertEqual(res.execution_report.task_id, "task_int_001")


if __name__ == "__main__":
    unittest.main()
