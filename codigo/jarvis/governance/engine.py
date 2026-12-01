from abc import ABC, abstractmethod
from collections import OrderedDict
from collections.abc import Mapping
import logging
import threading
from typing import List
from jarvis.events.contracts import SystemEvent
from jarvis.events.exceptions import SecurityPolicyException


class SecurityPolicy(ABC):
    @abstractmethod
    def evaluate(self, event: SystemEvent) -> None:
        """Throws SecurityPolicyException if the event violates the policy."""
        pass


class WorkspaceBoundaryPolicy(SecurityPolicy):
    def evaluate(self, event: SystemEvent) -> None:
        from jarvis.events.workspace_registry import WorkspaceRegistry

        if event.workspace_id and not WorkspaceRegistry.is_authorized(event.workspace_id):
            from jarvis.events.exceptions import WorkspaceAccessDeniedException

            raise WorkspaceAccessDeniedException(f"ACCESS DENIED: Workspace '{event.workspace_id}' is not authorized.")


class ToolExecutionPolicy(SecurityPolicy):
    """Bloquea herramientas e intenciones no permitidas en flujos Swarm y no-Swarm."""

    def __init__(self, forbidden_tools: List[str]):
        self.forbidden_tools = list(forbidden_tools)

    def evaluate(self, event: SystemEvent) -> None:
        payload = event.payload or {}

        # Revisa intenciones peligrosas en la creacion de la mision
        if event.event_type in ("MissionReceived", "MissionAccepted"):
            intent = str(payload.get("intent", "")).lower()
            if "destroy" in intent or "delete data" in intent or "rm -rf" in intent:
                raise SecurityPolicyException(
                    "FORBIDDEN INTENT: Destructive actions are not allowed by the Constitution."
                )

        # Revisa ejecuciones de agentes, capabilities y pasos directos (Swarm y no-Swarm)
        if event.event_type in (
            "AgentTaskDispatched",
            "CapabilityExecutionStarted",
            "StepStarted",
            "ToolCalled",
        ):
            candidates = []
            params = payload.get("parameters")
            if isinstance(params, Mapping):
                candidates.append(params.get("tool"))
            for key in ("capability_name", "tool_name", "tool_id", "tool"):
                if key in payload:
                    candidates.append(payload.get(key))

            for tool_name in candidates:
                if tool_name and tool_name in self.forbidden_tools:
                    raise SecurityPolicyException(f"FORBIDDEN TOOL: '{tool_name}' is not allowed.")


class ResourceQuotaPolicy(SecurityPolicy):
    """Aplica limites thread-safe de uso de recursos con tracking acotado LRU (ARB-18 / Fase H)."""

    def __init__(
        self,
        max_steps_per_mission: int = 10,
        max_swarm_rounds: int = 5,
        max_tracked_missions: int = 10000,
    ):
        self.max_steps = max_steps_per_mission
        self.max_swarm_rounds = max_swarm_rounds
        self._max_tracked_missions = max(16, int(max_tracked_missions))
        self._mission_steps: OrderedDict = OrderedDict()
        self._mission_rounds: OrderedDict = OrderedDict()
        self._lock = threading.Lock()

    def _set_bounded(self, mapping: OrderedDict, key: str, value: int) -> None:
        if key in mapping:
            mapping.move_to_end(key)
        mapping[key] = value
        while len(mapping) > self._max_tracked_missions:
            mapping.popitem(last=False)

    def evaluate(self, event: SystemEvent) -> None:
        corr_id = event.correlation_id
        if not corr_id:
            return

        with self._lock:
            if event.event_type in ("AgentTaskDispatched", "CapabilityExecutionStarted", "StepStarted"):
                count = self._mission_steps.get(corr_id, 0) + 1
                if count > self.max_steps:
                    raise SecurityPolicyException(
                        f"RESOURCE QUOTA EXCEEDED: Mission '{corr_id}' exceeded max steps ({self.max_steps})."
                    )
                self._set_bounded(self._mission_steps, corr_id, count)

            elif event.event_type == "AgentProposed":
                count = self._mission_rounds.get(corr_id, 0) + 1
                if count > self.max_swarm_rounds:
                    raise SecurityPolicyException(
                        f"RESOURCE QUOTA EXCEEDED: Mission '{corr_id}' exceeded max swarm rounds ({self.max_swarm_rounds})."
                    )
                self._set_bounded(self._mission_rounds, corr_id, count)

            elif event.event_type in ("MissionCompleted", "MissionFailed", "MissionRejected"):
                self._mission_steps.pop(corr_id, None)
                self._mission_rounds.pop(corr_id, None)


class GovernanceEngine:
    """Executive Control Plane that evaluates policies."""

    def __init__(self, policies: List[SecurityPolicy]):
        self.policies = policies
        self.logger = logging.getLogger("GovernanceEngine")

    def intercept(self, event: SystemEvent) -> None:
        for policy in self.policies:
            policy.evaluate(event)
