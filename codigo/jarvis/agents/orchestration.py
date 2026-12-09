from jarvis.agents.base_agent import BaseAgent
import time
import uuid
import threading
import logging
from typing import Any, Mapping, Optional, Protocol, Sequence, TYPE_CHECKING
from jarvis.agents.budget import BudgetExhaustedError, SharedMissionBudget
from jarvis.agents.contracts import (
    AgentTaskRequest,
    AgentTaskResult,
    DirectorArbitrationDecision,
    ExecutionContext,
    ExecutionReport,
    SwarmAgentRole,
)
from jarvis.agents.director import SwarmDirector, WorkerFinding, WorkerSubPlan
from jarvis.events.contracts import SystemEvent
from jarvis.events.event_bus import SystemEventBus
from jarvis.events.subscribers import EventSubscriber, SubscriberPool
from jarvis.cognition.engine import CognitiveEngine
from jarvis.agents.cooperation.consensus import ConsensusManager, Proposal, Vote

if TYPE_CHECKING:
    from .engine import AgentEngine

_logger = logging.getLogger(__name__)


class SwarmExecutionSpec(Protocol):
    """Contrato estructural desacoplado de jarvis.core.ExecutionPlan (DAG estricto)."""

    plan_id: str
    intent: Optional[Any]
    assigned_target: str


class SwarmContextView(Protocol):
    """Contrato estructural desacoplado de jarvis.core.EnrichedContext (DAG estricto)."""

    workspace_id: str
    user_id: str
    session_metadata: Mapping[str, Any]


