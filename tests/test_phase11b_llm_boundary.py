import unittest
import httpx

from jarvis.adapters.contracts import LLMRequest
from jarvis.adapters.gemini_adapter import GeminiAdapter
from jarvis.adapters.ollama_adapter import OllamaAdapter
from jarvis.memory.embedding import GeminiEmbeddingProvider, OllamaEmbeddingProvider


class TestPhase11BLLMBoundary(unittest.TestCase):

    def test_f11_f_provider_failure_and_timeout(self):
        def _timeout_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("Timeout", request=request)

        adapter = GeminiAdapter(
            api_key="AIzaSyTestSecretKey",
            max_retries=0,
            transport=httpx.MockTransport(_timeout_handler),
        )
        req = LLMRequest(prompt="Hello")
        res = adapter.generate(req)

        self.assertFalse(res.success)
        self.assertIn("Fallo de comunicaci", res.error_message)
        self.assertNotIn("AIzaSyTestSecretKey", res.error_message)

    def test_f11_g_llm_malformed_response(self):
        def _bad_json_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=b"NOT JSON")

        adapter = GeminiAdapter(
            api_key="AIzaSyTestSecretKey",
            max_retries=0,
            transport=httpx.MockTransport(_bad_json_handler),
        )
        req = LLMRequest(prompt="Hello")
        res = adapter.generate(req)

        self.assertFalse(res.success)
        self.assertIn("Error procesando respuesta de Gemini API", res.error_message)

    def test_f11_g_empty_response(self):
        def _empty_cand_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"usageMetadata": {}})

        adapter = GeminiAdapter(
            api_key="AIzaSyTestSecretKey",
            max_retries=0,
            transport=httpx.MockTransport(_empty_cand_handler),
        )
        req = LLMRequest(prompt="Hello")
        res = adapter.generate(req)

        self.assertFalse(res.success)
        self.assertIn("candidates", res.error_message)

    def test_f11_i_embedding_failure(self):
        def _fail_500(request: httpx.Request) -> httpx.Response:
            return httpx.Response(500, text="Internal Server Error")

        gemini_emb = GeminiEmbeddingProvider(
            api_key="AIzaSecretEmbKey",
            transport=httpx.MockTransport(_fail_500),
        )
        with self.assertRaises(RuntimeError) as ctx:
            gemini_emb.get_embedding("test text")
        self.assertIn("Embedding API failed", str(ctx.exception))
        self.assertNotIn("AIzaSecretEmbKey", str(ctx.exception))

        ollama_emb = OllamaEmbeddingProvider(
            host_url="http://localhost:11434",
            transport=httpx.MockTransport(_fail_500),
        )
        with self.assertRaises(RuntimeError) as ctx_o:
            ollama_emb.get_embedding("test text")
        self.assertIn("Ollama Embedding API failed", str(ctx_o.exception))

    def test_f11_j_missing_api_key_fail_closed(self):
        adapter1 = GeminiAdapter(api_key="")
        res1 = adapter1.generate(LLMRequest(prompt="Hello"))
        self.assertFalse(res1.success)
        self.assertEqual(res1.error_message, "GEMINI_API_KEY no configurada.")

        with self.assertRaises(ValueError):
            OllamaAdapter(host_url="ftp://invalid-host")

        provider = GeminiEmbeddingProvider(api_key="")
        with self.assertRaises(RuntimeError) as ctx:
            provider.get_embedding("Hello")
        self.assertIn("GEMINI_API_KEY missing", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
