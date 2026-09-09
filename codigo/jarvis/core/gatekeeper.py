"""
Gestor de Confirmación del Usuario (UserGatekeeper) según ADR-002.
"""

from typing import Optional
from .contracts import ExecutionPlan
from .exceptions import UserConfirmationRequiredException


class UserGatekeeper:
    """Inspecciona planes de ejecución y detiene la operación si requiere autorización explícita (ADR-002)."""

    def verify_authorization(self, plan: ExecutionPlan) -> Optional[str]:
        if plan.intent.requires_confirmation:
            reason = (
                f"La acción solicitada ('{plan.intent.target_capability}') "
                "requiere autorización explícita del usuario antes de ejecutarse."
            )
            raise UserConfirmationRequiredException(
                message="Confirmación de usuario requerida (ADR-002).",
                confirmation_reason=reason,
                details={"plan_id": plan.plan_id, "target": plan.assigned_target}
            )
        return None
