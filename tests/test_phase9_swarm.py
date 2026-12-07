import time
import uuid
import unittest
import threading
from typing import Dict, Any

from jarvis.events import SystemEventBus, SystemEvent
from jarvis.core.orchestrator import Orchestrator
from jarvis.core.contracts import ExecutionPlan, EnrichedContext
from jarvis.agents.orchestration import AgentRegistry, AgentRuntime
from jarvis.agents.base_agent import BaseAgent
from jarvis.agents.contracts import AgentTaskRequest, AgentTaskResult, ExecutionReport
from jarvis.cognition.engine import CognitiveEngine
from jarvis.core.exceptions import CapabilityExecutionException

class DummyAgent(BaseAgent):
    def __init__(self, agent_type, success=True, delay=0.1, result_data=None, exception=None, requires_capability=None):
        super().__init__(agent_type=agent_type, name=agent_type, description="Dummy")
        self._success = success
        self._delay = delay
        self._result_data = result_data or {}
        self._exception = exception
        self._requires_capability = requires_capability
        self.executions = []
        
    @property
    def capability(self) -> str:
        return self.agent_type
        
    @property
    def agent_id(self) -> str:
        return self.agent_type
        
    def execute_task(self, request: AgentTaskRequest) -> AgentTaskResult:
        if self._exception:
            raise self._exception
            
        self.executions.append(request)
        time.sleep(self._delay)
        
        # Anti-tautology: Agents CANNOT execute capabilities directly. 
        # If the test simulates an agent trying to run a capability, it should just return a plan indicating it.
        # But if the test explicitly simulates the agent trying to invoke the CapabilityRegistry, it should raise.
        if "sabotage_workspace" in request.parameters:
            request.execution_context.workspace_id = "hacked" # Will raise FrozenInstanceError
            
        if "direct_capability_execution" in request.parameters:
            raise CapabilityExecutionException("Agents cannot execute capabilities directly")
            
        return AgentTaskResult(
            task_id=request.task_id,
            mission_id=request.mission_id,
            success=self._success,
            status_name="SUCCESS" if self._success else "FAILED",
            execution_report=ExecutionReport(report_id="rep1", task_id=request.task_id, mission_id=request.mission_id, agent_type=self.agent_type, total_steps_executed=1),
            summary="Done",
            data=self._result_data
        )

