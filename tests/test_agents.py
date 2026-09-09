"""
Pruebas Unitarias e Integración Funcional del Subsistema de Agentes Oficial de JARVIS AI.
Directiva — Fase I de Agentes.
"""

import sys
import unittest
import time
from typing import Any, Dict
from pathlib import Path

# Añadir directorio 'codigo' al path
codigo_path = Path(__file__).resolve().parent.parent / "codigo"
if str(codigo_path) not in sys.path:
    sys.path.insert(0, str(codigo_path))

from jarvis.agents import (
    AgentEngine,
    AgentExecutor,
    AgentTaskRequest,
    AgentTaskResult,
    AgentState,
    BaseAgent,
    BaseTool,
    ExecutionContext,
    StepEngine,
    ToolRegistry,
    ToolResult,
    AgentStepLimitExceeded,
    AgentWorkspaceViolation,
    AgentToolError,
    AgentPolicyViolation,
)


class DummyTool(BaseTool):
    """Herramienta de prueba determinista sin IA."""

    def __init__(self, tool_id: str = "tool_dummy", name: str = "Dummy Tool", requires_confirmation: bool = False):
        super().__init__(tool_id=tool_id, name=name, description="Herramienta de prueba", requires_confirmation=requires_confirmation)

    def execute(self, workspace_id: str, parameters: Dict[str, Any]) -> ToolResult:
        return ToolResult(
            call_id="call_test",
            tool_name=self.name,
            success=True,
            output_text=f"Ejecutado en workspace '{workspace_id}' con parámetros: {parameters}"
        )


class ConcreteTestAgent(BaseAgent):
    """Agente concreto de prueba derivado de BaseAgent."""

    def __init__(self, executor: AgentExecutor):
        super().__init__(agent_type="test_agent", name="Agente de Prueba", description="Agente de prueba unitaria")
        self._executor = executor

    def execute_task(self, request: AgentTaskRequest) -> AgentTaskResult:
        return self._executor.run_execution_cycle(
            request=request,
            default_tool_id="tool_dummy",
            default_parameters={"param1": "val1"}
        )