class SwarmOrchestrator(EventSubscriber):
    """Orquestador de enjambre cognitivo con Consenso (ARB-17) y soporte opcional Swarm 2.0 (ADR-020)."""

    def __init__(
        self,
        event_bus: SystemEventBus,
        cognitive_engine: CognitiveEngine,
        *,
        director: Optional[SwarmDirector] = None,
        mission_budget: Optional[SharedMissionBudget] = None,
    ):
        self.event_bus = event_bus
        self.cognitive = cognitive_engine
        self.consensus_manager = ConsensusManager()
        self.director = director
        self.mission_budget = mission_budget or (director.budget if director is not None else None)
        self._results_lock = threading.Lock()
        self._pending_missions = {}
        self.event_bus.subscribe("AgentTaskCompleted", self)
        self.event_bus.subscribe("AgentTaskFailed", self)
        self.event_bus.subscribe("AgentProposed", self)
        self.event_bus.subscribe("AgentVoted", self)

    @staticmethod
    def _map_agent_type_to_role(agent_type: str) -> SwarmAgentRole:
        lower = (agent_type or "").strip().lower()
        if "critic" in lower:
            return SwarmAgentRole.CRITIC
        if "coder" in lower or "code" in lower:
            return SwarmAgentRole.CODER
        if "os" in lower or "exec" in lower:
            return SwarmAgentRole.EXECUTOR
        return SwarmAgentRole.RESEARCHER

    def consolidate_with_director(
        self,
        findings: Sequence[WorkerFinding],
        *,
        caller_role: SwarmAgentRole = SwarmAgentRole.DIRECTOR,
    ) -> DirectorArbitrationDecision:
        """Delega la consolidación epistémica final al SwarmDirector configurado (ADR-020)."""
        if self.director is None:
            raise RuntimeError("SwarmOrchestrator no tiene un SwarmDirector configurado.")
        return self.director.consolidate_findings(findings, caller_role=caller_role)
        
    @property
    def pool_type(self) -> SubscriberPool:
        return SubscriberPool.IO_BOUND
        
    def handle_event(self, event: SystemEvent) -> None:
        corr_id = event.correlation_id

        with self._results_lock:
            if corr_id not in self._pending_missions:
                return
            mission = self._pending_missions[corr_id]
            proposals = mission.setdefault("proposals", [])
            votes = mission.setdefault("votes", [])
            results = mission.setdefault("results", [])

            if event.event_type == "AgentProposed":
                proposals.append(Proposal(
                    proposal_id=event.payload["proposal_id"],
                    agent_id=event.payload["agent_id"],
                    content=event.payload["content"],
                    confidence=event.payload.get("confidence", 1.0)
                ))
            elif event.event_type == "AgentVoted":
                votes.append(Vote(
                    agent_id=event.payload["agent_id"],
                    proposal_id=event.payload["proposal_id"],
                    in_favor=event.payload["in_favor"],
                    justification=event.payload.get("justification", "")
                ))
            elif event.event_type in ("AgentTaskCompleted", "AgentTaskFailed"):
                results.append(event)

            # Logic: If we have proposals and enough votes, we reach consensus
            expected = mission["expected"]
            if len(votes) >= expected - 1 and len(proposals) > 0:
                if not mission.get("consensus_reached"):
                    mission["consensus_reached"] = True
                    self._resolve_consensus(corr_id, mission)
                    evt = mission.get("event")
                    if evt:
                        evt.set()
            elif len(results) >= expected and len(votes) == 0 and len(proposals) == 0:
                # LEGACY / FAST MODE: resolver inmediatamente cuando terminan todos los branches
                if not mission.get("consensus_reached"):
                    mission["consensus_reached"] = True
                    winner_evt = results[0]
                    content = winner_evt.payload.get("summary", "")
                    proposals.append(Proposal(proposal_id="p_legacy", agent_id="legacy", content=content, confidence=1.0))
                    votes.append(Vote(agent_id="legacy_critic", proposal_id="p_legacy", in_favor=winner_evt.payload.get("success", False), justification="legacy"))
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

    def execute_swarm(self, plan: SwarmExecutionSpec, context: SwarmContextView) -> AgentTaskResult:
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
            
                # Dispatch reactivo (con reserva previa del Director si Swarm 2.0 está activo)
                dispatched_count = 0
                for i, atype in enumerate(agent_types):
                    cause_id = f"{base_cause_id}_branch{i}"
                    if self.director is not None:
                        subplan = WorkerSubPlan(
                            branch_id=cause_id,
                            agent_role=self._map_agent_type_to_role(atype),
                            objective=reasoning_plan.selected_hypothesis.description,
                            requested_capabilities=(),
                            estimated_tokens=int(context.session_metadata.get("branch_estimated_tokens", 100)),
                            estimated_cost_usd=float(context.session_metadata.get("branch_estimated_cost_usd", 0.01)),
                            estimated_steps=1,
                        )
                        try:
                            self.director.approve_and_reserve_subplan(
                                subplan, caller_role=SwarmAgentRole.DIRECTOR
                            )
                        except BudgetExhaustedError as exc:
                            _logger.warning("Swarm 2.0 cutoff por presupuesto en %s: %s", cause_id, exc)
                            if dispatched_count == 0:
                                return AgentTaskResult(
                                    task_id=base_cause_id,
                                    mission_id=corr_id,
                                    success=False,
                                    status_name="BUDGET_EXHAUSTED",
                                    execution_report=ExecutionReport(
                                        report_id="rep",
                                        task_id=base_cause_id,
                                        mission_id=corr_id,
                                        agent_type="swarm",
                                        total_steps_executed=0,
                                    ),
                                    summary=f"Corte controlado por presupuesto agotado: {exc}",
                                    error_message=str(exc),
                                )
                            break
                    elif self.mission_budget is not None:
                        try:
                            self.mission_budget.reserve(
                                agent_role=self._map_agent_type_to_role(atype),
                                tokens=int(context.session_metadata.get("branch_estimated_tokens", 100)),
                                cost_usd=float(context.session_metadata.get("branch_estimated_cost_usd", 0.01)),
                                steps=1,
                            )
                        except BudgetExhaustedError as exc:
                            if dispatched_count == 0:
                                return AgentTaskResult(
                                    task_id=base_cause_id,
                                    mission_id=corr_id,
                                    success=False,
                                    status_name="BUDGET_EXHAUSTED",
                                    execution_report=ExecutionReport(
                                        report_id="rep",
                                        task_id=base_cause_id,
                                        mission_id=corr_id,
                                        agent_type="swarm",
                                        total_steps_executed=0,
                                    ),
                                    summary=f"Corte controlado por presupuesto agotado: {exc}",
                                    error_message=str(exc),
                                )
                            break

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
                    dispatched_count += 1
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
class _BaseTaskDispatchSubscriber(EventSubscriber):
    """Base compartida para despacho reactivo de AgentTaskDispatched (TASK-C3: elimina duplicidad)."""

    def __init__(self, event_bus: SystemEventBus):
        self.event_bus = event_bus
        self.event_bus.subscribe("AgentTaskDispatched", self)

    @property
    def pool_type(self) -> SubscriberPool:
        return SubscriberPool.CPU_BOUND

    def _build_task_request(self, event: SystemEvent) -> AgentTaskRequest:
        payload = event.payload or {}
        return AgentTaskRequest(
            task_id=payload.get("task_id"),
            mission_id=payload.get("mission_id", ""),
            agent_type=payload.get("agent_type"),
            objective=payload.get("objective", ""),
            execution_context=ExecutionContext(
                workspace_id=event.workspace_id,
                user_id=payload.get("user_id", "system"),
                active_memory_snippets=[],
            ),
            parameters=payload.get("parameters") or {},
        )

    def _publish_completed(self, event: SystemEvent, result: AgentTaskResult) -> None:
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
                "data": dict(result.data) if result.data else {},
            },
            metadata={},
            workspace_id=event.workspace_id,
        )
        self.event_bus.publish(res_event)

    def _publish_failed(self, event: SystemEvent, task_id: Any, error_message: str) -> None:
        err_event = SystemEvent(
            event_id=f"evt_{uuid.uuid4().hex[:8]}",
            timestamp=time.time(),
            correlation_id=event.correlation_id,
            causation_id=event.causation_id,
            aggregate_id=event.aggregate_id,
            aggregate_type="Swarm",
            event_type="AgentTaskFailed",
            payload={"task_id": task_id, "error_message": error_message},
            metadata={},
            workspace_id=event.workspace_id,
        )
        self.event_bus.publish(err_event)

    def _execute_request(self, req: AgentTaskRequest) -> AgentTaskResult:
        raise NotImplementedError

    def handle_event(self, event: SystemEvent) -> None:
        if event.event_type != "AgentTaskDispatched":
            return
        req = self._build_task_request(event)
        try:
            result = self._execute_request(req)
            self._publish_completed(event, result)
        except Exception as e:
            self._publish_failed(event, req.task_id, str(e))


