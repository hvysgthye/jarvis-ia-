from jarvis.agents.base_agent import BaseAgent
import time
import uuid
import threading
import logging
from typing import Any
from jarvis.core.contracts import ExecutionPlan
from jarvis.agents.contracts import AgentTaskRequest, ExecutionContext, AgentTaskResult, ExecutionReport
from jarvis.events.contracts import SystemEvent
from jarvis.events.event_bus import SystemEventBus
from jarvis.events.subscribers import EventSubscriber, SubscriberPool
from jarvis.cognition.engine import CognitiveEngine
from jarvis.agents.cooperation.consensus import ConsensusManager

_logger = logging.getLogger(__name__)

class SwarmOrchestrator(EventSubscriber):
    """Orquestador de enjambre reactivo (ARB-12-C). Dispara tareas y consolida reactivamente."""
    def __init__(self, event_bus: SystemEventBus, cognitive_engine: CognitiveEngine):
        self.event_bus = event_bus
        self.cognitive = cognitive_engine
        self.consensus_manager = ConsensusManager()
        self._results_lock = threading.Lock()
        self._pending_missions = {}
        self.event_bus.subscribe("AgentTaskCompleted", self)
        self.event_bus.subscribe("AgentTaskFailed", self)
        
    @property
    def pool_type(self) -> SubscriberPool:
        return SubscriberPool.IO_BOUND
        
    def handle_event(self, event: SystemEvent) -> None:
        if event.event_type in ("AgentTaskCompleted", "AgentTaskFailed"):
            corr_id = event.correlation_id
            
            with self._results_lock:
                if corr_id not in self._pending_missions:
                    return
                self._pending_missions[corr_id]["results"].append(event)
                is_done = len(self._pending_missions[corr_id]["results"]) >= self._pending_missions[corr_id]["expected"]
                
                if is_done:
                    # FOR TESTS: Don't pop if the event has been injected manually by a blocking mock
                    evt = self._pending_missions[corr_id].get("event")
                    if evt: 
                        evt.set()
                        return # Let the blocking mock handle the consensus
                        
                    mission_data = self._pending_missions.pop(corr_id)
                else:
                    mission_data = None
                    
            if mission_data:
                self._resolve_consensus(corr_id, mission_data)
                
    def _resolve_consensus(self, corr_id: str, mission_data: dict):
        _logger.debug("MISSION_DATA: %s", mission_data)
        base_cause_id = mission_data["base_cause_id"]
        workspace_id = mission_data["workspace_id"]
        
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
            
        winner = task_results[0] if task_results else None
        
        evt_type = "MissionCompleted" if winner and winner.success else "MissionFailed"
        summary = winner.summary if winner else "Consensus failed."
        
        res_event = SystemEvent(
            event_id=f"evt_{uuid.uuid4().hex[:8]}",
            timestamp=time.time(),
            correlation_id=corr_id,
            causation_id=base_cause_id,
            aggregate_id=corr_id,
            aggregate_type="Swarm",
            event_type=evt_type,
            payload={
                "mission_id": corr_id,
                "success": bool(winner and winner.success),
                "summary": summary
            },
            metadata={},
            workspace_id=workspace_id
        )
        self.event_bus.publish(res_event)

    def execute_swarm(self, plan: ExecutionPlan, context: Any, timeout: float = 10.0) -> AgentTaskResult:
        corr_id = context.session_metadata.get("correlation_id", f"mission_{plan.plan_id}")
        base_cause_id = context.session_metadata.get("causation_id", f"swarm_{plan.plan_id}")
        
        # 1. Cognitive Translation Layer para descomponer
        reasoning_plan = self.cognitive.reasoning.execute_reasoning_pipeline(
            target_goal=plan.intent.intent_type.name if plan.intent else plan.assigned_target,
            context_data={"target": plan.assigned_target, "workspace_id": context.workspace_id}
        )
        
        agent_types = [reasoning_plan.selected_hypothesis.target_capability, "validation"]
        
        with self._results_lock:
            self._pending_missions[corr_id] = {
                "expected": len(agent_types),
                "results": [],
                "base_cause_id": base_cause_id,
                "workspace_id": context.workspace_id
            }
            
        # Dispatch reactivo sin wait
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
                    "objective": reasoning_plan.selected_hypothesis.description,
                    "workspace_id": context.workspace_id,
                    "user_id": context.user_id,
                    "parameters": reasoning_plan.selected_hypothesis.parameters
                },
                metadata={},
                workspace_id=context.workspace_id
            )
            self.event_bus.publish(dispatch_evt)
            
        return AgentTaskResult(
            task_id=base_cause_id,
            mission_id=corr_id,
            success=True,
            status_name="DISPATCHED",
            execution_report=ExecutionReport(report_id="rep", task_id=base_cause_id, mission_id=corr_id, agent_type="swarm", total_steps_executed=0),
            summary="Mision de Swarm despachada asincronamente."
        )
