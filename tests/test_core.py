"""
Pruebas Unitarias e Integración Funcional del Core Oficial de JARVIS AI.
Misión 005 — Auditoría y Endurecimiento de la Fase I.
"""

import sys
import unittest
import time
from pathlib import Path

# Añadir directorio 'codigo' al path para importación limpia
codigo_path = Path(__file__).resolve().parent.parent / "codigo"
if str(codigo_path) not in sys.path:
    sys.path.insert(0, str(codigo_path))

from jarvis.core import (
    CoreEngine,
    CoreRequest,
    CoreStatus,
    CoreState,
    IntentType,
    CoreException,
    ContextResolutionException,
)


class TestCoreOfficialPhaseI(unittest.TestCase):

    def setUp(self):
        self.engine = CoreEngine()

    def tearDown(self):
        if self.engine.state != CoreState.SHUTDOWN:
            self.engine.shutdown()

    def test_01_lifecycle_transitions(self):
        """Verifica que el Core inicie y se apague respetando los estados."""
        self.assertEqual(self.engine.state, CoreState.UNINITIALIZED)
        self.engine.start()
        self.assertEqual(self.engine.state, CoreState.READY)
        self.engine.shutdown()
        self.assertEqual(self.engine.state, CoreState.SHUTDOWN)

    def test_02_process_standard_request_success(self):
        """Verifica el flujo completo de procesamiento de una solicitud estándar."""
        self.engine.start()
        req = CoreRequest(
            request_id="req_001",
            channel_id="cli",
            user_id="user_test",
            workspace_id="workspace_main",
            message="¿Cómo está organizada la arquitectura?",
            timestamp=time.time()
        )
        response = self.engine.process(req)
        self.assertEqual(response.status, CoreStatus.SUCCESS, response.error)
        self.assertEqual(response.request_id, "req_001")
        self.assertIn("Procesado exitosamente", response.text_output)
        self.assertIsNone(response.error)

    def test_03_user_confirmation_interception_adr002(self):
        """Verifica que acciones críticas activen el UserGatekeeper (ADR-002)."""
        self.engine.start()
        req = CoreRequest(
            request_id="req_002",
            channel_id="cli",
            user_id="user_test",
            workspace_id="workspace_main",
            message="Por favor eliminar la base de datos de pruebas",
            timestamp=time.time()
        )
        response = self.engine.process(req)
        self.assertEqual(response.status, CoreStatus.REQUIRES_USER_CONFIRMATION)
        self.assertIsNotNone(response.confirmation_reason)
        self.assertIn("autorización explícita", response.confirmation_reason)

    def test_04_error_handling_empty_message(self):
        """Verifica que el Core capture errores de análisis de intenciones sin desmoronarse."""
        self.engine.start()
        req = CoreRequest(
            request_id="req_003",
            channel_id="cli",
            user_id="user_test",
            workspace_id="workspace_main",
            message="   ",  # mensaje vacío
            timestamp=time.time()
        )
        response = self.engine.process(req)
        self.assertEqual(response.status, CoreStatus.ERROR)
        self.assertIsNotNone(response.error)
        self.assertEqual(response.error.code, "INTENT_ANALYSIS_ERROR")

    def test_05_process_when_not_ready(self):
        """Verifica que rechace solicitudes si el Core no ha sido iniciado (state != READY)."""
        req = CoreRequest(
            request_id="req_004",
            message="Hola",
            workspace_id="test_ws"
        )
        response = self.engine.process(req)
        self.assertEqual(response.status, CoreStatus.ERROR)
        self.assertEqual(response.error.code, "CORE_NOT_READY")

    def test_06_auto_generation_of_request_id(self):
        """Verifica que si no se proporciona request_id, el Core genere uno automáticamente."""
        self.engine.start()
        req = CoreRequest(
            request_id="",
            message="Consulta de prueba con id auto-generado",
            workspace_id="workspace_test"
        )
        response = self.engine.process(req)
        self.assertEqual(response.status, CoreStatus.SUCCESS, response.error)
        self.assertTrue(response.request_id.startswith("req_"))

    def test_07_invalid_workspace_id_whitespace(self):
        """Verifica que rechace solicitudes con workspace_id compuesto solo por espacios."""
        self.engine.start()
        req = CoreRequest(
            request_id="req_ws_test",
            message="Consulta válida",
            workspace_id="   "
        )
        response = self.engine.process(req)
        self.assertEqual(response.status, CoreStatus.ERROR)
        self.assertEqual(response.error.code, "CONTEXT_RESOLUTION_ERROR")

    def test_08_null_metadata_resilience(self):
        """Verifica que el Core sea resiliente si metadata es None."""
        self.engine.start()
        req = CoreRequest(
            request_id="req_meta_test",
            message="Guardar nota importante",
            workspace_id="workspace_test",
            metadata=None
        )
        response = self.engine.process(req)
        self.assertEqual(response.status, CoreStatus.SUCCESS, response.error)

    def test_09_shutdown_hooks_execution(self):
        """Verifica que los hooks registrados de apagado se ejecuten correctamente."""
        self.engine.start()
        hook_executed = []

        def sample_hook():
            hook_executed.append(True)

        self.engine.register_shutdown_hook(sample_hook)
        self.engine.shutdown()

        self.assertTrue(hook_executed[0])
        self.assertEqual(self.engine.state, CoreState.SHUTDOWN)

    def test_10_invalid_start_transition(self):
        """Verifica que iniciar dos veces consecutivas lance una excepción de transición inválida."""
        self.engine.start()
        with self.assertRaises(CoreException) as ctx:
            self.engine.start()
        self.assertEqual(ctx.exception.code, "INVALID_STATE_TRANSITION")


if __name__ == "__main__":
    unittest.main()
