import unittest
from unittest.mock import patch, MagicMock
from jarvis.adapters.openai_adapter import OpenAIAdapter
from jarvis.adapters.anthropic_adapter import AnthropicAdapter
from jarvis.adapters.contracts import LLMRequest
from jarvis.memory.embedding import RealEmbeddingProvider
import json

class TestPhase11BLLMBoundary(unittest.TestCase):

    @patch('urllib.request.urlopen')
    def test_f11_f_provider_failure_and_timeout(self, mock_urlopen):
        # Timeout scenario
        import urllib.error
        mock_urlopen.side_effect = urllib.error.URLError("Timeout")
        
        adapter = OpenAIAdapter(api_key="test_key")
        req = LLMRequest(prompt="Hello")
        res = adapter.generate(req)
        
        self.assertFalse(res.success)
        self.assertIn("Fallo de comunicaci", res.error_message)

    @patch('urllib.request.urlopen')
    def test_f11_g_llm_malformed_response(self, mock_urlopen):
        # Invalid JSON returned by provider
        mock_resp = MagicMock()
        mock_resp.read.return_value = b"NOT JSON"
        mock_urlopen.return_value.__enter__.return_value = mock_resp
        
        adapter = OpenAIAdapter(api_key="test_key")
        req = LLMRequest(prompt="Hello")
        res = adapter.generate(req)
        
        self.assertFalse(res.success)
        self.assertIn("Fallo de comunicaci", res.error_message)

    @patch('urllib.request.urlopen')
    def test_f11_g_empty_response(self, mock_urlopen):
        # Valid JSON but missing expected fields (e.g., choices)
        mock_resp = MagicMock()
        mock_resp.read.return_value = json.dumps({"usage": {}}).encode('utf-8')
        mock_urlopen.return_value.__enter__.return_value = mock_resp
        
        adapter = OpenAIAdapter(api_key="test_key")
        req = LLMRequest(prompt="Hello")
        res = adapter.generate(req)
        
        self.assertFalse(res.success)

    @patch('urllib.request.urlopen')
    def test_f11_i_embedding_failure(self, mock_urlopen):
        import urllib.error
        mock_urlopen.side_effect = urllib.error.HTTPError(
            url="https://api.openai.com/v1/embeddings", 
            code=500, 
            msg="Internal Server Error", 
            hdrs={}, 
            fp=None
        )
        
        provider = RealEmbeddingProvider(api_key="test_key")
        
        with self.assertRaises(RuntimeError) as ctx:
            provider.get_embedding("test text")
        
        self.assertIn("Embedding API failed", str(ctx.exception))

    def test_f11_j_missing_api_key_fail_closed(self):
        # OpenAI
        adapter1 = OpenAIAdapter(api_key="")
        res1 = adapter1.generate(LLMRequest(prompt="Hello"))
        self.assertFalse(res1.success)
        self.assertEqual(res1.error_message, "OPENAI_API_KEY no configurada.")
        
        # Anthropic
        adapter2 = AnthropicAdapter(api_key="")
        res2 = adapter2.generate(LLMRequest(prompt="Hello"))
        self.assertFalse(res2.success)
        self.assertEqual(res2.error_message, "ANTHROPIC_API_KEY no configurada.")
        
        # Embeddings
        provider = RealEmbeddingProvider(api_key="")
        with self.assertRaises(RuntimeError) as ctx:
            provider.get_embedding("Hello")
        self.assertIn("OPENAI_API_KEY missing", str(ctx.exception))

if __name__ == '__main__':
    unittest.main()