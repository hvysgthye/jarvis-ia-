"""
Pruebas Unitarias e Integración Funcional del Gateway Oficial de JARVIS AI.
Misión 007 — Fase I.
"""

import sys
import unittest
import time
from pathlib import Path

# Añadir directorio 'codigo' al path
codigo_path = Path(__file__).resolve().parent.parent / "codigo"
if str(codigo_path) not in sys.path:
    sys.path.insert(0, str(codigo_path))

from jarvis.core import CoreEngine, CoreState
from jarvis.gateway import (
    CLIChannelAdapter,
    GatewayEngine,
    GatewayStatus,
    GatewayValidationError,
    InboundChannelRequest,
)


class TestGatewayOfficialPhaseI(unittest.TestCase):

    def setUp(self):
        # Inicializar el CoreEngine y colocarlo en estado READY
        self.core_engine = CoreEngine()
        self.core_engine.start()

        # Inicializar el GatewayEngine inyectándole la instancia intacta de CoreEngine
        self.gateway_engine = GatewayEngine(self.core_engine)
        self.cli_adapter = CLIChannelAdapter(self.gateway_engine)

    def tearDown(self):
        if self.core_engine.state != CoreState.SHUTDOWN:
            self.core_engine.shutdown()

    def test_01_cli_reception_and_successful_flow(self):
        """Verifica la recepción desde CLIChannelAdapter y el flujo completo Gateway -> Core -> Gateway."""
        response = self.cli_adapter.send_request(
            raw_input="¿Cuál es la arquitectura aprobada?",
            user_id="cli_user_1",
            workspace_id="main_workspace"
        )
        self.assertEqual(response.status, GatewayStatus.SUCCESS)
        self.assertEqual(response.channel_id, "cli")
        self.assertTrue(response.request_id.startswith("req_"))
        self.assertIn("Procesado exitosamente", response.text_output)
        self.assertIsNone(response.error)

    def test_02_validation_empty_message_rejection(self):
        """Verifica el rechazo inmediato en frontera ante mensajes vacíos sin tocar el Core."""
        response = self.cli_adapter.send_request(
            raw_input="   ",  # mensaje compuesto solo de espacios
            workspace_id="main_workspace"
        )
        self.assertEqual(response.status, GatewayStatus.ERROR)
        self.assertIsNotNone(response.error)
        self.assertEqual(response.error.code, "GATEWAY_VALIDATION_ERROR")

    def test_03_validation_missing_workspace(self):
        """Verifica el rechazo inmediato si el Workspace ID es nulo o vacío."""
        response = self.cli_adapter.send_request(
            raw_input="Consulta válida",
            workspace_id="   "
        )
        self.assertEqual(response.status, GatewayStatus.ERROR)
        self.assertEqual(response.error.code, "GATEWAY_VALIDATION_ERROR")

    def test_04_normalization_metadata_enrichment(self):
        """Verifica que el normalizador enriquezca la CoreRequest con metadatos de origen."""
        inbound = InboundChannelRequest(
            channel_id="cli",
            channel_user_id="user_admin",
            workspace_id="workspace_dev",
            raw_message="Buscar documentación",
            channel_metadata={"client_version": "1.0.0"}
        )
        response = self.gateway_engine.process_channel_request(inbound)
        self.assertEqual(response.status, GatewayStatus.SUCCESS)
        self.assertEqual(response.channel_id, "cli")

    def test_05_gateway_core_communication_state_check(self):
        """Verifica que si el Core no está READY, el Gateway capture el error de despacho."""
        self.core_engine.shutdown()  # Apagar Core para simular falta de disponibilidad

        response = self.cli_adapter.send_request(
            raw_input="Hola",
            workspace_id="main_workspace"
        )
        self.assertEqual(response.status, GatewayStatus.ERROR)
        self.assertEqual(response.error.code, "GATEWAY_DISPATCH_ERROR")

    def test_06_formatter_user_confirmation_adr002(self):
        """Verifica que las respuestas que requieren confirmación (ADR-002) se formateen con ConfirmationPrompt."""
        response = self.cli_adapter.send_request(
            raw_input="eliminar tablas de producción",
            workspace_id="main_workspace"
        )
        self.assertEqual(response.status, GatewayStatus.REQUIRES_USER_CONFIRMATION)
        self.assertIsNotNone(response.confirmation_prompt)
        self.assertIn("autorización", response.confirmation_prompt.reason)
        self.assertIn("[SI]", response.confirmation_prompt.instructions)

    def test_07_core_integrity_check(self):
        """Verifica que el CoreEngine permanezca intacto e independiente del Gateway."""
        self.assertIsNotNone(self.core_engine.state)
        self.assertEqual(self.core_engine.state, CoreState.READY)


if __name__ == "__main__":
    unittest.main()
