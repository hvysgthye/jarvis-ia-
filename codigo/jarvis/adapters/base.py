"""
Clase Base Abstracta para Adaptadores de Modelos de IA (ADR-004).

Responsabilidades:
- Definir el contrato inmutable que todo adaptador de proveedor de IA debe cumplir.

Dependencias Permitidas:
- abc, asyncio, typing.
- .contracts (LLMRequest, LLMResponse).
"""

import asyncio
from abc import ABC, abstractmethod
from typing import Iterator, Tuple
from .contracts import LLMRequest, LLMResponse, StreamChunkEvent, ToolCallRequest


class BaseLLMAdapter(ABC):
    """Adaptador base inmutable para proveedores de Inteligencia Artificial (ADR-004)."""

    def __init__(self, provider_name: str, default_model: str):
        self._provider_name = provider_name
        self._default_model = default_model
        self._last_stream_tool_calls: Tuple[ToolCallRequest, ...] = ()

    @property
    def provider_name(self) -> str:
        return self._provider_name

    @property
    def default_model(self) -> str:
        return self._default_model

    @property
    def last_stream_tool_calls(self) -> Tuple[ToolCallRequest, ...]:
        return tuple(getattr(self, "_last_stream_tool_calls", ()) or ())

    @abstractmethod
    def generate(self, request: LLMRequest) -> LLMResponse:
        """Ejecuta una inferencia síncrona hacia el modelo y devuelve LLMResponse."""
        pass

    def generate_stream_events(self, request: LLMRequest) -> Iterator[StreamChunkEvent]:
        """Emite eventos estructurados de streaming (texto + tool_calls al cierre del turno)."""
        self._last_stream_tool_calls = ()
        resp = self.generate(request)
        if not resp.success:
            raise RuntimeError(resp.error_message or f"Streaming fallido en {self.provider_name}")
        if resp.text_output:
            yield StreamChunkEvent(
                kind="token",
                text=resp.text_output,
                provider_name=resp.provider_name or self.provider_name,
                model_name=resp.model_name or self.default_model,
            )
        if resp.tool_calls:
            self._last_stream_tool_calls = tuple(resp.tool_calls)
            yield StreamChunkEvent(
                kind="tool_calls",
                tool_calls=tuple(resp.tool_calls),
                provider_name=resp.provider_name or self.provider_name,
                model_name=resp.model_name or self.default_model,
            )
        yield StreamChunkEvent(
            kind="done",
            provider_name=resp.provider_name or self.provider_name,
            model_name=resp.model_name or self.default_model,
        )

    def generate_stream(self, request: LLMRequest) -> Iterator[str]:
        """Emite fragmentos de texto en streaming (fallback por defecto sobre generate)."""
        for ev in self.generate_stream_events(request):
            if ev.kind == "token" and ev.text:
                yield ev.text

    async def agenerate(self, request: LLMRequest) -> LLMResponse:
        """Ejecuta inferencia asíncrona sin bloquear el event loop."""
        return await asyncio.to_thread(self.generate, request)
