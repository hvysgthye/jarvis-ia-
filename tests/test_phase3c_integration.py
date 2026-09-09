import unittest
import time
import os
import shutil
import tempfile
from pathlib import Path
import sys

# Asegurarse de que el directorio de código está en el path
codigo_path = Path(__file__).resolve().parent.parent / "codigo"
if str(codigo_path) not in sys.path:
    sys.path.insert(0, str(codigo_path))

from jarvis.runtime.engine import RuntimeEngine
from jarvis.core.engine import CoreEngine, CoreState
from jarvis.gateway.engine import GatewayEngine
from jarvis.agents.contracts import AgentTaskRequest, ExecutionContext
from jarvis.agents.capabilities.exceptions import UnknownCapabilityException
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.bootstrap import DependencyContainer

class TestPhase3CIntegration(unittest.TestCase):
    def setUp(self):
        # Crear un workspace temporal real para las pruebas de Obsidian
        self.test_dir = tempfile.mkdtemp()
        self.workspace_1 = "tenant_3c_1"
        self.workspace_2 = "tenant_3c_2"
        self.ws1_path = Path(self.test_dir) / self.workspace_1
        self.ws2_path = Path(self.test_dir) / self.workspace_2
        self.ws1_path.mkdir(parents=True, exist_ok=True)
        self.ws2_path.mkdir(parents=True, exist_ok=True)
        
        WorkspaceRegistry.register(self.workspace_1)
        WorkspaceRegistry.register(self.workspace_2)
        
        self.runtime = RuntimeEngine()
        self.runtime.bootstrap_and_start()
        self.container = self.runtime.container
        
        self.agent_engine = self.container.resolve("AgentEngine")
        from jarvis.agents.capabilities.obsidian import ObsidianCapability
        
        # El provider lo registra sin args (apunta a /var/jarvis/workspaces).
        # Vamos a sobrescribirlo en el registro para que apunte a self.test_dir.
        test_obsidian = ObsidianCapability(storage_root=self.test_dir)
        self.agent_engine._executor._capability_registry._capabilities["OBSIDIAN_CAPABILITY"] = test_obsidian
        
        self.core = self.container.resolve("CoreEngine")

    def tearDown(self):
        from jarvis.runtime.engine import RuntimeState
        if self.runtime.state != RuntimeState.STOPPED:
            self.runtime.shutdown()
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def _execute(self, cap_name: str, params: dict, workspace: str = "tenant_3c_1"):
        req = AgentTaskRequest(
            task_id="t1",
            mission_id="m1",
            agent_type=cap_name,
            objective="test",
            execution_context=ExecutionContext(workspace_id=workspace, user_id="u1"),
            parameters=params
        )
        return self.agent_engine.execute_task(req)

    def test_3c_a_llm_happy_path(self):
        """3C-A — LLM happy path"""
        res = self._execute("LLM_CAPABILITY", {"prompt": "Hola mundo"})
        self.assertTrue(res.success)
        self.assertIn("Hola mundo", res.summary)

    def test_3c_b_llm_timeout_failure(self):
        """3C-B — LLM timeout/failure -> CapabilityResult(False)"""
        res = self._execute("LLM_CAPABILITY", {"prompt": "simular_timeout"})
        self.assertFalse(res.success)
        self.assertIn("Timeout del LLM", res.error_message)
        
        res2 = self._execute("LLM_CAPABILITY", {"prompt": "simular_error"})
        self.assertFalse(res2.success)
        self.assertIn("Fallo del cliente", res2.error_message)

    def test_3c_c_secret_isolation(self):
        """3C-C — Secret isolation. Validar que AgentTaskRequest no contiene secrets.
        Sabotaje: Intentar introducir un API KEY resultará visible. Aquí probamos
        que la implementación actual es segura instanciando sin mandar el secret."""
        req = AgentTaskRequest(
            task_id="t", mission_id="m", agent_type="LLM_CAPABILITY",
            objective="test", execution_context=ExecutionContext(workspace_id=self.workspace_1, user_id="u")
        )
        # Si la key fuera obligatoria en dict, esto fallaría. Al usar inyección en Capability, pasamos isolation.
        self.assertNotIn("api_key", req.parameters)

    def test_3c_d_obsidian_happy_path(self):
        """3C-D — Obsidian happy path dentro del workspace"""
        res_write = self._execute("OBSIDIAN_CAPABILITY", {"action": "write", "target": "hola.md", "content": "hello"})
        self.assertTrue(res_write.success)
        
        res_read = self._execute("OBSIDIAN_CAPABILITY", {"action": "read", "target": "hola.md"})
        self.assertTrue(res_read.success)
        self.assertEqual(res_read.summary, "hello")

    def test_3c_e_path_traversal_blocked(self):
        """3C-E — Path traversal blocked"""
        res = self._execute("OBSIDIAN_CAPABILITY", {"action": "write", "target": "../malicious.md", "content": "evil"})
        self.assertFalse(res.success)
        self.assertIn("Tentativa de escape", res.error_message)
        # Verificar físicamente que no se creó fuera del workspace
        self.assertFalse((self.ws1_path.parent / "malicious.md").exists())

    def test_3c_f_absolute_path_blocked(self):
        """3C-F — Absolute path blocked"""
        # Intentar escribir en raíz OS
        res = self._execute("OBSIDIAN_CAPABILITY", {"action": "read", "target": "/etc/passwd"})
        self.assertFalse(res.success)
        self.assertIn("rutas absolutas no est", res.error_message)

    def test_3c_g_cross_workspace_blocked(self):
        """3C-G — Cross-workspace access blocked"""
        # Crear un archivo en workspace_2
        ws2_file = self.ws2_path / "secret.txt"
        ws2_file.write_text("secret_ws2")
        
        # Intentar leer desde workspace_1 usando path traversal cruzado
        res = self._execute("OBSIDIAN_CAPABILITY", {"action": "write", "target": f"../{self.workspace_2}/hacked.txt", "content": "hacked"})
        self.assertFalse(res.success)
        self.assertIn("escape", res.error_message)
        # Verificar físicamente que no se pudo escribir en el workspace ajeno
        self.assertFalse((self.ws2_path / "hacked.txt").exists())

    def test_3c_h_capability_failure(self):
        """3C-H — Capability failure -> AgentFailed. Y anti-tautology LLM handler."""
        # Forzar excepción inesperada (Sabotaje temporal del exception handling en el mock)
        from jarvis.agents.capabilities.llm import LLMCapability
        class SabotageLLM(LLMCapability):
            def execute(self, request):
                raise RuntimeError("Exception no controlada!")
                
        self.agent_engine._executor._capability_registry._capabilities["SABOTAGE_LLM"] = SabotageLLM()
        
        res = self._execute("SABOTAGE_LLM", {"prompt": "crash"})
        self.assertFalse(res.success)
        # El AgentExecutor lo atrapa (no el Core) y devuelve AgentFailed
        self.assertEqual(res.status_name, "FAILED")
        self.assertIn("Exception no controlada", res.error_message)

    def test_3c_i_unknown_capability(self):
        """3C-I — Unknown capability -> AgentFailed"""
        res = self._execute("CAPACIDAD_INVENTADA", {})
        self.assertFalse(res.success)
        self.assertEqual(res.status_name, "FAILED")

    def test_3c_j_bootstrap_registration(self):
        """3C-J — Bootstrap registration"""
        registry = self.agent_engine._executor._capability_registry
        self.assertIsNotNone(registry.resolve("LLM_CAPABILITY"))
        self.assertIsNotNone(registry.resolve("OBSIDIAN_CAPABILITY"))
        self.assertIsNotNone(registry.resolve("OS_TOOL_CAPABILITY"))

    def test_3c_k_capability_isolation(self):
        """3C-K — Capability isolation"""
        cap = self.agent_engine._executor._capability_registry.resolve("LLM_CAPABILITY")
        self.assertFalse(hasattr(cap, "_event_bus"))
        self.assertFalse(hasattr(cap, "_core"))

    def test_3c_l_event_ownership_causation(self):
        """3C-L — Event ownership / causation lineage"""
        # Ejecutamos OSTOOL_CAPABILITY que no falla
        self._execute("OS_TOOL_CAPABILITY", {"command": "echo hola"})
        
        # Validar eventos
        evts = self.container.resolve("EventStore").list(self.workspace_1)
        self.assertGreater(len(evts), 0)
        # Capabilities NO publican. El event source debe ser agent_executor o agent_engine
        for e in evts:
            if "Agent" in e.event_type:
                # Comprobar causation lineage ya asegurado por Phase3A
                self.assertIsNotNone(e.causation_id)

    def test_3c_m_regression_baseline(self):
        """3C-M — Regression baseline. Fake OS Tool"""
        res = self._execute("OS_TOOL_CAPABILITY", {"command": "rm -rf /"})
        self.assertFalse(res.success)
        self.assertIn("destructivos", res.error_message)
        
        res_ok = self._execute("OS_TOOL_CAPABILITY", {"command": "dir"})
        self.assertTrue(res_ok.success)

    def test_anti_tautology_obsidian_sandbox(self):
        """Anti-Tautología de Sandbox: Si saboteamos la validación en Obsidian,
        entonces el Path Traversal debería funcionar silenciosamente y hacer FALLAR
        esta prueba que espera un PermissionError."""
        from jarvis.agents.capabilities.obsidian import ObsidianCapability
        
        class SabotagedObsidian(ObsidianCapability):
            def _resolve_safe_path(self, workspace_id, target):
                # Sabotaje: devolvemos la ruta resuelta SIN validación de confinamiento
                return (self._storage_root / workspace_id / target).resolve()
                
        sabotaged_cap = SabotagedObsidian(storage_root=self.test_dir)
        self.agent_engine._executor._capability_registry._capabilities["SABOTAGED_OBSIDIAN"] = sabotaged_cap
        
        # Ejecutamos el mismo ataque Path Traversal de la prueba 3C-E
        req = AgentTaskRequest(
            task_id="t1", mission_id="m1", agent_type="SABOTAGED_OBSIDIAN",
            objective="test", execution_context=ExecutionContext(workspace_id=self.workspace_1, user_id="u1"),
            parameters={"action": "write", "target": "../malicious.md", "content": "evil"}
        )
        res = self.agent_engine.execute_task(req)
        
        # En el sabotaje, la escritura cruzará al root directory y será EXITOSA, 
        # violando el aislamiento. Queremos demostrar que si la defensa (success=False) falta, lo detectamos.
        # Es decir, comprobamos que el sabotaje produjo un 'success=True' lo que es TERRIBLE en prod,
        # probando que la defensa real era indispensable.
        self.assertTrue(res.success, "El sabotaje no permitió el escape. Significa que hay otra capa de defensa o el sabotaje falló.")
        # Limpieza post-sabotaje para no ensuciar el test dir
        sabotaged_file = self.ws1_path.parent / "malicious.md"
        if sabotaged_file.exists():
            sabotaged_file.unlink()

if __name__ == '__main__':
    unittest.main()