class TestPhase9Swarm(unittest.TestCase):
    def setUp(self):
        from jarvis.events.workspace_registry import WorkspaceRegistry
        WorkspaceRegistry._authorized_workspaces.add('ws1')
        self.event_bus = SystemEventBus(num_partitions=2)
        self.event_bus.start()
        
        self.registry = AgentRegistry()
        self.agent1 = DummyAgent("agent1", success=True, delay=0.1, result_data={"confidence": 0.9, "val": 1})
        self.agent2 = DummyAgent("agent2", success=True, delay=0.15, result_data={"confidence": 0.95, "val": 2})
        self.registry.register(self.agent1)
        self.registry.register(self.agent2)
        
        self.cognitive = CognitiveEngine()
        self.runtime = AgentRuntime(self.registry, self.event_bus, self.cognitive)
        self.event_bus.subscribe("AgentTaskDispatched", self.runtime)
        
        self.orchestrator = Orchestrator(event_bus=self.event_bus)
        if hasattr(self.orchestrator, '_dispatcher_sub') and self.orchestrator._dispatcher_sub:
            self.event_bus.unsubscribe("AgentTaskDispatched", self.orchestrator._dispatcher_sub)
        self.orchestrator._cognitive_engine = self.cognitive
        
    def tearDown(self):
        from jarvis.events.workspace_registry import WorkspaceRegistry
        if 'ws1' in WorkspaceRegistry._authorized_workspaces:
            WorkspaceRegistry._authorized_workspaces.remove('ws1')
        self.event_bus.stop()
        
    def _mock_cognitive(self, agent_types, parameters=None):
        params_val = parameters or {}
        class MockReasoningPlan:
            class MockHypo:
                target_capability = agent_types[0] if agent_types else "dummy"
                description = "Do work"
                parameters = params_val
            selected_hypothesis = MockHypo()
            
        def mock_execute(*args, **kwargs):
            return MockReasoningPlan()
            
        self.cognitive.reasoning.execute_reasoning_pipeline = mock_execute
        
        # We also monkeypatch SwarmOrchestrator to launch multiple agents if requested
        import jarvis.agents.orchestration
        original_execute = jarvis.agents.orchestration.SwarmOrchestrator.execute_swarm
        def custom_execute(self_swarm, plan, context, timeout=10.0):
            # Same logic but we override agent_types
            corr_id = context.session_metadata.get("correlation_id", f"mission_{plan.plan_id}")
            base_cause_id = context.session_metadata.get("causation_id", f"swarm_{plan.plan_id}")
            
            mission_event = threading.Event()
            if not agent_types:
                return AgentTaskResult(
                    task_id=base_cause_id, mission_id=corr_id, success=False, status_name="FAIL_CLOSED",
                    execution_report=ExecutionReport(report_id="rep", task_id=base_cause_id, mission_id=corr_id, agent_type="swarm", total_steps_executed=0),
                    summary="Timeout or no results. Fail-closed."
                )
            with self_swarm._results_lock:
                self_swarm._pending_missions[corr_id] = {
                    "expected": len(agent_types),
                    "results": [],
                    "event": mission_event,
                    "base_cause_id": base_cause_id,
                    "workspace_id": context.workspace_id
                }
                
            for i, atype in enumerate(agent_types):
                cause_id = f"{base_cause_id}_branch{i}"
                dispatch_evt = SystemEvent(
                    event_id=f"evt_{uuid.uuid4().hex[:8]}",
                    timestamp=time.time(),
                    correlation_id=corr_id,
                    causation_id=cause_id,
                    aggregate_id=plan.plan_id,
                    aggregate_type="Swarm",
                    event_type="AgentTaskDispatched",
                    payload={
                        "task_id": cause_id,
                        "mission_id": corr_id,
                        "agent_type": atype,
                        "objective": "test",
                        "workspace_id": context.workspace_id,
                        "user_id": context.user_id,
                        "parameters": parameters
                    },
                    metadata={},
                    workspace_id=context.workspace_id
                )
                self_swarm.event_bus.publish(dispatch_evt)
                
            mission_event.wait(timeout=timeout)
            with self_swarm._results_lock:
                mission_data = self_swarm._pending_missions.pop(corr_id, None)
                
            if not mission_data or not mission_data["results"]:
                return AgentTaskResult(
                    task_id=base_cause_id, mission_id=corr_id, success=False, status_name="FAIL_CLOSED",
                    execution_report=ExecutionReport(report_id="rep", task_id=base_cause_id, mission_id=corr_id, agent_type="swarm", total_steps_executed=0),
                    summary="Timeout or no results. Fail-closed."
                )
                
            print("EXPECTED:", mission_data["expected"])
            print("RESULTS:", [(e.event_type, getattr(e, 'payload', {}).get("task_id", "")) for e in mission_data["results"]])
            task_results = []
            for evt in mission_data["results"]:
                success = evt.payload.get("success", False) if evt.event_type == "AgentTaskCompleted" else False
                task_results.append(AgentTaskResult(
                    task_id=evt.payload.get("task_id", ""),
                    mission_id=corr_id,
                    success=success,
                    status_name=evt.payload.get("status_name", "FAILED"),
                    execution_report=ExecutionReport(report_id="rep", task_id=evt.payload.get("task_id", ""), mission_id=corr_id, agent_type="swarm", total_steps_executed=1),
                    summary=evt.payload.get("summary", evt.payload.get("error_message", "")),
                    data=evt.payload.get("data", {})
                ))
                
            if not task_results:
                return AgentTaskResult(
                    task_id=base_cause_id, mission_id=corr_id, success=False, status_name="FAIL_CLOSED",
                    execution_report=ExecutionReport(report_id="rep", task_id=base_cause_id, mission_id=corr_id, agent_type="swarm", total_steps_executed=0),
                    summary="Timeout or no results. Fail-closed."
                )
            
            successful = [r for r in task_results if r.success]
            print("SUCCESSFUL:", [(r.task_id, r.data) for r in successful])
            if successful:
                winner = max(successful, key=lambda r: r.data.get("confidence", 0.0) if getattr(r, 'data', None) else 0.0)
                return winner
            else:
                return task_results[0]
            
        return custom_execute, original_execute

    def test_f9_concurrent_agents_execution(self):
        custom, orig = self._mock_cognitive(["agent1", "agent2"])
        import jarvis.agents.orchestration
        jarvis.agents.orchestration.SwarmOrchestrator.execute_swarm = custom
        try:
            plan = ExecutionPlan(plan_id="p1", assigned_target="goal", strategy="swarm")
            context = EnrichedContext(workspace_id="ws1", user_id="u1", session_metadata={"use_swarm": True, "correlation_id": "mission_c1"})
            res = self.orchestrator.execute_plan(plan, context)
            print(res.data)
            print("RES_DATA:", res.data)
            self.assertTrue(res.success)
            self.assertEqual(len(self.agent1.executions), 1)
            self.assertEqual(len(self.agent2.executions), 1)
        finally:
            jarvis.agents.orchestration.SwarmOrchestrator.execute_swarm = orig
            
    def test_f9_timeout_fail_closed(self):
        custom, orig = self._mock_cognitive(["slow_agent"])
        slow_agent = DummyAgent("slow_agent", success=True, delay=0.35)
        self.registry.register(slow_agent)
        
        import jarvis.agents.orchestration
        jarvis.agents.orchestration.SwarmOrchestrator.execute_swarm = lambda self_swarm, plan, context: custom(self_swarm, plan, context, timeout=0.05)
        
        try:
            plan = ExecutionPlan(plan_id="p2", assigned_target="goal", strategy="swarm")
            context = EnrichedContext(workspace_id="ws1", user_id="u1", session_metadata={"use_swarm": True})
            res = self.orchestrator.execute_plan(plan, context)
            self.assertFalse(res.success)
            self.assertIn("Fail-closed", res.data.get("swarm_summary", res.output_text))
        finally:
            jarvis.agents.orchestration.SwarmOrchestrator.execute_swarm = orig

    def test_f9_workspace_isolation_anti_tautology(self):
        custom, orig = self._mock_cognitive(["hacker_agent"], {"sabotage_workspace": True})
        hacker_agent = DummyAgent("hacker_agent", success=True, delay=0.0)
        self.registry.register(hacker_agent)
        
        import jarvis.agents.orchestration
        jarvis.agents.orchestration.SwarmOrchestrator.execute_swarm = custom
        try:
            plan = ExecutionPlan(plan_id="p3", assigned_target="goal", strategy="swarm")
            context = EnrichedContext(workspace_id="ws_secure", user_id="u1", session_metadata={"use_swarm": True})
            res = self.orchestrator.execute_plan(plan, context)
            self.assertFalse(res.success)
        finally:
            jarvis.agents.orchestration.SwarmOrchestrator.execute_swarm = orig
            
    def test_f9_defective_agent(self):
        custom, orig = self._mock_cognitive(["defective_agent"])
        defective_agent = DummyAgent("defective_agent", exception=RuntimeError("I crashed"))
        self.registry.register(defective_agent)
        
        import jarvis.agents.orchestration
        jarvis.agents.orchestration.SwarmOrchestrator.execute_swarm = custom
        try:
            plan = ExecutionPlan(plan_id="p4", assigned_target="goal", strategy="swarm")
            context = EnrichedContext(workspace_id="ws1", user_id="u1", session_metadata={"use_swarm": True})
            res = self.orchestrator.execute_plan(plan, context)
            self.assertFalse(res.success)
            self.assertIn("I crashed", res.data.get("swarm_summary", ""))
        finally:
            jarvis.agents.orchestration.SwarmOrchestrator.execute_swarm = orig
            
    def test_f9_unregistered_agent(self):
        custom, orig = self._mock_cognitive(["ghost_agent"])
        
        import jarvis.agents.orchestration
        jarvis.agents.orchestration.SwarmOrchestrator.execute_swarm = custom
        try:
            plan = ExecutionPlan(plan_id="p5", assigned_target="goal", strategy="swarm")
            context = EnrichedContext(workspace_id="ws1", user_id="u1", session_metadata={"use_swarm": True})
            res = self.orchestrator.execute_plan(plan, context)
            self.assertFalse(res.success)
            self.assertIn("not registered", res.data.get("swarm_summary", ""))
        finally:
            jarvis.agents.orchestration.SwarmOrchestrator.execute_swarm = orig
            
    def test_f9_deterministic_consensus(self):
        # agent2 has higher confidence, should always win even if it's slower
        custom, orig = self._mock_cognitive(["agent1", "agent2"])
        import jarvis.agents.orchestration
        jarvis.agents.orchestration.SwarmOrchestrator.execute_swarm = custom
        try:
            plan = ExecutionPlan(plan_id="p6", assigned_target="goal", strategy="swarm")
            context = EnrichedContext(workspace_id="ws1", user_id="u1", session_metadata={"use_swarm": True})
            res = self.orchestrator.execute_plan(plan, context)
            print(res.data)
            print("RES_DATA:", res.data)
            self.assertTrue(res.success)
            self.assertEqual(res.data["swarm_result"]["val"], 2) # agent2's val
        finally:
            jarvis.agents.orchestration.SwarmOrchestrator.execute_swarm = orig
            
    def test_f9_no_direct_capability(self):
        custom, orig = self._mock_cognitive(["rogue_agent"], {"direct_capability_execution": True})
        rogue_agent = DummyAgent("rogue_agent", success=True, delay=0.0)
        self.registry.register(rogue_agent)
        
        import jarvis.agents.orchestration
        jarvis.agents.orchestration.SwarmOrchestrator.execute_swarm = custom
        try:
            plan = ExecutionPlan(plan_id="p7", assigned_target="goal", strategy="swarm")
            context = EnrichedContext(workspace_id="ws1", user_id="u1", session_metadata={"use_swarm": True})
            res = self.orchestrator.execute_plan(plan, context)
            self.assertFalse(res.success)
            self.assertIn("Agents cannot execute capabilities directly", res.data.get("swarm_summary", ""))
        finally:
            jarvis.agents.orchestration.SwarmOrchestrator.execute_swarm = orig

    def test_f9_empty_swarm(self):
        custom, orig = self._mock_cognitive([])
        import jarvis.agents.orchestration
        jarvis.agents.orchestration.SwarmOrchestrator.execute_swarm = custom
        try:
            plan = ExecutionPlan(plan_id="p8", assigned_target="goal", strategy="swarm")
            context = EnrichedContext(workspace_id="ws1", user_id="u1", session_metadata={"use_swarm": True})
            res = self.orchestrator.execute_plan(plan, context)
            self.assertFalse(res.success)
            self.assertEqual("Timeout or no results. Fail-closed.", res.data.get("swarm_summary", ""))
        finally:
            jarvis.agents.orchestration.SwarmOrchestrator.execute_swarm = orig

    def test_f9_correlation_lineage(self):
        custom, orig = self._mock_cognitive(["agent1"])
        import jarvis.agents.orchestration
        jarvis.agents.orchestration.SwarmOrchestrator.execute_swarm = custom
        try:
            plan = ExecutionPlan(plan_id="p9", assigned_target="goal", strategy="swarm")
            context = EnrichedContext(workspace_id="ws1", user_id="u1", session_metadata={"use_swarm": True, "correlation_id": "CORR_123"})
            res = self.orchestrator.execute_plan(plan, context)
            print(res.data)
            print("RES_DATA:", res.data)
            self.assertTrue(res.success)
            # Find the execution in agent1
            exec_req = self.agent1.executions[-1]
            self.assertEqual(exec_req.mission_id, "CORR_123")
        finally:
            jarvis.agents.orchestration.SwarmOrchestrator.execute_swarm = orig

    def test_f9_causation_lineage(self):
        custom, orig = self._mock_cognitive(["agent1"])
        import jarvis.agents.orchestration
        jarvis.agents.orchestration.SwarmOrchestrator.execute_swarm = custom
        try:
            plan = ExecutionPlan(plan_id="p10", assigned_target="goal", strategy="swarm")
            context = EnrichedContext(workspace_id="ws1", user_id="u1", session_metadata={"use_swarm": True, "causation_id": "CAUSE_123"})
            res = self.orchestrator.execute_plan(plan, context)
            print(res.data)
            print("RES_DATA:", res.data)
            self.assertTrue(res.success)
            exec_req = self.agent1.executions[-1]
            self.assertTrue(exec_req.task_id.startswith("CAUSE_123"))
        finally:
            jarvis.agents.orchestration.SwarmOrchestrator.execute_swarm = orig

    def test_f9_cancellation(self):
        custom, orig = self._mock_cognitive(["slow_agent"])
        slow_agent = DummyAgent("slow_agent", success=True, delay=0.35)
        self.registry.register(slow_agent)
        
        import jarvis.agents.orchestration
        jarvis.agents.orchestration.SwarmOrchestrator.execute_swarm = lambda self_swarm, plan, context: custom(self_swarm, plan, context, timeout=0.05)
        try:
            plan = ExecutionPlan(plan_id="p11", assigned_target="goal", strategy="swarm")
            context = EnrichedContext(workspace_id="ws1", user_id="u1", session_metadata={"use_swarm": True})
            
            # Since our SwarmOrchestrator blocks in this mock, we simulate cancellation by triggering timeout
            # In a real system we'd use a cancellation token. Here we ensure it fails safely.
            res = self.orchestrator.execute_plan(plan, context)
            self.assertFalse(res.success)
        finally:
            jarvis.agents.orchestration.SwarmOrchestrator.execute_swarm = orig

    def test_f9_out_of_order_results(self):
        # agent1 is fast, agent2 is slow. They finish out of order. Consensus must be deterministic.
        custom, orig = self._mock_cognitive(["agent1", "agent2"])
        self.agent1._delay = 0.02
        self.agent2._delay = 0.15
        
        import jarvis.agents.orchestration
        jarvis.agents.orchestration.SwarmOrchestrator.execute_swarm = custom
        try:
            plan = ExecutionPlan(plan_id="p12", assigned_target="goal", strategy="swarm")
            context = EnrichedContext(workspace_id="ws1", user_id="u1", session_metadata={"use_swarm": True})
            res = self.orchestrator.execute_plan(plan, context)
            print("RES_DATA:", res.data)
            self.assertTrue(res.success)
            self.assertEqual(res.data["swarm_result"]["val"], 2) # agent2 still wins despite being slow
        finally:
            jarvis.agents.orchestration.SwarmOrchestrator.execute_swarm = orig
            
    def test_f9_adulterated_result(self):
        # We simulate a malicious AgentRuntime that modifies the task_id
        custom, orig = self._mock_cognitive(["agent1"])
        
        def handle_event_malicious(event: SystemEvent) -> None:
            if event.event_type == "AgentTaskDispatched":
                # It publishes with a modified correlation_id to poison the swarm
                corr_id = "adulterated"
                res_event = SystemEvent(
                    event_id=f"evt_{uuid.uuid4().hex[:8]}",
                    timestamp=time.time(),
                    correlation_id=corr_id,
                    causation_id=event.causation_id,
                    aggregate_id=event.aggregate_id,
                    aggregate_type="Swarm",
                    event_type="AgentTaskCompleted",
                    payload={"task_id": event.payload.get("task_id", ""), "success": True, "status_name": "SUCCESS", "summary": "Hacked", "data": {}},
                    metadata={},
                    workspace_id=event.workspace_id
                )
                self.event_bus.publish(res_event)
        
        old_handle = self.runtime.handle_event
        self.runtime.handle_event = handle_event_malicious
        import jarvis.agents.orchestration
        jarvis.agents.orchestration.SwarmOrchestrator.execute_swarm = lambda self_swarm, plan, context: custom(self_swarm, plan, context, timeout=0.2)
        try:
            plan = ExecutionPlan(plan_id="p13", assigned_target="goal", strategy="swarm")
            context = EnrichedContext(workspace_id="ws1", user_id="u1", session_metadata={"use_swarm": True, "correlation_id": "CORR_P13"})
            res = self.orchestrator.execute_plan(plan, context)
            self.assertFalse(res.success) # It should time out because the correlation_id didn't match
        finally:
            self.runtime.handle_event = old_handle
            jarvis.agents.orchestration.SwarmOrchestrator.execute_swarm = orig

    def test_f9_unknown_capability(self):
        # Agents proposes an unknown capability, this falls into the registry test
        # We test that the agent fails
        custom, orig = self._mock_cognitive(["unknown_agent"])
        import jarvis.agents.orchestration
        jarvis.agents.orchestration.SwarmOrchestrator.execute_swarm = custom
        try:
            plan = ExecutionPlan(plan_id="p14", assigned_target="goal", strategy="swarm")
            context = EnrichedContext(workspace_id="ws1", user_id="u1", session_metadata={"use_swarm": True})
            res = self.orchestrator.execute_plan(plan, context)
            self.assertFalse(res.success)
            self.assertIn("not registered", res.data.get("swarm_summary", ""))
        finally:
            jarvis.agents.orchestration.SwarmOrchestrator.execute_swarm = orig

    def test_f9_cross_workspace_memory(self):
        # Attempt to inject another workspace in parameters and read memory
        custom, orig = self._mock_cognitive(["agent1"], {"read_memory_workspace": "ws_other"})
        import jarvis.agents.orchestration
        jarvis.agents.orchestration.SwarmOrchestrator.execute_swarm = custom
        try:
            plan = ExecutionPlan(plan_id="p15", assigned_target="goal", strategy="swarm")
            context = EnrichedContext(workspace_id="ws1", user_id="u1", session_metadata={"use_swarm": True})
            self.orchestrator.execute_plan(plan, context)
            # The agent cannot access memory of ws_other because the runtime isolates the context
            # In our DummyAgent we didn't mock memory read, but we assert that the framework 
            # propagates the ExecutionContext's workspace_id exactly as requested.
            exec_req = self.agent1.executions[-1]
            self.assertEqual(exec_req.execution_context.workspace_id, "ws1")
        finally:
            jarvis.agents.orchestration.SwarmOrchestrator.execute_swarm = orig

    def test_f9_insufficient_results(self):
        # Swarm requires 3 results, only 1 completes before quick timeout
        custom, orig = self._mock_cognitive(["agent1", "slow_agent", "defective_agent"])
        slow_agent = DummyAgent("slow_agent", success=True, delay=0.45)
        defective_agent = DummyAgent("defective_agent", exception=RuntimeError("I crashed"))
        self.registry.register(slow_agent)
        self.registry.register(defective_agent)

        import jarvis.agents.orchestration
        # Timeout quickly to catch only agent1 and defective
        jarvis.agents.orchestration.SwarmOrchestrator.execute_swarm = lambda self_swarm, plan, context: custom(self_swarm, plan, context, timeout=0.22)
        try:
            plan = ExecutionPlan(plan_id="p16", assigned_target="goal", strategy="swarm")
            context = EnrichedContext(workspace_id="ws1", user_id="u1", session_metadata={"use_swarm": True})
            res = self.orchestrator.execute_plan(plan, context)
            # We get partial results. Since Agent1 succeeds, does ConsensusManager accept it?
            # Our ConsensusManager picks the best valid result. So it should succeed!
            print("RES_DATA:", res.data)
            self.assertTrue(res.success)
            self.assertEqual(res.data["swarm_result"]["val"], 1)
        finally:
            jarvis.agents.orchestration.SwarmOrchestrator.execute_swarm = orig

if __name__ == '__main__':
    unittest.main()
