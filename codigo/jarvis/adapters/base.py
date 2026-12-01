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
from typing import Iterator
from .contracts import LLMRequest, LLMResponse


class BaseLLMAdapter(ABC):
    """Adaptador base inmutable para proveedores de Inteligencia Artificial (ADR-004)."""

    def __init__(self, provider_name: str, default_model: str):
        self._provider_name = provider_name
        self._default_model = default_model

    @property
    def provider_name(self) -> str:
        return self._provider_name

    @property
    def default_model(self) -> str:
        return self._default_model

    @abstractmethod
    def generate(self, request: LLMRequest) -> LLMResponse:
        """Ejecuta una inferencia síncrona hacia el modelo y devuelve LLMResponse."""
        pass

    def generate_stream(self, request: LLMRequest) -> Iterator[str]:
        """Emite fragmentos de texto en streaming (fallback por defecto sobre generate)."""
        resp = self.generate(request)
        if not resp.success:
            raise RuntimeError(resp.error_message or f"Streaming fallido en {self.provider_name}")
        if resp.text_output:
            yield resp.text_output

    async def agenerate(self, request: LLMRequest) -> LLMResponse:
        """Ejecuta inferencia asíncrona sin bloquear el event loop."""
        return await asyncio.to_thread(self.generate, request)
