"""
Pruebas Unitarias de Adaptadores de Modelos de IA (codigo/jarvis/adapters/).
Ecosistema activo: GeminiAdapter, OllamaAdapter, ModelRouter y MockLLMAdapter.
"""

import json
import sys
import unittest
from pathlib import Path
import httpx

codigo_path = Path(__file__).resolve().parent.parent / "codigo"
if str(codigo_path) not in sys.path:
    sys.path.insert(0, str(codigo_path))

from jarvis.adapters import (
    BaseLLMAdapter,
    GeminiAdapter,
    LLMRequest,
    LLMResponse,
    MockLLMAdapter,
    ModelRouter,
    OllamaAdapter,
)


class TestAIAdapters(unittest.TestCase):

    def test_01_mock_llm_adapter_generate(self):
        """Verifica la generación determinista de MockLLMAdapter (ADR-004)."""
        adapter = MockLLMAdapter(default_response="Mock Response JARVIS")
        self.assertEqual(adapter.provider_name, "mock_provider")
        self.assertEqual(adapter.default_model, "mock-v1")

        req = LLMRequest(prompt="¿Cuál es la versión actual del protocolo?")
        resp = adapter.generate(req)

        self.assertTrue(resp.success)
        self.assertIn("Mock Response JARVIS", resp.text_output)
        self.assertEqual(resp.provider_name, "mock_provider")

    def test_02_ollama_adapter_missing_host_error_handling(self):
        """Verifica que OllamaAdapter capture errores de comunicación limpia si el servidor no responde."""
        def _handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("Connection refused", request=request)

        adapter = OllamaAdapter(
            host_url="http://localhost:11434",
            max_retries=0,
            transport=httpx.MockTransport(_handler),
        )
        req = LLMRequest(prompt="Hola Ollama")
        resp = adapter.generate(req)

        self.assertFalse(resp.success)
        self.assertIsNotNone(resp.error_message)
        self.assertIn("Ollama", resp.error_message)

    def test_03_gemini_adapter_missing_api_key_error_handling(self):
        """Verifica que GeminiAdapter capture la falta de API Key sin lanzar excepciones no controladas."""
        adapter = GeminiAdapter(api_key="")
        req = LLMRequest(prompt="Hola Gemini")
        resp = adapter.generate(req)

        self.assertFalse(resp.success)
        self.assertIsNotNone(resp.error_message)
        self.assertIn("GEMINI_API_KEY no configurada", resp.error_message)

    def test_04_model_router_is_base_adapter_and_routes(self):
        """Verifica que ModelRouter implemente BaseLLMAdapter y enrute respuestas válidas."""
        mock = MockLLMAdapter(default_response=json.dumps({"ok": True}))
        router = ModelRouter(adapters=[mock])
        self.assertIsInstance(router, BaseLLMAdapter)
        resp = router.generate(LLMRequest(prompt="Ping", workspace_id="ws_adapt"))
        self.assertTrue(resp.success)
        self.assertIn("ok", resp.text_output)


if __name__ == "__main__":
    unittest.main()
