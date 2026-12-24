"""
Gestor de Contexto (ContextManager) del Core Oficial (ADR-003, ADR-015, ADR-018, CONST-002).

Ensambla el contexto aislado por `(workspace_id, user_id)` combinando:
- Identidad soberana y `ProjectContext` activo (`IdentityContextStore`), cuando está configurado.
- Recuperación híbrida gobernada (`MemoryEngine.query_context`) respetando `PrivacyClassification`
  (`LOCAL_ONLY`, `PRIVATE`, `WORKSPACE`) y exclusión de recuerdos `SUPERSEDED`.
- Retrocompatibilidad total con invocaciones legacy sin stores (`ContextManager()`).
"""

import logging
from typing import List, Optional, Sequence, Tuple

from jarvis.memory.contracts import MemoryQuery, PrivacyClassification
from jarvis.memory.engine import MemoryEngine
from jarvis.workspaces import (
    AssembledIdentityEnvelope,
    IdentityContextStore,
    IdentityScopeViolationError,
)
from .contracts import CoreRequest, EnrichedContext, ParsedIntent
from .exceptions import ContextResolutionException


_logger = logging.getLogger(__name__)


def _has_control_chars(value: str) -> bool:
    return any(ch in value for ch in ("\n", "\r", "\x00"))


def _parse_allowed_privacy(
    raw_value: Optional[Sequence[object]],
) -> Optional[Tuple[PrivacyClassification, ...]]:
    if raw_value is None:
        return None
    if isinstance(raw_value, (str, bytes)):
        raw_value = (raw_value,)
    parsed: List[PrivacyClassification] = []
    for item in raw_value:
        if isinstance(item, PrivacyClassification):
            parsed.append(item)
        elif isinstance(item, str):
            try:
                parsed.append(PrivacyClassification(item.strip().upper()))
            except ValueError as exc:
                raise ContextResolutionException(
                    f"PrivacyClassification inválida en metadatos: {item!r}"
                ) from exc
        else:
            raise ContextResolutionException(
                f"Tipo de PrivacyClassification no soportado: {type(item).__name__}"
            )
    return tuple(parsed)


