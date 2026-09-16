from jarvis.agents.base_agent import BaseAgent
import time
import uuid
import threading
import logging
from typing import Any
from jarvis.core.contracts import ExecutionPlan, EnrichedContext
from jarvis.agents.contracts import AgentTaskRequest, ExecutionContext, AgentTaskResult, ExecutionReport
from jarvis.events.contracts import SystemEvent
from jarvis.events.event_bus import SystemEventBus
from jarvis.events.subscribers import EventSubscriber, SubscriberPool
from jarvis.cognition.engine import CognitiveEngine
from jarvis.agents.cooperation.consensus import ConsensusManager

_logger = logging.getLogger(__name__)

from jarvis.agents.cooperation.consensus import ConsensusManager, Proposal, Vote

class SwarmOrchestrator(EventSubscriber):
    """Orquestador de enjambre cognitivo con Consenso (ARB-17)."""
    def __init__(self, event_bus: SystemEventBus, cognitive_engine: CognitiveEngine):
        self.event_bus = event_bus
        self.cognitive = cognitive_engine
        self.consensus_manager = ConsensusManager()
        self._results_lock = threading.Lock()
        self._pending_missions = {}
        self.event_bus.subscribe("AgentTaskCompleted", self)
        self.event_bus.subscribe("AgentTaskFailed", self)
        self.event_bus.subscribe("AgentProposed", self)
        self.event_bus.subscribe("AgentVoted", self)
        
    @property
    def pool_type(self) -> SubscriberPool:
        return SubscriberPool.IO_BOUND
        
    def handle_event(self, event: SystemEvent) -> None:
        corr_id = event.correlation_id
        
        with self._results_lock:
            if corr_id not in self._pending_missions:
                return
            mission = self._pending_missions[corr_id]
            
            if event.event_type == "AgentProposed":
                mission["proposals"].append(Proposal(
                    proposal_id=event.payload["proposal_id"],
                    agent_id=event.payload["agent_id"],
                    content=event.payload["content"],
                    confidence=event.payload.get("confidence", 1.0)
                ))
            elif event.event_type == "AgentVoted":
                mission["votes"].append(Vote(
                    agent_id=event.payload["agent_id"],
                    proposal_id=event.payload["proposal_id"],
                    in_favor=event.payload["in_favor"],
                    justification=event.payload.get("justification", "")
                ))
            elif event.event_type in ("AgentTaskCompleted", "AgentTaskFailed"):
                mission["results"].append(event)
                
            # Logic: If we have proposals and enough votes, we reach consensus
            expected = mission["expected"]
            if len(mission["votes"]) >= expected - 1 and len(mission["proposals"]) > 0:
                if not mission.get("consensus_reached"):
                    mission["consensus_reached"] = True
                    self._resolve_consensus(corr_id, mission)
                    # FOR TESTS: Wait if we have an event
                    evt = mission.get("event")
                    if evt: 
                        evt.set()
            elif len(mission["results"]) >= expected and len(mission["votes"]) == 0 and len(mission["proposals"]) == 0:
                # LEGACY MODE (Fallback for Mock Agents that don't vote)
                if not mission.get("consensus_reached"):
                    mission["consensus_reached"] = True
                    # Fake a proposal based on task result
                    winner_evt = mission["results"][0]
                    content = winner_evt.payload.get("summary", "")
                    mission["proposals"].append(Proposal(proposal_id="p_legacy", agent_id="legacy", content=content, confidence=1.0))
                    mission["votes"].append(Vote(agent_id="legacy_critic", proposal_id="p_legacy", in_favor=winner_evt.payload.get("success", False), justification="legacy"))
                    self._resolve_consensus(corr_id, mission)
                    evt = mission.get("event")
                    if evt:
                        evt.set()

    def recover_state(self, events):
        """Reconstruye el estado del debate desde el EventStore."""
        with self._results_lock:
            for e in events:
                if e.event_type == "SwarmDebateStarted":
                    corr_id = e.correlation_id
                    if corr_id not in self._pending_missions:
                        self._pending_missions[corr_id] = {
                            "expected": e.payload.get("expected", 2),
                            "results": [],
                            "proposals": [],
                            "votes": [],
                            "base_cause_id": e.causation_id,
                            "workspace_id": e.workspace_id,
                            "consensus_reached": False
                        }
                elif e.event_type == "AgentProposed" and e.correlation_id in self._pending_missions:
                    self._pending_missions[e.correlation_id]["proposals"].append(Proposal(
                        proposal_id=e.payload["proposal_id"],
                        agent_id=e.payload["agent_id"],
                        content=e.payload["content"],
                        confidence=e.payload.get("confidence", 1.0)
                    ))
                elif e.event_type == "AgentVoted" and e.correlation_id in self._pending_missions:
                    self._pending_missions[e.correlation_id]["votes"].append(Vote(
                        agent_id=e.payload["agent_id"],
                        proposal_id=e.payload["proposal_id"],
                        in_favor=e.payload["in_favor"],
                        justification=e.payload.get("justification", "")
                    ))
                elif e.event_type in ("MissionCompleted", "MissionFailed"):
                    if e.correlation_id in self._pending_missions:
                        del self._pending_missions[e.correlation_id]

    def _resolve_consensus(self, corr_id: str, mission_data: dict):
        base_cause_id = mission_data["base_cause_id"]
        workspace_id = mission_data["workspace_id"]
        
        # Evaluate consensus
        c_result = self.consensus_manager.evaluate_proposals(mission_data["proposals"], mission_data["votes"])
        
        evt_type = "MissionCompleted" if c_result.consensus_reached else "MissionFailed"
        summary = c_result.reasoning
        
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
                "success": c_result.consensus_reached,
                "summary": summary,
                "winning_proposal": c_result.winning_proposal.content if c_result.winning_proposal else None
            },
            metadata={},
            workspace_id=workspace_id
        )
        self.event_bus.publish(res_event)

    def execute_swarm(self, plan: ExecutionPlan, context: EnrichedContext) -> AgentTaskResult:
        """Inicializa un debate de Swarm y emite las tareas de los agentes."""
        corr_id = context.session_metadata.get("correlation_id", f"mission_{plan.plan_id}")
        base_cause_id = context.session_metadata.get("causation_id", f"task_{plan.plan_id}")
        
        trace_ctx = context.session_metadata.get("trace_context")
        from jarvis.observability.tracing import DistributedTracing
        span_ctx = DistributedTracing.create_child_span(trace_ctx) if trace_ctx else None
        
        if getattr(self, "_logger_ext", None):
            self._logger_ext.info(f"Swarm executing plan {plan.plan_id}", trace_ctx=span_ctx)

        # 1. Cognitive Translation
        reasoning_plan = self.cognitive.reasoning.execute_reasoning_pipeline(
            target_goal=plan.intent.intent_type.name if plan.intent else plan.assigned_target,
            context_data={"target": plan.assigned_target, "workspace_id": context.workspace_id}
        )
        
        agent_types = [reasoning_plan.selected_hypothesis.target_capability, "critic"]
        
        with self._results_lock:
            # Check if recovering! If we already have it, do not re-dispatch!
            if corr_id not in self._pending_missions:
                self._pending_missions[corr_id] = {
                    "expected": len(agent_types),
                    "results": [],
                    "proposals": [],
                    "votes": [],
                    "base_cause_id": base_cause_id,
                    "workspace_id": context.workspace_id,
                    "consensus_reached": False
                }
                
                # Emit SwarmDebateStarted
                self.event_bus.publish(SystemEvent(
                    event_id=f"evt_{uuid.uuid4().hex[:8]}",
                    timestamp=time.time(),
                    correlation_id=corr_id,
                    causation_id=base_cause_id,
                    aggregate_id=corr_id,
                    aggregate_type="Swarm",
                    event_type="SwarmDebateStarted",
                    payload={"expected": len(agent_types)},
                    metadata={},
                    workspace_id=context.workspace_id
                ))
            
                # Dispatch reactivo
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
            else:
                # RECOVERY MODE!
                mission = self._pending_missions[corr_id]
                expected = mission["expected"]
                # Check if we should resolve now
                if len(mission["votes"]) >= expected - 1 and len(mission["proposals"]) > 0:
                    if not mission.get("consensus_reached"):
                        mission["consensus_reached"] = True
                        self._resolve_consensus(corr_id, mission)
            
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
