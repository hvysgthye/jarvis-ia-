"""
Contratos inmutables para Adaptadores de Modelos de IA (ADR-004).

Responsabilidades:
- Definir dataclasses inmutables de solicitud, respuesta, mensajes multi-turno y tool calling.

Dependencias Permitidas:
- collections.abc, dataclasses, types y typing.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Dict, Optional, Tuple


def _freeze_value(val: Any) -> Any:
    if isinstance(val, MappingProxyType):
        return MappingProxyType({k: _freeze_value(v) for k, v in val.items()})
    if isinstance(val, Mapping):
        return MappingProxyType({k: _freeze_value(v) for k, v in val.items()})
    if isinstance(val, (list, tuple)):
        return tuple(_freeze_value(item) for item in val)
    return val


def unfreeze_value(val: Any) -> Any:
    """Convierte estructuras inmutables (MappingProxyType/tuple) en dict/list JSON-serializables."""
    if isinstance(val, Mapping):
        return {str(k): unfreeze_value(v) for k, v in val.items()}
    if isinstance(val, (list, tuple)):
        return [unfreeze_value(item) for item in val]
    return val


@dataclass(frozen=True)
class ToolDefinition:
    """Definición inmutable de herramienta expuesta a un LLM para function/tool calling."""

    name: str
    description: str
    parameters_schema: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "parameters_schema", _freeze_value(self.parameters_schema or {}))


@dataclass(frozen=True)
class ToolCallRequest:
    """Solicitud inmutable de invocación de herramienta emitida por un modelo."""

    call_id: str
    name: str
    arguments: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "arguments", _freeze_value(self.arguments or {}))


@dataclass(frozen=True)
class ImageAttachment:
    """Adjunto visual inmutable para inferencia multimodal (Gemini inlineData / Ollama images)."""

    mime_type: str
    data_base64: str


@dataclass(frozen=True)
class StreamChunkEvent:
    """Evento inmutable emitido durante streaming unificado (token, tool_calls, done, error)."""

    kind: str  # "token", "tool_calls", "done", "error"
    text: str = ""
    tool_calls: Tuple[ToolCallRequest, ...] = ()
    provider_name: str = ""
    model_name: str = ""
    error_message: Optional[str] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "tool_calls", tuple(self.tool_calls or ()))


@dataclass(frozen=True)
class ChatMessage:
    """Mensaje inmutable dentro de una conversación multi-turno (user, assistant, tool, system)."""

    role: str
    content: str
    tool_calls: Tuple[ToolCallRequest, ...] = ()
    tool_call_id: Optional[str] = None
    name: Optional[str] = None
    images: Tuple[ImageAttachment, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "tool_calls", tuple(self.tool_calls or ()))
        object.__setattr__(self, "images", tuple(self.images or ()))


@dataclass(frozen=True)
class LLMRequest:
    """Solicitud inmutable de inferencia a un modelo de IA."""

    prompt: str
    system_instruction: Optional[str] = None
    temperature: float = 0.7
    max_tokens: int = 1000
    parameters: Dict[str, Any] = field(default_factory=dict)
    messages: Tuple[ChatMessage, ...] = ()
    tools: Tuple[ToolDefinition, ...] = ()
    workspace_id: str = "default"
    stream: bool = False
    response_format: Optional[str] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "parameters", _freeze_value(self.parameters or {}))
        object.__setattr__(self, "messages", tuple(self.messages or ()))
        object.__setattr__(self, "tools", tuple(self.tools or ()))


@dataclass(frozen=True)
class LLMResponse:
    """Respuesta inmutable generada por el adaptador del modelo (ADR-004)."""

    text_output: str
    model_name: str
    provider_name: str
    success: bool = True
    usage_tokens: Dict[str, int] = field(default_factory=dict)
    error_message: Optional[str] = None
    tool_calls: Tuple[ToolCallRequest, ...] = ()
    latency_ms: float = 0.0
    estimated_cost_usd: float = 0.0
    finish_reason: str = "stop"

    def __post_init__(self) -> None:
        object.__setattr__(self, "usage_tokens", _freeze_value(self.usage_tokens or {}))
        object.__setattr__(self, "tool_calls", tuple(self.tool_calls or ()))
