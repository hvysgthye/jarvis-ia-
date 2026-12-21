"""
Analizador de Intenciones (IntentAnalyzer) del Core Oficial.
"""

import re
from typing import Any, Optional
from .contracts import CoreRequest, IntentType, ParsedIntent
from .exceptions import IntentAnalysisException


class IntentAnalyzer:
    """Clasifica e interpreta la intención primaria y metadatos de una solicitud."""

    CRITICAL_ACTION_KEYWORDS = ["delete", "remove", "destroy", "format", "learn_permanent", "eliminar", "borrar"]
    _QUESTION_PREFIXES = (
        "¿",
        "como ",
        "cómo ",
        "que ",
        "qué ",
        "cual ",
        "cuál ",
        "por que ",
        "por qué ",
        "explica",
        "how ",
        "what ",
        "why ",
        "explain ",
    )
    _SKILL_PATTERN = re.compile(r"\bskill:([a-z0-9][a-z0-9_-]*)\b", re.IGNORECASE)

    def __init__(self, capability_registry: Optional[Any] = None):
        self._capability_registry = capability_registry

    def _is_valid_requested_capability(self, cap_name: str) -> bool:
        cleaned = (cap_name or "").strip()
        if not cleaned or cleaned == "system_action" or any(ch.isspace() for ch in cleaned):
            return False
        reg = self._capability_registry
        if reg is not None and hasattr(reg, "list_capabilities"):
            try:
                registered = set(str(c) for c in reg.list_capabilities())
                return cleaned in registered
            except Exception:  # noqa: BLE001
                return False
        return True

    def analyze(self, request: CoreRequest) -> ParsedIntent:
        if not request.message or not request.message.strip():
            raise IntentAnalysisException(
                "La solicitud contiene un mensaje vacío o no válido.",
                details={"request_id": request.request_id}
            )

        message_lower = request.message.strip().lower()
        meta = request.metadata or {}

        # Solo exigir confirmación ADR-002 en órdenes imperativas con palabras críticas;
        # no bloquear preguntas informativas (p. ej. "¿cómo borrar caché?") ni rutear a "system_action".
        is_question = message_lower.endswith("?") or any(
            message_lower.startswith(prefix) for prefix in self._QUESTION_PREFIXES
        )
        has_critical_kw = any(
            re.search(rf"\b{kw}\b", message_lower) for kw in self.CRITICAL_ACTION_KEYWORDS
        )
        requires_confirmation = bool(has_critical_kw and not is_question)

        # Clasificación heurística determinista hacia capacidades reales registradas
        override_target = meta.get("target")
        requested_cap = str(meta.get("requested_capability") or "").strip()
        skill_match = self._SKILL_PATTERN.search(request.message)
        if override_target and str(override_target).strip():
            intent_type = IntentType.ACTION_EXECUTION
            target_capability = str(override_target).strip()
        elif requested_cap and self._is_valid_requested_capability(requested_cap):
            intent_type = IntentType.ACTION_EXECUTION
            target_capability = requested_cap
        elif skill_match:
            intent_type = IntentType.ACTION_EXECUTION
            target_capability = f"skill:{skill_match.group(1).lower()}"
        elif any(kw in message_lower for kw in ("execute_python", "ejecuta script python", "ejecutar script python")):
            intent_type = IntentType.ACTION_EXECUTION
            target_capability = "execute_python"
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
