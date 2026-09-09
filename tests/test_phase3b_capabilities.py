import unittest
import time
from typing import Optional
from jarvis.runtime.engine import RuntimeEngine
from jarvis.core.engine import CoreEngine, CoreRequest
from jarvis.core.lifecycle import CoreState
from jarvis.gateway.engine import GatewayEngine
from jarvis.gateway.contracts import InboundChannelRequest
from jarvis.gateway.cli_adapter import CLIChannelAdapter
from jarvis.events.exceptions import WorkspaceAccessDeniedException
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.agents.capabilities.registry import CapabilityRegistry
from jarvis.agents.capabilities.health_check import MissionHealthCheckCapability
from jarvis.agents.capabilities.exceptions import UnknownCapabilityException, DuplicateCapabilityException, InvalidCapabilityNameException
from jarvis.agents.capabilities.contracts import CapabilityResult
from jarvis.agents.contracts import AgentTaskRequest, ExecutionContext

class DummyCapability(MissionHealthCheckCapability):
    @property
    def capability_name(self) -> str:
        return "DUMMY_CAPABILITY"

class TestPhase3BCapabilities(unittest.TestCase):
    def setUp(self):
        self.runtime = RuntimeEngine()
        self.runtime.bootstrap_and_start()
        
        # Inyectamos el EventStore normal
        self.store = self.runtime.container.resolve("EventStore")
        self.core = self.runtime.container.resolve("CoreEngine")
        self.gateway = self.runtime.container.resolve("GatewayEngine")
        self.adapter = CLIChannelAdapter(self.gateway)
        
        # Configuramos la Capability (MISSION_HEALTH_CHECK ya la podemos registrar manualmente)
        # O podemos asertar que el runtime lo hace? Actualmente el runtime no la registra automáticamente.
        # Así que la registraremos aquí para los tests End-to-End.
        WorkspaceRegistry.register("tenant_1")

    def test_a_registry_and_resolution(self):
        """Test A: Registro y resolución de MISSION_HEALTH_CHECK, verificando invariantes."""
        registry = CapabilityRegistry()
        cap = MissionHealthCheckCapability()
        registry.register(cap)
        
        resolved = registry.resolve("MISSION_HEALTH_CHECK")
        self.assertEqual(resolved, cap)
        
        # Test Duplicate
        with self.assertRaises(DuplicateCapabilityException):
            registry.register(cap)
            
        # Test Invalid Names
        with self.assertRaises(InvalidCapabilityNameException):
            registry.resolve("")
            
        with self.assertRaises(InvalidCapabilityNameException):
            registry.resolve(None) # type: ignore

    def test_b_unknown_capability_fails_agent_not_core(self):
        """Test B: UNKNOWN_CAP produce fallo local en el agente, no un FAILED terminal."""
        # Solicitud hacia el Core que pedirá una capability inexistente (al no haber interceptores ni intents
        # en Phase 3A, todo lo que no sea 'delete everything' pasa como 'task_XYZ' si le forzamos un plan.
        # Mejor probamos directamente el AgentExecutor.
        agent_engine = self.runtime.container.resolve("AgentEngine")
        req = AgentTaskRequest(
            task_id="t1",
            mission_id="m1",
            agent_type="UNKNOWN_CAP_123",
            objective="Do something",
            execution_context=ExecutionContext(workspace_id="tenant_1", user_id="u1")
        )
        
        result = agent_engine.execute_task(req)
        
        # Agent failed
        self.assertFalse(result.success)
        self.assertEqual(result.status_name, "FAILED")
        self.assertIn("no encontrada", result.error_message)

    def test_c_successful_execution(self):
        """Test C: Ejecución exitosa de MISSION_HEALTH_CHECK produce CapabilityResult."""
        agent_engine = self.runtime.container.resolve("AgentEngine")
        req = AgentTaskRequest(
            task_id="t2",
            mission_id="m2",
            agent_type="MISSION_HEALTH_CHECK",
            objective="Check health",
            execution_context=ExecutionContext(workspace_id="tenant_1", user_id="u1")
        )
        
        result = agent_engine.execute_task(req)
        self.assertTrue(result.success)
        self.assertEqual(result.status_name, "SUCCESS")
        self.assertIn("ALL_SYSTEMS_NOMINAL", result.summary)
        
    def test_d_workspace_isolation_enforced(self):
        """Test D: Workspace inválido rechazado en Capability execution."""
        agent_engine = self.runtime.container.resolve("AgentEngine")
        # El EventStore bloquea si usamos workspace inválido
        req = AgentTaskRequest(
            task_id="t3",
            mission_id="m3",
            agent_type="MISSION_HEALTH_CHECK",
            objective="Check health",
            execution_context=ExecutionContext(workspace_id="invalid_ws", user_id="u1") # Workspace inválido
        )
        
        # La ejecución intentará publicar AgentPlanningStarted y fallará al persistir,
        # lo que desencadenará EventStorageException / WorkspaceAccessDeniedException.
        # En el diseño de AgentExecutor, EventStorageException es atrapado y devuelve FAILED catastrófico a nivel agente.
        result = agent_engine.execute_task(req)
        self.assertFalse(result.success)
        self.assertEqual(result.status_name, "FAILED")
        self.assertIn("Fallo de infraestructura", result.summary)

    def test_e_causation_lineage(self):
        """Test E: Causation/Correlation correctamente encadenados."""
        req = AgentTaskRequest(
            task_id="task_cause",
            mission_id="mission_corr",
            agent_type="MISSION_HEALTH_CHECK",
            objective="Check health",
            execution_context=ExecutionContext(workspace_id="tenant_1", user_id="u1")
        )
        agent_engine = self.runtime.container.resolve("AgentEngine")
        agent_engine.execute_task(req)
        
        evts = self.store.list("tenant_1")
        # AgentPlanningStarted -> AgentExecutionStarted -> AgentCompleted
        agent_evts = [e for e in evts if e.correlation_id == "mission_corr"]
        self.assertEqual(len(agent_evts), 5) # Planning, Executing, CapStart, CapComplete, AgentComplete
        
        evt_planning = agent_evts[0]
        evt_executing = agent_evts[1]
        evt_completed = agent_evts[4]
        
        self.assertEqual(evt_planning.event_type, "AgentPlanningStarted")
        self.assertEqual(evt_planning.causation_id, "task_cause")
        
        self.assertEqual(evt_executing.event_type, "AgentExecutionStarted")
        self.assertEqual(evt_executing.causation_id, evt_planning.event_id)
        
        self.assertEqual(evt_completed.event_type, "AgentCompleted")
        self.assertEqual(evt_completed.causation_id, evt_executing.event_id)

    def test_f_capability_failed(self):
        """Test F: Capability fallida -> FAILED, nunca SUCCESS."""
        req = AgentTaskRequest(
            task_id="t_fail",
            mission_id="m_fail",
            agent_type="MISSION_HEALTH_CHECK",
            objective="Check health",
            execution_context=ExecutionContext(workspace_id="tenant_1", user_id="u1"),
            parameters={"fail_test": True} # Dispara fallo determinista
        )
        agent_engine = self.runtime.container.resolve("AgentEngine")
        result = agent_engine.execute_task(req)
        
        self.assertFalse(result.success)
        self.assertEqual(result.status_name, "FAILED")
        self.assertIn("Simulación de fallo determinista activada", result.error_message)
        
    def test_g_events_persisted(self):
        """Test G: Eventos persistidos correctamente en EventStore."""
        # Ya verificado parcialmente en E, pero aseguramos de un end-to-end local
        self.test_c_successful_execution()
        evts = self.store.list("tenant_1")
        types = [e.event_type for e in evts]
        self.assertIn("AgentPlanningStarted", types)
        self.assertIn("AgentExecutionStarted", types)
        self.assertIn("AgentCompleted", types)

    def test_h_end_to_end_gateway(self):
        """Test H: Gateway -> Core -> AgentExecutor -> Capability -> EventBus -> EventStore -> Response."""
        # En el plan de prueba 3A enviábamos raw_message como agente objetivo, el core lo usa como target.
        resp = self.adapter.send_request("MISSION_HEALTH_CHECK", workspace_id="tenant_1", user_id="u1")
        self.assertEqual(resp.status.name, "SUCCESS")
        
        evts = self.store.list("tenant_1")
        agent_completed = [e for e in evts if e.event_type == "AgentCompleted"]
        self.assertGreater(len(agent_completed), 0)
        
        # Validamos lineage del Gateway al Core y al Agent
        self.assertEqual(self.core.state, CoreState.READY)

    def test_i_capability_isolation(self):
        """Test I: Capability sin acceso directo a CoreEngine/EventStore/EventBus/Container."""
        cap = MissionHealthCheckCapability()
        req = AgentTaskRequest(
            task_id="t_iso",
            mission_id="m_iso",
            agent_type="MISSION_HEALTH_CHECK",
            objective="Iso check",
            execution_context=ExecutionContext(workspace_id="tenant_1", user_id="u1")
        )
        
        # Inspeccionamos la firma y los objetos pasados.
        # No hay EventStore inyectado en el request ni el contexto
        self.assertFalse(hasattr(req, "event_store"))
        self.assertFalse(hasattr(req.execution_context, "event_store"))
        self.assertFalse(hasattr(req, "core_engine"))
        
        # La capability en sí misma no guarda dependencias globales
        self.assertFalse(hasattr(cap, "_event_bus"))
        self.assertFalse(hasattr(cap, "_core"))

    def test_j_regression_gate_shim_verification(self):
        """Test J: Verifica que el Legacy Shim se active SOLO cuando el CapabilityRegistry está completamente vacío."""
        from jarvis.agents.executor import AgentExecutor
        from jarvis.agents.capabilities.registry import CapabilityRegistry
        
        from jarvis.agents.tool_registry import ToolRegistry
        empty_registry = CapabilityRegistry()
        executor = AgentExecutor(tool_registry=ToolRegistry(), capability_registry=empty_registry)
        
        req = AgentTaskRequest(
            task_id="t_legacy", mission_id="m_legacy", agent_type="UNKNOWN_LEGACY_AGENT",
            objective="Do something legacy", execution_context=ExecutionContext(workspace_id="tenant_1", user_id="u1")
        )
        
        res = executor.run_execution_cycle(req)
        self.assertFalse(res.success, "El legacy shim se activó en un registro vacío (vulnerabilidad ARB-3B-R1).")
        self.assertEqual(res.status_name, "FAILED")
        
        empty_registry.register(MissionHealthCheckCapability())
        
        res_after = executor.run_execution_cycle(req)
        self.assertFalse(res_after.success, "El legacy shim se activó incluso con capabilities registradas (PELIGRO BYPASS).")
        self.assertEqual(res_after.status_name, "FAILED")
        self.assertIn("no encontrada", res_after.error_message or "")

if __name__ == '__main__':
    unittest.main()
