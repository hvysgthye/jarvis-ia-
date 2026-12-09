"""Excepciones tipadas fail-closed para el paquete JARVIS RAG (ADR-029)."""


class UnextractableDocumentError(ValueError):
    """Error tipado cuando un documento (p. ej. PDF escaneado sin texto) no es extraíble."""

    def __init__(self, message: str, *, reason_code: str = "UNEXTRACTABLE_PDF"):
        super().__init__(message)
        self.reason_code = reason_code


class RAGScopeViolationError(ValueError):
    """Error fail-closed ante scope (workspace_id, user_id) inválido o intento de acceso cruzado."""


class SourceCitationError(ValueError):
    """Error fail-closed cuando una afirmación FACT carece de source_id criptográficamente válido."""
