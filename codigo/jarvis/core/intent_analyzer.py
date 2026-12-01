"""
Analizador de Intenciones (IntentAnalyzer) del Core Oficial.
"""

import re
from .contracts import CoreRequest, IntentType, ParsedIntent
from .exceptions import IntentAnalysisException


class IntentAnalyzer:
    """Clasifica e interpreta la intención primaria y metadatos de una solicitud."""

    # Palabras clave para detectar acciones sensibles que requieren autorización (ADR-002)
    CRITICAL_ACTION_KEYWORDS = ["delete", "remove", "destroy", "format", "learn_permanent", "eliminar", "borrar"]

    def analyze(self, request: CoreRequest) -> ParsedIntent:
        if not request.message or not request.message.strip():
            raise IntentAnalysisException(
                "La solicitud contiene un mensaje vacío o no válido.",
                details={"request_id": request.request_id}
            )

        message_lower = request.message.strip().lower()

        # Detección de necesidad de confirmación del usuario (ADR-002)
        already_confirmed = bool((request.metadata or {}).get("user_confirmed"))
        requires_confirmation = (not already_confirmed) and any(
            re.search(rf"\b{kw}\b", message_lower) for kw in self.CRITICAL_ACTION_KEYWORDS
        )

        # Clasificación heurística determinista hacia capacidades reales registradas
        override_target = (request.metadata or {}).get("target")
        if override_target and str(override_target).strip():
            intent_type = IntentType.ACTION_EXECUTION
            target_capability = str(override_target).strip()
        elif requires_confirmation:
            intent_type = IntentType.ACTION_EXECUTION
            target_capability = "system_action"
        elif "mission_health_check" in message_lower:
            intent_type = IntentType.ACTION_EXECUTION
            target_capability = "MISSION_HEALTH_CHECK"
        elif any(kw in message_lower for kw in ["buscar", "search", "query", "qué es", "quien es", "como"]):
            intent_type = IntentType.QUERY
            target_capability = "LLM_CAPABILITY"
        elif any(kw in message_lower for kw in ["guardar", "memorizar", "store", "save", "recuerda"]):
            intent_type = IntentType.MEMORY_STORE
            target_capability = "LLM_CAPABILITY"
        elif any(kw in message_lower for kw in ["workspace", "cambiar espacio", "switch workspace"]):
            intent_type = IntentType.WORKSPACE_SWITCH
            target_capability = "LLM_CAPABILITY"
        else:
            intent_type = IntentType.QUERY
            target_capability = "LLM_CAPABILITY"

        return ParsedIntent(
            intent_type=intent_type,
            confidence=0.95,
            target_capability=target_capability,
            requires_confirmation=requires_confirmation,
            entities={"raw_message": request.message}
        )
