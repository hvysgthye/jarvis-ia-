import unittest
import sys
import os
import uuid
from unittest.mock import patch
sys.path.insert(0, os.path.abspath('codigo'))

from jarvis.agents.executor import AgentExecutor
from jarvis.agents.capabilities.registry import CapabilityRegistry
from jarvis.agents.capabilities.contracts import CapabilityResult
from jarvis.agents.capabilities.base import BaseCapability
from jarvis.agents.contracts import AgentTaskRequest, ExecutionContext
from jarvis.bootstrap.providers import SystemProviders
from jarvis.agents.tool_registry import ToolRegistry

class DummyTestCapability(BaseCapability):
    @property
    def capability_name(self) -> str:
        return "DummyCap"
    def execute(self, request, context=None) -> CapabilityResult:
        return CapabilityResult(success=True, output_text="dummy", data={})

class TestPhase3BR1Remediation(unittest.TestCase):
    
    def setUp(self):
        from jarvis.events.workspace_registry import WorkspaceRegistry
        WorkspaceRegistry.register("w1")
        WorkspaceRegistry.register("tenant_1")

    def tearDown(self):
        from jarvis.events.workspace_registry import WorkspaceRegistry
        WorkspaceRegistry._authorized_workspaces.discard("w1")
        WorkspaceRegistry._authorized_workspaces.discard("tenant_1")
        
    def test_r1_a_empty_registry_fails(self):
        """R1-A: Empty Registry produce AgentFailed."""
        empty_registry = CapabilityRegistry()
        executor = AgentExecutor(tool_registry=ToolRegistry(), capability_registry=empty_registry)
        
        req = AgentTaskRequest(
            task_id="t1", mission_id="m1", agent_type="ANY_CAP",
            objective="Do task", execution_context=ExecutionContext(workspace_id="w1", user_id="u1")
        )
        res = executor.run_execution_cycle(req)
        self.assertFalse(res.success, "Registry vacío NO debe producir SUCCESS.")
        self.assertEqual(res.status_name, "FAILED")

    def test_r1_b_production_bootstrap(self):
        """R1-B: Bootstrap real contiene MISSION_HEALTH_CHECK."""
        # Obtenemos el AgentEngine del provider de producción igual que en RuntimeEngine
        agent_engine = SystemProviders.provide_agent_engine(config=None, event_bus=None)
        
        # Intentamos resolver la capability
        cap = agent_engine._capability_registry.resolve("MISSION_HEALTH_CHECK")
        self.assertIsNotNone(cap)
        self.assertEqual(cap.capability_name, "MISSION_HEALTH_CHECK")

    def test_r1_c_no_shim(self):
        """R1-C: Registry vacío con capability desconocida lanza UnknownCapabilityException -> AgentFailed."""
        empty_registry = CapabilityRegistry()
        executor = AgentExecutor(tool_registry=ToolRegistry(), capability_registry=empty_registry)
        
        req = AgentTaskRequest(
            task_id="t1", mission_id="m1", agent_type="UNKNOWN_CAP",
            objective="Do task", execution_context=ExecutionContext(workspace_id="w1", user_id="u1")
        )
        res = executor.run_execution_cycle(req)
        self.assertFalse(res.success)
        self.assertEqual(res.status_name, "FAILED")
        self.assertIn("no encontrada", res.error_message)

    def test_r1_d_legacy_compatibility(self):
        """R1-D: Legacy tests requieren DI explícita."""
        # Se comprueba inyectando una capability mock
        registry = CapabilityRegistry()
        registry.register(DummyTestCapability())
        executor = AgentExecutor(tool_registry=ToolRegistry(), capability_registry=registry)
        
        req = AgentTaskRequest(
            task_id="t1", mission_id="m1", agent_type="DummyCap",
            objective="Do task", execution_context=ExecutionContext(workspace_id="w1", user_id="u1")
        )
        res = executor.run_execution_cycle(req)
        self.assertTrue(res.success)
        self.assertEqual(res.status_name, "SUCCESS")

    def test_r1_e_unknown_capability_fails(self):
        """R1-E: Registry con capabilities válidas, una desconocida falla."""
        registry = CapabilityRegistry()
        registry.register(DummyTestCapability())
        executor = AgentExecutor(tool_registry=ToolRegistry(), capability_registry=registry)
        
        req = AgentTaskRequest(
            task_id="t1", mission_id="m1", agent_type="UNKNOWN_CAP",
            objective="Do task", execution_context=ExecutionContext(workspace_id="w1", user_id="u1")
        )
        res = executor.run_execution_cycle(req)
        self.assertFalse(res.success)
        self.assertEqual(res.status_name, "FAILED")

    def test_r1_f_anti_tautology_resolution(self):
        """R1-F: Sabotear resolve() temporalmente para devolver Dummy."""
        registry = CapabilityRegistry()
        executor = AgentExecutor(tool_registry=ToolRegistry(), capability_registry=registry)
        req = AgentTaskRequest(
            task_id="t1", mission_id="m1", agent_type="UNKNOWN_CAP",
            objective="Do task", execution_context=ExecutionContext(workspace_id="w1", user_id="u1")
        )
        
        # Sabotaje
        original_resolve = registry.resolve
        registry.resolve = lambda name: DummyTestCapability()
        
        res = executor.run_execution_cycle(req)
        self.assertTrue(res.success) # El sabotaje triunfa, devolviendo success
        
        # Restaurar
        registry.resolve = original_resolve
        
        # Ejecución normal debe fallar
        res2 = executor.run_execution_cycle(req)
        self.assertFalse(res2.success)

    def test_r1_g_anti_tautology_empty_registry(self):
        """R1-G: Sabotear el executor para devolver SUCCESS en registry vacío."""
        registry = CapabilityRegistry()
        executor = AgentExecutor(tool_registry=ToolRegistry(), capability_registry=registry)
        req = AgentTaskRequest(
            task_id="t1", mission_id="m1", agent_type="UNKNOWN_CAP",
            objective="Do task", execution_context=ExecutionContext(workspace_id="w1", user_id="u1")
        )
        
        # Sabotaje del ciclo completo
        original_cycle = executor.run_execution_cycle
        def fake_cycle(request):
            from jarvis.agents.contracts import AgentTaskResult
            return AgentTaskResult(task_id=request.task_id, mission_id=request.mission_id, success=True, status_name="SUCCESS", execution_report=None, summary="fake", data={}, error_message=None)
        
        executor.run_execution_cycle = fake_cycle
        
        res = executor.run_execution_cycle(req)
        self.assertTrue(res.success)
        
        # Restaurar
        executor.run_execution_cycle = original_cycle
        
        res2 = executor.run_execution_cycle(req)
        self.assertFalse(res2.success)

    def test_specific_production_boot(self):
        """Test específico de producción requerido en el punto 7."""
        from jarvis.runtime.engine import RuntimeEngine
        runtime = RuntimeEngine()
        runtime.bootstrap_and_start()
        
        agent_engine = runtime.container.resolve("AgentEngine")
        
        # Verificar que la capability está
        cap = agent_engine._capability_registry.resolve("MISSION_HEALTH_CHECK")
        self.assertEqual(cap.capability_name, "MISSION_HEALTH_CHECK")
        
        # Solicitar unknown
        executor = AgentExecutor(tool_registry=ToolRegistry(), capability_registry=agent_engine._capability_registry)
        req = AgentTaskRequest(
            task_id="t1", mission_id="m1", agent_type="UNKNOWN_CAP",
            objective="Do task", execution_context=ExecutionContext(workspace_id="tenant_1", user_id="u1")
        )
        res = executor.run_execution_cycle(req)
        self.assertFalse(res.success)
        self.assertEqual(res.status_name, "FAILED")

if __name__ == "__main__":
    unittest.main()