class ContextManager:
    """Consolida identidad soberana, proyecto activo y memoria gobernada bajo aislamiento `(workspace_id, user_id)`."""

    def __init__(
        self,
        identity_store: Optional[IdentityContextStore] = None,
        memory_engine: Optional[MemoryEngine] = None,
        *,
        default_memory_limit: int = 5,
    ) -> None:
        self._identity_store = identity_store
        self._memory_engine = memory_engine
        self._default_memory_limit = max(1, int(default_memory_limit))

    @staticmethod
    def _validate_scope(request: CoreRequest) -> Tuple[str, str]:
        if not isinstance(request.workspace_id, str) or not request.workspace_id.strip():
            raise ContextResolutionException(
                "ID de Workspace no especificado o inválido en la solicitud.",
                details={"request_id": request.request_id},
            )
        if not isinstance(request.user_id, str) or not request.user_id.strip():
            raise ContextResolutionException(
                "ID de Usuario no especificado o inválido en la solicitud.",
                details={"request_id": request.request_id},
            )

        workspace_clean = request.workspace_id.strip()
        user_clean = request.user_id.strip()
        if _has_control_chars(workspace_clean) or _has_control_chars(user_clean):
            raise ContextResolutionException(
                "workspace_id y user_id no pueden contener caracteres de control.",
                details={"request_id": request.request_id},
            )
        return workspace_clean, user_clean

    def resolve_context(
        self,
        request: CoreRequest,
        intent: ParsedIntent,
        *,
        include_local_only: Optional[bool] = None,
        allowed_privacy: Optional[Tuple[PrivacyClassification, ...]] = None,
        memory_limit: Optional[int] = None,
    ) -> EnrichedContext:
        workspace_clean, user_clean = self._validate_scope(request)

        metadata_copy = request.metadata.copy() if request.metadata is not None else {}

        # Resolver política efectiva de privacidad (ADR-015 / ADR-022)
        if include_local_only is None:
            if metadata_copy.get("remote_llm") is True:
                eff_include_local_only = False
            else:
                eff_include_local_only = bool(metadata_copy.get("include_local_only", True))
        else:
            eff_include_local_only = bool(include_local_only)

        eff_allowed_privacy = (
            allowed_privacy
            if allowed_privacy is not None
            else _parse_allowed_privacy(metadata_copy.get("allowed_privacy"))
        )

        if eff_allowed_privacy is not None:
            if PrivacyClassification.LOCAL_ONLY in eff_allowed_privacy and eff_include_local_only:
                privacy_scope = PrivacyClassification.LOCAL_ONLY.value
            elif PrivacyClassification.PRIVATE in eff_allowed_privacy:
                privacy_scope = PrivacyClassification.PRIVATE.value
            else:
                privacy_scope = PrivacyClassification.WORKSPACE.value
        else:
            privacy_scope = (
                PrivacyClassification.LOCAL_ONLY.value
                if eff_include_local_only
                else PrivacyClassification.PRIVATE.value
            )

        # Contexto base aislado por (workspace_id, user_id) (ADR-003 / ADR-018)
        snippets: List[str] = [
            f"Active Workspace: {workspace_clean}",
            f"User ID: {user_clean}",
        ]

        # 1. Identidad soberana y ProjectContext activo (ADR-018 / CONST-002)
        identity_envelope: Optional[AssembledIdentityEnvelope] = None
        if self._identity_store is not None:
            try:
                identity_envelope = self._identity_store.assemble_identity_envelope(
                    workspace_clean, user_clean
                )
            except IdentityScopeViolationError as exc:
                raise ContextResolutionException(
                    f"Violación de alcance de identidad: {exc}",
                    details={"request_id": request.request_id},
                ) from exc

            snippets.append(identity_envelope.prompt_block)
            metadata_copy["epistemic_stance"] = identity_envelope.epistemic_stance.value
            metadata_copy["require_fact_inference_proposal"] = (
                identity_envelope.require_fact_inference_proposal
            )
            if identity_envelope.active_project is not None:
                metadata_copy["active_project_id"] = identity_envelope.active_project.project_id

        # 2. Recuperación gobernada de MemoryEngine (ADR-015 / ADR-018)
        governed_memory_ids: List[str] = []
        query_text = (request.message or "").strip()
        if self._memory_engine is not None and query_text:
            eff_limit = max(1, int(memory_limit if memory_limit is not None else self._default_memory_limit))
            mem_query = MemoryQuery(
                workspace_id=workspace_clean,
                query_text=query_text,
                causation_id=request.request_id,
                limit=eff_limit,
                user_id=user_clean,
                allowed_privacy=eff_allowed_privacy,
                include_local_only=eff_include_local_only,
            )
            try:
                mem_result = self._memory_engine.query_context(mem_query)
            except Exception as exc:  # noqa: BLE001
                _logger.warning(
                    "Fallo al consultar memoria en ContextManager para workspace '%s': %s",
                    workspace_clean,
                    exc,
                )
                mem_result = None
            if mem_result is not None:
                for item in mem_result.items:
                    # Guardia defensiva anti-fuga entre workspaces
                    if item.workspace_id != workspace_clean:
                        continue
                    governed_memory_ids.append(item.memory_id)
                    snippets.append(
                        f"[Memory:{item.memory_type.value}:{item.memory_id}] {item.content}"
                    )

        metadata_copy["privacy_scope"] = privacy_scope

        return EnrichedContext(
            workspace_id=workspace_clean,
            user_id=user_clean,
            active_memory_snippets=tuple(snippets),
            session_metadata=metadata_copy,
            identity_envelope=identity_envelope,
            governed_memory_ids=tuple(governed_memory_ids),
            privacy_scope=privacy_scope,
        )
