"""
Planificador de Misiones (MissionPlanner) del Core Oficial.
Fase II — Prioridad 4.

Responsabilidades:
- Construir la Mission y descomponerla en un DAG de Tasks ejecutables para el AgentEngine.
- Administrar las dependencias entre tareas.

Dependencias Permitidas:
- typing, dataclasses, uuid.
- core (ParsedIntent, EnrichedContext, ExecutionPlan).
- agents (AgentTaskRequest, ExecutionContext).
"""

import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List
from .contracts import EnrichedContext, ExecutionPlan, ParsedIntent
from jarvis.agents.contracts import AgentTaskRequest, ExecutionContext as AgentExecutionContext


@dataclass(frozen=True)
class MissionTaskNode:
    """Nodo individual de tarea dentro del MissionDAG."""
    node_id: str
    task_request: AgentTaskRequest
    dependencies: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class MissionDAG:
    """Grafo Acíclico Dirigido (DAG) de tareas ejecutables."""
    mission_id: str
    target_capability: str
    nodes: List[MissionTaskNode] = field(default_factory=list)


class MissionPlanner:
    """Planificador del Core que descompone la intención en un DAG de tareas ejecutables."""

    def build_mission_dag(self, intent: ParsedIntent, context: EnrichedContext) -> MissionDAG:
        mission_id = f"mission_{uuid.uuid4().hex[:8]}"
        task_id = f"task_{uuid.uuid4().hex[:8]}"

        memory_snippets = []
        if getattr(context, "active_memory_snippets", None):
            memory_snippets = [str(s.get("content", s)) if isinstance(s, dict) else str(s) for s in context.active_memory_snippets]

        agent_exec_context = AgentExecutionContext(
            workspace_id=context.workspace_id,
            user_id=context.user_id,
            active_memory_snippets=memory_snippets
        )

        task_request = AgentTaskRequest(
            task_id=task_id,
            mission_id=mission_id,
            agent_type=intent.target_capability,
            objective=f"Misión para intención '{intent.intent_type.name}' en capacidad '{intent.target_capability}'",
            execution_context=agent_exec_context
        )

        node = MissionTaskNode(node_id=task_id, task_request=task_request, dependencies=[])
        return MissionDAG(mission_id=mission_id, target_capability=intent.target_capability, nodes=[node])
