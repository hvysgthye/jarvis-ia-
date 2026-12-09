"""
Contratos Inmutables del Subsistema de Cognición (codigo/cognition/).
Fase IV — Programa A.
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple


@dataclass(frozen=True)
class Observation:
    """Observación inicial procesada por el motor cognitivo."""
    observation_id: str
    target_goal: str
    context_data: Dict[str, Any] = field(default_factory=dict)
    timestamp: float = 0.0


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


class CognitiveRoute(Enum):
    FAST_DIRECT = "FAST_DIRECT"
    DELIBERATIVE_7_PHASE = "DELIBERATIVE_7_PHASE"


class EpistemicClaimType(Enum):
    FACT = "FACT"
    INFERENCE = "INFERENCE"
    PROPOSAL = "PROPOSAL"


@dataclass(frozen=True)
class EpistemicStatement:
    """Afirmación epistémica tipada; FACT exige source_id verificable obligatorio (CONST-002)."""

    claim_type: EpistemicClaimType
    statement: str
    source_id: Optional[str] = None
    confidence: float = 1.0
    rationale: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.statement, str) or not self.statement.strip():
            raise ValueError("EpistemicStatement.statement no puede estar vacío.")
        if not (0.0 <= float(self.confidence) <= 1.0):
            raise ValueError("EpistemicStatement.confidence debe estar en [0.0, 1.0].")
        if self.claim_type == EpistemicClaimType.FACT:
            if not isinstance(self.source_id, str) or not self.source_id.strip():
                raise ValueError(
                    "EpistemicStatement de tipo FACT exige source_id obligatorio y no vacío (CONST-002)."
                )


@dataclass(frozen=True)
class RoutingDecision:
    route: CognitiveRoute
    complexity_score: float
    reasons: Tuple[str, ...]
    workspace_id: str
    user_id: str
    decided_at: float


@dataclass(frozen=True)
class DeliberationPhaseRecord:
    phase_number: int
    phase_name: str
    summary: str
    duration_ms: float
    passed: bool = True


@dataclass(frozen=True)
class StructuredCognitiveResponse:
    response_id: str
    workspace_id: str
    user_id: str
    route: CognitiveRoute
    routing_decision: RoutingDecision
    epistemic_stance: str
    statements: Tuple[EpistemicStatement, ...]
    challenges: Tuple[str, ...]
    phases: Tuple[DeliberationPhaseRecord, ...]
    final_text: str
    requires_confirmation: bool = False
    timestamp: float = 0.0
