import uuid
from typing import Any, Dict, List, Optional
from .contracts import Hypothesis, ReasoningPlan
from .translation import PromptBuilder, OutputParser
from jarvis.adapters.mock_adapter import MockLLMAdapter

class GoalAnalyzer:
    """Analizador de objetivos para descomponer el proposito en premisas."""
    def analyze_goal(self, goal: str) -> Dict[str, Any]:
        return {
            "goal": goal,
            "complexity": "medium" if len(goal.split()) > 5 else "low",
            "keywords": [w.lower() for w in goal.split() if len(w) > 3]
        }

class HypothesisGenerator:
    """Generador de hipotesis tacticas alternativas."""
    def generate_hypotheses(self, target_goal: Any, context_data: Optional[Dict[str, Any]] = None) -> List[Hypothesis]:
        if isinstance(target_goal, dict):
            context_data = context_data or target_goal
            target_goal = target_goal.get("goal", "UNKNOWN")
        context_data = context_data or {}
        target_cap = context_data.get("target", "UNKNOWN")
        
        h1 = Hypothesis(
            hypothesis_id=f"hyp_{uuid.uuid4().hex[:8]}",
            description=f"Estrategia directa basada en herramientas para '{target_goal}'",
            confidence_score=0.85,
            target_capability=target_cap,
            parameters=context_data.get("parameters", {}),
            required_steps=["Ejecutar capability principal"]
        )
        h2 = Hypothesis(
            hypothesis_id=f"hyp_{uuid.uuid4().hex[:8]}",
            description=f"Estrategia reflexiva multagente para '{target_goal}'",
            confidence_score=0.75,
            required_steps=["Descomponer subtareas", "Consensuar agentes", "Validar resultado"]
        )
        return [h1, h2]

class StrategySelector:
    """Evaluador y selector de la mejor estrategia/hipotesis."""
    def select_best(self, hypotheses: List[Hypothesis]) -> Hypothesis:
        if not hypotheses:
            raise ValueError("No existen hipotesis para seleccionar.")
        return max(hypotheses, key=lambda h: h.confidence_score)

class DecisionEngine:
    """Motor final de decision deliberativa."""
    def make_decision(self, selected_hypothesis: Hypothesis, rationale: str) -> ReasoningPlan:
        return ReasoningPlan(
            plan_id=f"rplan_{uuid.uuid4().hex[:8]}",
            selected_hypothesis=selected_hypothesis,
            rationale=rationale,
            confidence=selected_hypothesis.confidence_score
        )

class ReasoningEngine:
    """Cerebro deliberativo ejecutor del pipeline de razonamiento. (ARB-8 Refactored)"""

    def __init__(self, adapter=None):
        self._prompt_builder = PromptBuilder()
        self._output_parser = OutputParser()
        self._adapter = adapter or MockLLMAdapter()
        # Mantenemos las dependencias antiguas inicializadas por si acaso 
        # (aunque execute_reasoning_pipeline ya no las usa)
        self._goal_analyzer = GoalAnalyzer()
        self._hyp_generator = HypothesisGenerator()
        self._strategy_selector = StrategySelector()
        self._decision_engine = DecisionEngine()

    def execute_reasoning_pipeline(self, target_goal: str, context_data: Optional[Dict[str, Any]] = None, workspace_id: str = "default") -> ReasoningPlan:
        context_data = context_data or {}

        raw_caps: List[Any] = []
        extra_caps = context_data.get("allowed_capabilities")
        if isinstance(extra_caps, (list, tuple, set)):
            raw_caps.extend(extra_caps)
        if context_data.get("target"):
            raw_caps.append(context_data["target"])
        if context_data.get("default_target"):
            raw_caps.append(context_data["default_target"])
        raw_caps.extend([
            "LLM_CAPABILITY",
            "MISSION_HEALTH_CHECK",
            "OBSIDIAN_CAPABILITY",
            "OS_TOOL_CAPABILITY",
            "WORKSPACE_FILE_READ",
        ])
        if getattr(self._adapter, "provider_name", "") not in ("gemini", "gemini_api", "ollama_local", "model_router"):
            raw_caps.extend([
                "FAKE_CAPABILITY",
                "FAIL_CAPABILITY",
                "UNKNOWN",
            ])

        allowed_caps: List[str] = []
        seen = set()
        for cap in raw_caps:
            if isinstance(cap, str) and cap and cap not in seen:
                seen.add(cap)
                allowed_caps.append(cap)

        ws_id = workspace_id if workspace_id != "default" else str(context_data.get("workspace_id") or "default")
        req = self._prompt_builder.build_reasoning_request(
            target_goal=target_goal,
            context_data=context_data,
            allowed_capabilities=allowed_caps,
            workspace_id=ws_id,
        )

        res = self._adapter.generate(req)

        if not res.success or res.error_message:
            raise ValueError(f"LLM Adapter failure: {res.error_message}")

        return self._output_parser.parse_reasoning_response(res.text_output, allowed_caps)