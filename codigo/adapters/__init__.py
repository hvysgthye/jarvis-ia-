"""
Subpaquete Oficial de Adaptadores de Modelos de IA de JARVIS AI (ADR-004).
"""

from .contracts import LLMRequest, LLMResponse
from .base import BaseLLMAdapter
from .mock_adapter import MockLLMAdapter
from .ollama_adapter import OllamaAdapter
from .openai_adapter import OpenAIAdapter
from .anthropic_adapter import AnthropicAdapter

__all__ = [
    "LLMRequest",
    "LLMResponse",
    "BaseLLMAdapter",
    "MockLLMAdapter",
    "OllamaAdapter",
    "OpenAIAdapter",
    "AnthropicAdapter",
]
