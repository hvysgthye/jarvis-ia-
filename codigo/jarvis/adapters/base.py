"""
Clase Base Abstracta para Adaptadores de Modelos de IA (ADR-004).

Responsabilidades:
- Definir el contrato inmutable que todo adaptador de proveedor de IA debe cumplir.

Dependencias Permitidas:
- abc, typing.
- .contracts (LLMRequest, LLMResponse).
"""

from abc import ABC, abstractmethod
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
        """Ejecuta una inferencia hacia el modelo y devuelve la LLMResponse."""
        pass
