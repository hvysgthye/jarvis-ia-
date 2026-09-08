"""
Contratos Inmutables del Subsistema de Cognición (codigo/cognition/).
Fase IV — Programa A.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class Observation:
    """Observación inicial procesada por el motor cognitivo."""
    observation_id: str
    target_goal: str
    context_data: Dict[str, Any] = field(default_factory=dict)
    timestamp: float = 0.0


from enum import Enum

class CognitiveAction(Enum):
    SUCCESS = "SUCCESS"
    FAILURE = "FAILURE"
    RETRY = "RETRY"
    STOP = "STOP"

@dataclass(frozen=True)
class Hypothesis:
    """Hipótesis táctica generada para resolver un objetivo."""
    hypothesis_id: str
    description: str
    confidence_score: float
    target_capability: str = "UNKNOWN"
    parameters: Dict[str, Any] = field(default_factory=dict)
    required_steps: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class ReasoningPlan:
    """Plan deliberativo resultante de la evaluación de hipótesis."""
    plan_id: str
    selected_hypothesis: Hypothesis
    rationale: str
    confidence: float


@dataclass(frozen=True)
class CritiqueResult:
    """Resultado de autocrítica generado por el InternalCritic."""
    passed: bool
    quality_score: float
    coherence_score: float
    risk_level: str  # e.g. "LOW", "MEDIUM", "HIGH"
    critique_notes: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class ReflectionReport:
    """Informe retrospectivo post-misión generado por el ReflectionEngine."""
    reflection_id: str
    mission_id: str
    what_worked: List[str] = field(default_factory=list)
    what_failed: List[str] = field(default_factory=list)
    improvements_suggested: List[str] = field(default_factory=list)
    patterns_identified: List[str] = field(default_factory=list)
    timestamp: float = 0.0