class TestAgentsOfficialPhaseI(unittest.TestCase):

    def setUp(self):
        self.agent_engine = AgentEngine()
        self.dummy_tool = DummyTool()
        self.agent_engine.register_tool(self.dummy_tool)

    def test_01_tool_registry_authorization(self):
        """Verifica que el ToolRegistry valide la presencia de la herramienta en permitted_tools."""
        registry = self.agent_engine.tool_registry
        authorized = registry.get_authorized_tools(["tool_dummy"])
        self.assertEqual(len(authorized), 1)
        self.assertEqual(authorized[0].tool_id, "tool_dummy")

        # Intentar acceder a una herramienta no autorizada debe lanzar AgentToolError
        with self.assertRaises(AgentToolError):
            registry.validate_tool_access("tool_dummy", ["other_tool"])

    def test_02_step_engine_execution_and_workspace_validation(self):
        """Verifica la ejecución de un paso constitucional y la validación de workspace_id."""
        req_valid = AgentTaskRequest(
            task_id="task_001",
            mission_id="mission_001",
            agent_type="test_agent",
            objective="Probar paso de ejecución",
            execution_context=ExecutionContext(
                workspace_id="workspace_main",
                user_id="user_test",
                permitted_tools=["tool_dummy"],
                max_steps=5
            )
        )

        step_engine = StepEngine(self.agent_engine.tool_registry)
        # Validar contexto exitosamente
        step_engine.validate_context(req_valid)

        # Intentar ejecutar con workspace vacío debe lanzar AgentWorkspaceViolation (ADR-003)
        req_invalid_ws = AgentTaskRequest(
            task_id="task_002",
            mission_id="mission_001",
            agent_type="test_agent",
            objective="Probar error workspace",
            execution_context=ExecutionContext(
                workspace_id="   ",
                user_id="user_test",
                permitted_tools=["tool_dummy"]
            )
        )
        with self.assertRaises(AgentWorkspaceViolation):
            step_engine.validate_context(req_invalid_ws)

    def test_03_step_engine_max_steps_limit(self):
        """Verifica que exceder max_steps en el StepEngine lance AgentStepLimitExceeded."""
        from jarvis.agents.state import ExecutionState
        state = ExecutionState(task_id="task_limit", current_step_index=5)

        req = AgentTaskRequest(
            task_id="task_limit",
            mission_id="mission_001",
            agent_type="test_agent",
            objective="Probar max steps",
            execution_context=ExecutionContext(
                workspace_id="workspace_main",
                user_id="user_test",
                permitted_tools=["tool_dummy"],
                max_steps=5
            )
        )

        step_engine = StepEngine(self.agent_engine.tool_registry)
        with self.assertRaises(AgentStepLimitExceeded):
            step_engine.execute_step(req, state, "tool_dummy", {})

    def test_04_agent_executor_execution_cycle_success(self):
        """Verifica el ciclo de estados completo de AgentExecutor devolviendo AgentTaskResult exitoso."""
        req = AgentTaskRequest(
            task_id="task_exec_001",
            mission_id="mission_001",
            agent_type="test_agent",
            objective="Ejecutar ciclo completo",
            execution_context=ExecutionContext(
                workspace_id="workspace_main",
                user_id="user_test",
                permitted_tools=["tool_dummy"]
            )
        )

        from jarvis.agents.capabilities.base import BaseCapability
        from jarvis.agents.capabilities.contracts import CapabilityResult
        class MockTestAgent(BaseCapability):
            @property
            def capability_name(self) -> str: return "test_agent"
            def execute(self, req, ctx=None) -> CapabilityResult:
                return CapabilityResult(success=True, output_text="ok")
        self.agent_engine.register_capability(MockTestAgent())

        res = self.agent_engine.execute_task(req)
        self.assertTrue(res.success)
        self.assertEqual(res.status_name, AgentState.SUCCESS.name)
        self.assertEqual(res.execution_report.task_id, "task_exec_001")

    def test_05_concrete_agent_dispatch(self):
        """Verifica el registro y despacho a un agente concreto derivado de BaseAgent."""
        executor = AgentExecutor(self.agent_engine.tool_registry)
        concrete_agent = ConcreteTestAgent(executor)
        self.agent_engine.register_agent(concrete_agent)

        req = AgentTaskRequest(
            task_id="task_agent_001",
            mission_id="mission_001",
            agent_type="test_agent",
            objective="Probar despacho a agente concreto",
            execution_context=ExecutionContext(
                workspace_id="workspace_main",
                user_id="user_test",
                permitted_tools=["tool_dummy"]
            )
        )

        res = self.agent_engine.execute_task(req)
        self.assertTrue(res.success)
        self.assertEqual(res.execution_report.agent_type, "test_agent")

    def test_06_policy_violation_requires_confirmation_adr002(self):
        """Verifica que si una herramienta requiere confirmación, el AgentExecutor responda REQUIRES_CONFIRMATION."""
        sensitive_tool = DummyTool(tool_id="tool_sensitive", name="Sensitive Tool", requires_confirmation=True)
        self.agent_engine.register_tool(sensitive_tool)

        req = AgentTaskRequest(
            task_id="task_sens_001",
            mission_id="mission_001",
            agent_type="test_agent",
            objective="Ejecutar herramienta sensible",
            execution_context=ExecutionContext(
                workspace_id="workspace_main",
                user_id="user_test",
                permitted_tools=["tool_sensitive"]
            )
        )

        executor = AgentExecutor(self.agent_engine.tool_registry)
        res = executor.run_execution_cycle(req, default_tool_id="tool_sensitive", default_parameters={})

        self.assertFalse(res.success)
        self.assertEqual(res.status_name, AgentState.REQUIRES_CONFIRMATION.name)
        self.assertIsNotNone(res.confirmation_reason)


if __name__ == "__main__":
    unittest.main()
