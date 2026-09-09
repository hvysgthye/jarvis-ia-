"""
Contratos Inmutables del Motor de Aprendizaje (codigo/learning/).
Fase 10 - Learning / Self-Improvement Engine.
"""

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping, Tuple

@dataclass(frozen=True)
class Experience:
    """Registro inmutable de una experiencia de ejecucion."""
    experience_id: str
    workspace_id: str
    causation_id: str
    correlation_id: str
    action_taken: str
    success: bool
    performance_metrics: Mapping[str, float] = field(default_factory=lambda: MappingProxyType({}))
    timestamp: float = 0.0

@dataclass(frozen=True)
class Pattern:
    """Patron recurrente extraido de multiples experiencias."""
    pattern_id: str
    workspace_id: str
    causation_id: str
    correlation_id: str
    pattern_type: str
    description: str
    confidence: float
    source_experience_ids: Tuple[str, ...] = field(default_factory=tuple)

@dataclass(frozen=True)
class Skill:
    """Habilidad procedural validada (conocimiento, no ejecutable)."""
    skill_id: str
    workspace_id: str
    causation_id: str
    correlation_id: str
    name: str
    description: str
    steps: Tuple[str, ...] = field(default_factory=tuple)
    source_pattern_id: str = ""
