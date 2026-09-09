"""
Fachada Unificada de Cognición (CognitiveEngine).

Responsabilidades:
- Encapsular los 5 motores cognitivos (Reasoning, Reflection, Critic, Evaluation, SelfImprovement).
- Proveer un punto de entrada único para el Core (ADR-009).

Dependencias Permitidas:
- .reasoning, .reflection, .improvement, .contracts
"""

from typing import Optional
from .reasoning import ReasoningEngine
from .reflection import ReflectionEngine, InternalCritic
from .improvement import EvaluationEngine, SelfImprovementEngine, PromptInterpreter

class CognitiveEngine:
    """Motor Cognitivo Unificado que abstrae la complejidad deliberativa."""

    def __init__(
        self,
        reasoning_engine: Optional[ReasoningEngine] = None,
        reflection_engine: Optional[ReflectionEngine] = None,
        internal_critic: Optional[InternalCritic] = None,
        evaluation_engine: Optional[EvaluationEngine] = None,
        improvement_engine: Optional[SelfImprovementEngine] = None,
        prompt_interpreter: Optional[PromptInterpreter] = None
    ):
        self.reasoning = reasoning_engine or ReasoningEngine()
        self.reflection = reflection_engine or ReflectionEngine()
        self.critic = internal_critic or InternalCritic()
        self.evaluation = evaluation_engine or EvaluationEngine()
        self.improvement = improvement_engine or SelfImprovementEngine()
        self.interpreter = prompt_interpreter or PromptInterpreter()

    def evaluate_reflection(self, reflection_report, current_step: int, max_steps: int) -> str:
        """Determina la próxima acción en el ciclo cognitivo."""
        from .contracts import CognitiveAction
        
        # Recuperamos la acción propuesta por la reflexión (almacenada temporalmente en patterns_identified para este diseño)
        action_name = reflection_report.patterns_identified[0] if reflection_report.patterns_identified else "FAILURE"
        
        if action_name == CognitiveAction.RETRY.name:
            if current_step < max_steps:
                return CognitiveAction.RETRY.name
            else:
                return CognitiveAction.STOP.name
        
        # Test hook: SABOTAJE C
        # Si current_step >= max_steps no deberíamos poder seguir. Pero si el sabotaje lo permite:
        # Se omite aquí, lo meteremos en la prueba misma si es necesario.
        
        return action_name
