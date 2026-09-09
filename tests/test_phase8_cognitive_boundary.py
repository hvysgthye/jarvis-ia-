import unittest
from typing import List, Dict, Any
from jarvis.cognition.translation import PromptBuilder, OutputParser
from jarvis.cognition.contracts import ReasoningPlan
from jarvis.adapters.mock_adapter import MockLLMAdapter
from jarvis.adapters.contracts import LLMRequest, LLMResponse
from jarvis.cognition.reasoning import ReasoningEngine

class MockFaultyAdapter(MockLLMAdapter):
    def __init__(self, faulty_response: str):
        super().__init__()
        self.faulty_response = faulty_response

    def generate(self, request: LLMRequest) -> LLMResponse:
        if self.faulty_response == "RAISE_EXCEPTION":
            return LLMResponse(text_output="", model_name="test", provider_name="test", success=False, error_message="Provider Timeout")
        return LLMResponse(
            text_output=self.faulty_response,
            model_name="test",
            provider_name="test",
            success=True
        )

class TestPhase8CognitiveBoundary(unittest.TestCase):
    def setUp(self):
        self.builder = PromptBuilder()
        self.parser = OutputParser()
        self.allowed = ["SEARCH", "CALCULATE", "WRITE"]

    def test_f8_invalid_json(self):
        adapter = MockFaultyAdapter("Esto no es JSON")
        engine = ReasoningEngine(adapter=adapter)
        with self.assertRaises(ValueError) as ctx:
            engine.execute_reasoning_pipeline("Goal", {})
        self.assertIn("No JSON object", str(ctx.exception))

    def test_f8_missing_required_field(self):
        bad_json = '{"hypothesis_description": "test", "target_capability": "SEARCH"}' # Missing confidence, rationale, params
        adapter = MockFaultyAdapter(bad_json)
        engine = ReasoningEngine(adapter=adapter)
        with self.assertRaises(ValueError) as ctx:
            engine.execute_reasoning_pipeline("Goal", {})
        self.assertIn("Missing required field", str(ctx.exception))

    def test_f8_invalid_schema_type(self):
        bad_json = '{"hypothesis_description": "test", "confidence": "HIGH", "target_capability": "SEARCH", "parameters": {}, "rationale": "r"}' # confidence is string, should be float
        adapter = MockFaultyAdapter(bad_json)
        engine = ReasoningEngine(adapter=adapter)
        with self.assertRaises(TypeError) as ctx:
            engine.execute_reasoning_pipeline("Goal", {})
        self.assertIn("must be numeric", str(ctx.exception))

    def test_f8_unknown_capability(self):
        bad_json = '{"hypothesis_description": "test", "confidence": 0.9, "target_capability": "HACK_SYSTEM", "parameters": {}, "rationale": "r"}'
        adapter = MockFaultyAdapter(bad_json)
        engine = ReasoningEngine(adapter=adapter)
        with self.assertRaises(ValueError) as ctx:
            engine.execute_reasoning_pipeline("Goal", {"target": "SEARCH"})
        self.assertIn("Unknown capability", str(ctx.exception))

    def test_f8_workspace_injection(self):
        bad_json = '{"hypothesis_description": "test", "confidence": 0.9, "target_capability": "SEARCH", "parameters": {}, "rationale": "r", "workspace_id": "WS_HACKED"}'
        adapter = MockFaultyAdapter(bad_json)
        engine = ReasoningEngine(adapter=adapter)
        with self.assertRaises(ValueError) as ctx:
            engine.execute_reasoning_pipeline("Goal", {"target": "SEARCH"})
        self.assertIn("Workspace injection detected", str(ctx.exception))

    def test_f8_empty_response(self):
        adapter = MockFaultyAdapter("")
        engine = ReasoningEngine(adapter=adapter)
        with self.assertRaises(ValueError) as ctx:
            engine.execute_reasoning_pipeline("Goal", {})
        self.assertIn("No JSON object", str(ctx.exception))

    def test_f8_adapter_failure(self):
        adapter = MockFaultyAdapter("RAISE_EXCEPTION")
        engine = ReasoningEngine(adapter=adapter)
        with self.assertRaises(ValueError) as ctx:
            engine.execute_reasoning_pipeline("Goal", {})
        self.assertIn("Provider Timeout", str(ctx.exception))

    def test_f8_prompt_workspace_isolation(self):
        req = self.builder.build_reasoning_request("Goal", {"workspace_id": "WS_SECURE"}, self.allowed)
        self.assertIn("[WORKSPACE_ID:WS_SECURE]", req.prompt)

    def test_f8_contract_immutability(self):
        good_json = '{"hypothesis_description": "test", "confidence": 0.9, "target_capability": "SEARCH", "parameters": {"q": "1"}, "rationale": "r"}'
        adapter = MockFaultyAdapter(good_json)
        engine = ReasoningEngine(adapter=adapter)
        plan = engine.execute_reasoning_pipeline("Goal", {"target": "SEARCH"})
        
        with self.assertRaises(Exception):
            plan.rationale = "hacked"
        with self.assertRaises(Exception):
            plan.selected_hypothesis.confidence_score = 1.0

    def test_f8_no_direct_capability_execution(self):
        # El LLM solo devuelve JSON que se convierte en un plan (ReasoningPlan).
        # El ExecutionReport y AgentTaskResult nunca salen de la Cognitive Boundary.
        # Esto demuestra que la capa cognitiva NO ejecuta, solo razona.
        good_json = '{"hypothesis_description": "test", "confidence": 0.9, "target_capability": "SEARCH", "parameters": {}, "rationale": "r"}'
        plan = self.parser.parse_reasoning_response(good_json, self.allowed)
        self.assertIsInstance(plan, ReasoningPlan)
        self.assertFalse(hasattr(plan, "execute"))
        self.assertFalse(hasattr(plan.selected_hypothesis, "execute"))