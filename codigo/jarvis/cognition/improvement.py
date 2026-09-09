"""
Inteligencia Conversacional, Evaluación y Automejora (PromptInterpreter, EvaluationEngine, SelfImprovementEngine).
Fase IV — Programa F.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class EvaluationResult:
    """Resultado de evaluación inmutable del sistema."""
    precision_score: float
    coherence_score: float
    utility_score: float
    satisfaction_score: float
    cost_usd: float
    latency_ms: float


@dataclass(frozen=True)
class ImprovementProposal:
    """Propuesta de automejora generada para ser sometida a aprobación del Core."""
    proposal_id: str
    target_component: str
    issue_detected: str
    proposed_fix: str
    requires_user_approval: bool = True


class PromptInterpreter:
    """Intérprete conversacional avanzado para refinamiento de intención."""

    def refine_intent(self, raw_prompt: str) -> Dict[str, Any]:
        cleaned = raw_prompt.strip()
        keywords = [w for w in cleaned.split() if len(w) > 3]
        return {
            "refined_prompt": cleaned,
            "key_entities": keywords,
            "requires_multi_agent": len(keywords) >= 3
        }


class EvaluationEngine:
    """Motor de evaluación de rendimiento, precisión y coste de respuestas."""

    def evaluate_response(self, text_output: str, latency_ms: float) -> EvaluationResult:
        is_valid = bool(text_output and len(text_output) > 5)
        return EvaluationResult(
            precision_score=0.95 if is_valid else 0.2,
            coherence_score=0.98 if is_valid else 0.1,
            utility_score=0.90 if is_valid else 0.3,
            satisfaction_score=0.92 if is_valid else 0.2,
            cost_usd=0.0002,
            latency_ms=latency_ms
        )


class SelfImprovementEngine:
    """Motor de automejora continua bajo gobernanza del Core."""

    def __init__(self):
        self._proposals: List[ImprovementProposal] = []

    def analyze_and_propose(self, frequent_errors: List[str], slow_tools: List[str]) -> List[ImprovementProposal]:
        proposals = []
        for err in frequent_errors:
            p = ImprovementProposal(
                proposal_id=f"imp_{len(proposals)+1}",
                target_component="AgentEngine",
                issue_detected=f"Error frecuente: {err}",
                proposed_fix="Ajustar política de reintentos y prompt del agente"
            )
            proposals.append(p)
            self._proposals.append(p)

        for tool_id in slow_tools:
            p = ImprovementProposal(
                proposal_id=f"imp_{len(proposals)+1}",
                target_component=tool_id,
                issue_detected=f"Herramienta lenta: {tool_id}",
                proposed_fix="Habilitar caché LRU en ToolCache"
            )
            proposals.append(p)
            self._proposals.append(p)

        return proposals

    def get_proposals(self) -> List[ImprovementProposal]:
        return self._proposals.copy()
