"""
Fachada Unificada de Cognición (CognitiveEngine).

Responsabilidades:
- Encapsular los 5 motores cognitivos (Reasoning, Reflection, Critic, Evaluation, SelfImprovement).
- Proveer un punto de entrada único para el Core (ADR-009).

Dependencias Permitidas:
- .reasoning, .reflection, .improvement, .contracts
"""

from typing import Any, Dict, Optional, Sequence, Tuple
from .contracts import RoutingDecision, StructuredCognitiveResponse
from .reasoning import ReasoningEngine
from .reflection import ReflectionEngine, InternalCritic
from .improvement import EvaluationEngine, SelfImprovementEngine, PromptInterpreter
from .router import AdaptiveCognitiveRouter

class CognitiveEngine:
    """Motor Cognitivo Unificado que abstrae la complejidad deliberativa."""

    def __init__(
        self,
        reasoning_engine: Optional[ReasoningEngine] = None,
        reflection_engine: Optional[ReflectionEngine] = None,
        internal_critic: Optional[InternalCritic] = None,
        evaluation_engine: Optional[EvaluationEngine] = None,
        improvement_engine: Optional[SelfImprovementEngine] = None,
        prompt_interpreter: Optional[PromptInterpreter] = None,
        adapter: Optional[Any] = None,
        adaptive_router: Optional[AdaptiveCognitiveRouter] = None,
    ):
        self.reasoning = reasoning_engine or ReasoningEngine(adapter=adapter)
        self.reflection = reflection_engine or ReflectionEngine(adapter=adapter)
        self.critic = internal_critic or InternalCritic(adapter=adapter)
        self.evaluation = evaluation_engine or EvaluationEngine()
        self.improvement = improvement_engine or SelfImprovementEngine()
        self.interpreter = prompt_interpreter or PromptInterpreter()
        self.router = adaptive_router or AdaptiveCognitiveRouter()

    def route_query(
        self,
        query_text: str,
        *,
        workspace_id: str = "default",
        user_id: str = "default_user",
        context_metadata: Optional[Dict[str, Any]] = None,
    ) -> RoutingDecision:
        """Fachada ADR-010/ADR-019 para clasificación adaptativa FAST_DIRECT vs 7 fases."""
        return self.router.classify_route(
            query_text,
            workspace_id=workspace_id,
            user_id=user_id,
            context_metadata=context_metadata,
        )

    def process_adaptive(
        self,
        query_text: str,
        *,
        workspace_id: str = "default",
        user_id: str = "default_user",
        evidence: Sequence[Tuple[str, str]] = (),
        epistemic_stance: str = "constructive_challenger",
        context_metadata: Optional[Dict[str, Any]] = None,
    ) -> StructuredCognitiveResponse:
        """Fachada ADR-010/ADR-019 para razonamiento adaptativo con separación FACT/INFERENCE/PROPOSAL."""
        return self.router.execute_adaptive(
            query_text,
            workspace_id=workspace_id,
            user_id=user_id,
            evidence=evidence,
            epistemic_stance=epistemic_stance,
            context_metadata=context_metadata,
        )

    def generate_with_tools(
        self,
        prompt: str,
        system_instruction: Optional[str] = None,
        messages: Tuple[Any, ...] = (),
        tools: Tuple[Any, ...] = (),
        workspace_id: str = "default",
    ) -> Any:
        """Fachada ADR-010 para inferencia multi-turno y tool calling estructurado."""
        from jarvis.adapters.contracts import LLMRequest

        req = LLMRequest(
            prompt=prompt,
            system_instruction=system_instruction,
            messages=tuple(messages or ()),
            tools=tuple(tools or ()),
            workspace_id=workspace_id,
        )
        return self.reasoning._adapter.generate(req)

    def evaluate_reflection(self, reflection_report, current_step: int, max_steps: int) -> str:
        """Determina la próxima acción en el ciclo cognitivo."""
        from .contracts import CognitiveAction

        valid_actions = {action.name for action in CognitiveAction}
        action_name = CognitiveAction.FAILURE.name
        patterns = getattr(reflection_report, "patterns_identified", None) or []
        for pattern in reversed(patterns):
            if isinstance(pattern, str) and pattern in valid_actions:
                action_name = pattern
                break

        if action_name == CognitiveAction.RETRY.name:
            if current_step < max_steps:
                return CognitiveAction.RETRY.name
            else:
                return CognitiveAction.STOP.name

        return action_name
