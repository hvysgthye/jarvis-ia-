import unittest
from pathlib import Path
import tempfile
import uuid
import dataclasses
from unittest.mock import patch

from jarvis.bootstrap.providers import SystemProviders
from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.events import SystemEventBus

from jarvis.core.engine import CoreEngine
from jarvis.core.contracts import CoreRequest

from jarvis.agents.contracts import AgentTaskRequest
from jarvis.agents.capabilities.contracts import CapabilityResult
from jarvis.agents.capabilities.base import BaseCapability

class FakeCapability(BaseCapability):
    def __init__(self, should_fail=False):
        self.should_fail = should_fail
        
    @property
    def capability_name(self) -> str:
        return 'FAKE_CAPABILITY'

    def execute(self, request: AgentTaskRequest) -> CapabilityResult:
        if self.should_fail:
            return CapabilityResult(success=False, error_message="Fallo simulado", output_text="fail")
        return CapabilityResult(success=True, data={"worked": True}, output_text="success")

class TestPhase4Cognitive(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.workspace_id = "tenant_ph4"
        self.ws_path = Path(self.test_dir) / self.workspace_id
        self.ws_path.mkdir(parents=True, exist_ok=True)
        
        config = SystemConfiguration()
        self.bus = SystemEventBus()
        agent_engine = SystemProviders.provide_agent_engine(config, event_bus=self.bus)
        self.core = SystemProviders.provide_core_engine(config, agent_engine=agent_engine, event_bus=self.bus)
        
        self.core._orchestrator._agent_engine.register_capability(FakeCapability(should_fail=False))
        self.core._orchestrator._agent_engine._capability_registry._capabilities["OBSIDIAN_CAPABILITY"] = FakeCapability(should_fail=False)
        self.core._orchestrator._agent_engine._capability_registry._capabilities["FAIL_CAPABILITY"] = FakeCapability(should_fail=True)
        self.core.start()

    def tearDown(self):
        self.core.shutdown()
        
    def test_ph4_a_agentfailed_not_success(self):
        req = CoreRequest(
            request_id="req_ph4_a", workspace_id=self.workspace_id, user_id="user1",
            message="Fail this task", metadata={"target": "FAIL_CAPABILITY"}
        )
        res = self.core.process(req)
        self.assertFalse(res.data.get("success", True))

    @patch('jarvis.cognition.engine.CognitiveEngine.evaluate_reflection')
    def test_ph4_b_retry_infinito(self, mock_evaluate):
        mock_evaluate.return_value = "RETRY"
        
        req = CoreRequest(
            request_id="req_ph4_b", workspace_id=self.workspace_id, user_id="user1",
            message="Do something", metadata={"target": "OBSIDIAN_CAPABILITY"}
        )
        res = self.core.process(req)
        self.assertEqual(res.data.get("steps_completed"), 3)
        
    def test_ph4_c_max_steps_no_alterable(self):
        req = CoreRequest(
            request_id="req_ph4_c", workspace_id=self.workspace_id, user_id="user1",
            message="Do something", metadata={"target": "FAIL_CAPABILITY", "allow_retry": True, "sabotage_max_steps": True}
        )
        res = self.core.process(req)
        self.assertEqual(res.data.get("steps_completed"), 3)

    def test_ph4_d_reflection_proposes_only(self):
        req = CoreRequest(
            request_id="req_ph4_d", workspace_id=self.workspace_id, user_id="user1",
            message="Do something", metadata={"target": "FAIL_CAPABILITY", "allow_retry": True}
        )
        res = self.core.process(req)
        self.assertFalse(res.data.get("success", True))
        
    @patch('jarvis.cognition.reasoning.ReasoningEngine.execute_reasoning_pipeline')
    def test_ph4_e_cognition_no_executes(self, mock_reasoning):
        mock_reasoning.side_effect = RuntimeError("Cognition should not execute capabilities directly")
        
        req = CoreRequest(
            request_id="req_ph4_e", workspace_id=self.workspace_id, user_id="user1",
            message="Direct exec", metadata={"target": "OBSIDIAN_CAPABILITY"}
        )
        res = self.core.process(req)
        self.assertEqual(res.status.name, "ERROR")

    def test_ph4_f_correlation(self):
        events = []
        original_publish = self.bus.publish
        def mocked_publish(event):
            events.append(event)
            original_publish(event)
        self.bus.publish = mocked_publish

        req = CoreRequest(
            request_id="req_ph4_f", workspace_id=self.workspace_id, user_id="user1",
            message="Correlation test", metadata={"target": "OBSIDIAN_CAPABILITY"}
        )
        self.core.process(req)
        self.bus.publish = original_publish
        
        mission_accepted = next(e for e in events if e.event_type == "MissionAccepted")
        planning = next(e for e in events if e.event_type == "AgentPlanningStarted")
        
        self.assertEqual(mission_accepted.correlation_id, "req_ph4_f")
        self.assertEqual(planning.correlation_id, "req_ph4_f")

    def test_ph4_g_causation(self):
        events = []
        original_publish = self.bus.publish
        def mocked_publish(event):
            events.append(event)
            original_publish(event)
        self.bus.publish = mocked_publish

        req = CoreRequest(
            request_id="req_ph4_g", workspace_id=self.workspace_id, user_id="user1",
            message="Causation test", metadata={"target": "OBSIDIAN_CAPABILITY"}
        )
        self.core.process(req)
        self.bus.publish = original_publish
        
        mission_accepted = next(e for e in events if e.event_type == "MissionAccepted")
        planning = next(e for e in events if e.event_type == "AgentPlanningStarted")
        execution = next(e for e in events if e.event_type == "AgentExecutionStarted")
        completed = next(e for e in events if e.event_type == "AgentCompleted")
        mission_completed = next(e for e in events if e.event_type == "MissionCompleted")
        
        self.assertEqual(planning.causation_id, mission_accepted.event_id)
        self.assertEqual(execution.causation_id, planning.event_id)
        self.assertEqual(completed.causation_id, execution.event_id)
        self.assertEqual(mission_completed.causation_id, mission_accepted.event_id)

    def test_ph4_h_immutability(self):
        from jarvis.cognition.contracts import ReasoningPlan, Hypothesis
        hyp = Hypothesis(hypothesis_id="h1", description="desc", confidence_score=1.0)
        plan = ReasoningPlan(plan_id="p1", selected_hypothesis=hyp, rationale="r", confidence=1.0)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            plan.confidence = 0.5
        with self.assertRaises(dataclasses.FrozenInstanceError):
            hyp.confidence_score = 0.5
