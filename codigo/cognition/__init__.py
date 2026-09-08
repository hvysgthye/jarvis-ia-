"""
Subpaquete de Cognición Inteligente (codigo/cognition/).
Fase IV — Programa A.
"""

from .contracts import Observation, Hypothesis, ReasoningPlan, CritiqueResult, ReflectionReport
from .reasoning import ReasoningEngine, GoalAnalyzer, HypothesisGenerator, StrategySelector, DecisionEngine
from .reflection import ReflectionEngine, InternalCritic
from .engine import CognitiveEngine

__all__ = [
    "Observation",
    "Hypothesis",
    "ReasoningPlan",
    "CritiqueResult",
    "ReflectionReport",
    "ReasoningEngine",
    "GoalAnalyzer",
    "HypothesisGenerator",
    "StrategySelector",
    "DecisionEngine",
    "ReflectionEngine",
    "InternalCritic",
    "CognitiveEngine",
]
