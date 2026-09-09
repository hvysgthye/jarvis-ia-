"""
Enrutador de Tareas (TaskRouter) del Core Oficial.
"""

import uuid
from .contracts import EnrichedContext, ExecutionPlan, ParsedIntent
from .exceptions import RoutingException


class TaskRouter:
    """Mapea intenciones analizadas hacia planes de ejecución concretos."""

    def resolve_route(self, intent: ParsedIntent, context: EnrichedContext) -> ExecutionPlan:
        if not intent.target_capability:
            raise RoutingException(
                "No se pudo determinar una capacidad objetivo válida para la intención.",
                details={"intent": intent.intent_type.name}
            )

        plan_id = f"plan_{uuid.uuid4().hex[:8]}"
        steps = [
            f"Step 1: Context resolution for {context.workspace_id}",
            f"Step 2: Dispatch to {intent.target_capability}",
            f"Step 3: Output synthesis"
        ]

        return ExecutionPlan(
            plan_id=plan_id,
            intent=intent,
            assigned_target=intent.target_capability,
            steps=steps
        )
