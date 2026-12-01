"""
Subpaquete Oficial de Adaptadores de Modelos de IA de JARVIS AI (ADR-004).
Ecosistema activo: Gemini API + Ollama + ModelRouter (+ Mock para tests).
"""

from .contracts import ChatMessage, LLMRequest, LLMResponse, ToolCallRequest, ToolDefinition
from .base import BaseLLMAdapter
from .gemini_adapter import GeminiAdapter
from .mock_adapter import MockLLMAdapter
from .model_router import ModelRouter
from .ollama_adapter import OllamaAdapter

__all__ = [
    "ChatMessage",
    "ToolDefinition",
    "ToolCallRequest",
    "LLMRequest",
    "LLMResponse",
    "BaseLLMAdapter",
    "GeminiAdapter",
    "MockLLMAdapter",
    "ModelRouter",
    "OllamaAdapter",
]
