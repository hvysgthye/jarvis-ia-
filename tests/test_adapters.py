"""
Pruebas Unitarias de Adaptadores de Modelos de IA (codigo/adapters/).
ADR-004 & Fase II — Prioridad 5.
"""

import sys
import unittest
from pathlib import Path

# Añadir directorio 'codigo' al path
codigo_path = Path(__file__).resolve().parent.parent / "codigo"
if str(codigo_path) not in sys.path:
    sys.path.insert(0, str(codigo_path))

from jarvis.adapters import (
    BaseLLMAdapter,
    LLMRequest,
    LLMResponse,
    MockLLMAdapter,
    OllamaAdapter,
    OpenAIAdapter,
    AnthropicAdapter,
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
        """Verifica que OllamaAdapter capture errores de comunicación limpia si el servidor no está corriendo."""
        adapter = OllamaAdapter(host_url="http://localhost:999999")  # Host inválido
        req = LLMRequest(prompt="Hola Ollama")
        resp = adapter.generate(req)

        self.assertFalse(resp.success)
        self.assertIsNotNone(resp.error_message)

    def test_03_openai_adapter_missing_api_key_error_handling(self):
        """Verifica que OpenAIAdapter capture la falta de API Key sin lanzar excepciones no controladas."""
        adapter = OpenAIAdapter(api_key="")
        req = LLMRequest(prompt="Hola OpenAI")
        resp = adapter.generate(req)

        self.assertFalse(resp.success)
        self.assertIn("OPENAI_API_KEY no configurada", resp.error_message)

    def test_04_anthropic_adapter_missing_api_key_error_handling(self):
        """Verifica que AnthropicAdapter capture la falta de API Key sin lanzar excepciones no controladas."""
        adapter = AnthropicAdapter(api_key="")
        req = LLMRequest(prompt="Hola Claude")
        resp = adapter.generate(req)

        self.assertFalse(resp.success)
        self.assertIn("ANTHROPIC_API_KEY no configurada", resp.error_message)


if __name__ == "__main__":
    unittest.main()
