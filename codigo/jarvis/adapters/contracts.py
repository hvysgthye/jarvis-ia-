"""
Contratos inmutables para Adaptadores de Modelos de IA (ADR-004).

Responsabilidades:
- Definir las dataclasses de solicitud y respuesta de inferencia (LLMRequest, LLMResponse).

Dependencias Permitidas:
- dataclasses y typing.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class LLMRequest:
    """Solicitud inmutable de inferencia a un modelo de IA."""
    prompt: str
    system_instruction: Optional[str] = None
    temperature: float = 0.7
    max_tokens: int = 1000
    parameters: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class LLMResponse:
    """Respuesta inmutable generada por el adaptador del modelo (ADR-004)."""
    text_output: str
    model_name: str
    provider_name: str
    success: bool = True
    usage_tokens: Dict[str, int] = field(default_factory=dict)
    error_message: Optional[str] = None