class AgentDispatcherSubscriber(_BaseTaskDispatchSubscriber):
    """Escucha AgentTaskDispatched y ejecuta la tarea vía AgentEngine (ARB-12-C)."""

    def __init__(self, event_bus: SystemEventBus, agent_engine: "AgentEngine"):
        self.agent_engine = agent_engine
        super().__init__(event_bus)

    def _execute_request(self, req: AgentTaskRequest) -> AgentTaskResult:
        return self.agent_engine.execute_task(req)


class AgentRegistry:
    """Catálogo de agentes especializados."""

    def __init__(self):
        self._agents = {}

    def register(self, agent: BaseAgent):
        self._agents[agent.agent_type] = agent

    def get_agent(self, agent_type: str) -> BaseAgent:
        return self._agents.get(agent_type)


class AgentRuntime(_BaseTaskDispatchSubscriber):
    """Ejecutor asíncrono de agentes registrados en AgentRegistry suscrito al EventBus."""

    def __init__(self, registry: AgentRegistry, event_bus: SystemEventBus, cognitive_engine=None):
        self.registry = registry
        self.cognitive_engine = cognitive_engine
        super().__init__(event_bus)

    def _execute_request(self, req: AgentTaskRequest) -> AgentTaskResult:
        agent = self.registry.get_agent(req.agent_type)
        if not agent:
            raise LookupError(f"Agent {req.agent_type} not registered.")
        return agent.execute_task(req)