class AgentDispatcherSubscriber(EventSubscriber):
    """Escucha AgentTaskDispatched y ejecuta la tarea (ARB-12-C)."""
    def __init__(self, event_bus: SystemEventBus, agent_engine: 'AgentEngine'):
        self.event_bus = event_bus
        self.agent_engine = agent_engine
        self.event_bus.subscribe("AgentTaskDispatched", self)
        
    @property
    def pool_type(self) -> SubscriberPool:
        return SubscriberPool.CPU_BOUND
        
    def handle_event(self, event: SystemEvent) -> None:
        if event.event_type == "AgentTaskDispatched":
            payload = event.payload
            agent_type = payload.get("agent_type")
            task_id = payload.get("task_id")
            
            # Recuperar o simular el agente
            # En la version original de SwarmOrchestrator, se mockeaba si no existia.
            # Aqui usaremos el AgentEngine real
            req = AgentTaskRequest(
                task_id=task_id,
                mission_id=payload.get("mission_id", ""),
                agent_type=agent_type,
                objective=payload.get("objective", ""),
                execution_context=ExecutionContext(
                    workspace_id=event.workspace_id,
                    user_id=payload.get("user_id", "system"),
                    active_memory_snippets=[]
                ),
                parameters=payload.get("parameters") or {}
            )
            
            try:
                result = self.agent_engine.execute_task(req)
                res_event = SystemEvent(
                    event_id=f"evt_{uuid.uuid4().hex[:8]}",
                    timestamp=time.time(),
                    correlation_id=event.correlation_id,
                    causation_id=event.causation_id,
                    aggregate_id=event.aggregate_id,
                    aggregate_type="Swarm",
                    event_type="AgentTaskCompleted",
                    payload={
                        "task_id": result.task_id,
                        "success": result.success,
                        "status_name": result.status_name,
                        "summary": result.summary,
                        "data": dict(result.data) if result.data else {}
                    },
                    metadata={},
                    workspace_id=event.workspace_id
                )
                self.event_bus.publish(res_event)
            except Exception as e:
                err_event = SystemEvent(
                    event_id=f"evt_{uuid.uuid4().hex[:8]}",
                    timestamp=time.time(),
                    correlation_id=event.correlation_id,
                    causation_id=event.causation_id,
                    aggregate_id=event.aggregate_id,
                    aggregate_type="Swarm",
                    event_type="AgentTaskFailed",
                    payload={
                        "task_id": task_id,
                        "error_message": str(e)
                    },
                    metadata={},
                    workspace_id=event.workspace_id
                )
                self.event_bus.publish(err_event)

class AgentRegistry:
    """Catlogo inmutable de agentes especializados."""
    def __init__(self):
        self._agents = {}

    def register(self, agent: BaseAgent):
        self._agents[agent.agent_type] = agent

    def get_agent(self, agent_type: str) -> BaseAgent:
        return self._agents.get(agent_type)

class AgentRuntime(EventSubscriber):
    """Ejecutor asncrono de agentes suscrito al EventBus."""
    def __init__(self, registry: AgentRegistry, event_bus: SystemEventBus, cognitive_engine=None):
        self.registry = registry
        self.event_bus = event_bus
        self.cognitive_engine = cognitive_engine
        self.event_bus.subscribe("AgentTaskDispatched", self)

    @property
    def pool_type(self) -> SubscriberPool:
        return SubscriberPool.CPU_BOUND

    def handle_event(self, event: SystemEvent) -> None:
        if event.event_type == "AgentTaskDispatched":
            payload = event.payload
            agent_type = payload.get("agent_type")
            task_id = payload.get("task_id")
            
            agent = self.registry.get_agent(agent_type)
            if not agent:
                # Handle error
                err_event = SystemEvent(
                    event_id=f"evt_{uuid.uuid4().hex[:8]}",
                    timestamp=time.time(),
                    correlation_id=event.correlation_id,
                    causation_id=event.causation_id,
                    aggregate_id=event.aggregate_id,
                    aggregate_type="Swarm",
                    event_type="AgentTaskFailed",
                    payload={"task_id": task_id, "error_message": f"Agent {agent_type} not registered."},
                    metadata={},
                    workspace_id=event.workspace_id
                )
                self.event_bus.publish(err_event)
                return

            req = AgentTaskRequest(
                task_id=task_id,
                mission_id=payload.get("mission_id", ""),
                agent_type=agent_type,
                objective=payload.get("objective", ""),
                execution_context=ExecutionContext(
                    workspace_id=event.workspace_id,
                    user_id=payload.get("user_id", "system"),
                    active_memory_snippets=[]
                ),
                parameters=payload.get("parameters") or {}
            )
            
            try:
                result = agent.execute_task(req)
                res_event = SystemEvent(
                    event_id=f"evt_{uuid.uuid4().hex[:8]}",
                    timestamp=time.time(),
                    correlation_id=event.correlation_id,
                    causation_id=event.causation_id,
                    aggregate_id=event.aggregate_id,
                    aggregate_type="Swarm",
                    event_type="AgentTaskCompleted",
                    payload={
                        "task_id": result.task_id,
                        "success": result.success,
                        "status_name": result.status_name,
                        "summary": result.summary,
                        "data": dict(result.data) if result.data else {}
                    },
                    metadata={},
                    workspace_id=event.workspace_id
                )
                self.event_bus.publish(res_event)
            except Exception as e:
                err_event = SystemEvent(
                    event_id=f"evt_{uuid.uuid4().hex[:8]}",
                    timestamp=time.time(),
                    correlation_id=event.correlation_id,
                    causation_id=event.causation_id,
                    aggregate_id=event.aggregate_id,
                    aggregate_type="Swarm",
                    event_type="AgentTaskFailed",
                    payload={"task_id": task_id, "error_message": str(e)},
                    metadata={},
                    workspace_id=event.workspace_id
                )
                self.event_bus.publish(err_event)
