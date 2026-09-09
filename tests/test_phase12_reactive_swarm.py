import unittest
import time
from unittest.mock import patch
from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.container import DependencyContainer
from jarvis.core.contracts import ExecutionPlan, EnrichedContext
from jarvis.agents import ExecutionContext

class TestPhase12ReactiveSwarm(unittest.TestCase):
    def setUp(self):
        from jarvis.events.workspace_registry import WorkspaceRegistry
        WorkspaceRegistry._authorized_workspaces.add('ws_swarm')
        config = SystemConfiguration.default()
        self.container = DependencyContainer.build_default(config)
        self.core = self.container.resolve("CoreEngine")
        self.bus = self.container.resolve("SystemEventBus")
        
        # Test agent that just sleeps
        from jarvis.agents import BaseAgent, AgentTaskRequest, AgentTaskResult
        class SlowAgent(BaseAgent):
            @property
            def agent_type(self) -> str: return "slow_agent"
            @property
            def system_prompt(self) -> str: return "Slow"
            def execute_task(self, req: AgentTaskRequest) -> AgentTaskResult:
                time.sleep(2.0)
                from jarvis.agents import AgentTaskResult, ExecutionReport
                return AgentTaskResult(
                    task_id=req.task_id, mission_id=req.mission_id,
                    success=True, status_name="COMPLETED",
                    execution_report=ExecutionReport(report_id="1", task_id=req.task_id, mission_id=req.mission_id, agent_type="slow_agent", total_steps_executed=1)
                )
                
        self.core._orchestrator._agent_engine.register_agent(SlowAgent('slow_agent', 'Slow', 'Slow Agent'))
        
        # Override reasoning to select slow_agent
        from jarvis.cognition.contracts import ReasoningPlan, Hypothesis
        class MockReasoning:
            def execute_reasoning_pipeline(self, *args, **kwargs):
                return ReasoningPlan(
                    plan_id="p1", 
                    selected_hypothesis=Hypothesis("h1", "description", 1.0, "slow_agent", {}),
                    rationale='Testing',
                    confidence=1.0
                )
                
        self.core._orchestrator._swarm_orch.cognitive.reasoning = MockReasoning()

    def tearDown(self):
        from jarvis.events.workspace_registry import WorkspaceRegistry
        if 'ws_swarm' in WorkspaceRegistry._authorized_workspaces:
            WorkspaceRegistry._authorized_workspaces.remove('ws_swarm')
        self.bus.stop()

    def test_f12_i_swarm_no_blocking(self):
        """F12-I: Swarm reactivo despacha y retorna instantaneamente sin ocupar el EventBus."""
        plan = ExecutionPlan(
            plan_id="plan_swarm",
            intent=None,
            assigned_target="some_target",
            strategy="swarm"
        )
        context = EnrichedContext(
            workspace_id="ws_swarm",
            user_id="user1",
            session_metadata={"use_swarm": True}
        )
        
        t0 = time.time()
        res = self.core._orchestrator.execute_plan(plan, context)
        dt = time.time() - t0
        
        # Execute plan should return VERY FAST because it's asynchronous now!
        self.assertLess(dt, 1.0, "CoreEngine blocking! Swarm is not reactive.")
        self.assertTrue(res.success)
        self.assertEqual(res.data['swarm_summary'], 'Mision de Swarm despachada asincronamente.')
        
        # The background execution will complete later
        time.sleep(2.5) # Let the slow agent finish
        
if __name__ == "__main__":
    unittest.main()