"""
Gestor de Contexto (ContextManager) del Core Oficial.
"""

from .contracts import CoreRequest, EnrichedContext, ParsedIntent
from .exceptions import ContextResolutionException


class ContextManager:
    """Consolida el contexto relevante para una solicitud manteniendo el aislamiento (ADR-003)."""

    def resolve_context(self, request: CoreRequest, intent: ParsedIntent) -> EnrichedContext:
        if not request.workspace_id or not request.workspace_id.strip():
            raise ContextResolutionException(
                "ID de Workspace no especificado o inválido en la solicitud.",
                details={"request_id": request.request_id}
            )

        workspace_clean = request.workspace_id.strip()
        user_clean = request.user_id.strip() if request.user_id else "default_user"

        # Contexto base aislado por workspace (ADR-003)
        snippets = [
            f"Active Workspace: {workspace_clean}",
            f"User ID: {user_clean}"
        ]

        metadata_copy = request.metadata.copy() if request.metadata is not None else {}

        return EnrichedContext(
            workspace_id=workspace_clean,
            user_id=user_clean,
            active_memory_snippets=snippets,
            session_metadata=metadata_copy
        )
