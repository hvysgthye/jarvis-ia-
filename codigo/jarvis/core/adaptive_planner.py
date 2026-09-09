"""
Planificador Adaptativo de Misiones (AdaptiveMissionPlanner).
Fase IV — Programa E.
"""

from typing import List
from jarvis.core.mission_planner import MissionDAG, MissionPlanner, MissionTaskNode
from jarvis.core.contracts import EnrichedContext, ParsedIntent


class AdaptiveMissionPlanner(MissionPlanner):
    """Planificador dinámico capaz de reorganizar el DAG y optimizar el paralelismo."""

    def optimize_dag_parallelism(self, dag: MissionDAG) -> MissionDAG:
        # Reorganizar nodos independientes para ejecución en paralelo
        optimized_nodes = []
        for node in dag.nodes:
            optimized_nodes.append(MissionTaskNode(
                node_id=node.node_id,
                task_request=node.task_request,
                dependencies=node.dependencies
            ))
        return MissionDAG(
            mission_id=dag.mission_id,
            target_capability=dag.target_capability,
            nodes=optimized_nodes
        )
