"""Paquete JARVIS RAG Local Verificable (Fase 14 — ADR-029)."""

from jarvis.rag.chunker import (
    CHUNKER_VERSION,
    assess_prompt_injection,
    build_cryptographic_source_id,
    chunk_code,
    chunk_document,
    chunk_markdown,
    chunk_pdf,
    compute_chunk_sha256,
    compute_doc_sha256,
    extract_pdf_pages,
    frame_untrusted_chunk,
    normalize_text,
    parse_source_id,
)
from jarvis.rag.contracts import (
    DocumentChunk,
    DocumentFormat,
    IngestedDocument,
    ParsedSourceId,
    PromptInjectionAssessment,
    RAGRetrievedChunk,
    SourceVerificationResult,
)
from jarvis.rag.exceptions import (
    RAGScopeViolationError,
    SourceCitationError,
    UnextractableDocumentError,
)
from jarvis.rag.store import LocalRAGStore

__all__ = [
    "CHUNKER_VERSION",
    "DocumentChunk",
    "DocumentFormat",
    "IngestedDocument",
    "LocalRAGStore",
    "ParsedSourceId",
    "PromptInjectionAssessment",
    "RAGRetrievedChunk",
    "RAGScopeViolationError",
    "SourceCitationError",
    "SourceVerificationResult",
    "UnextractableDocumentError",
    "assess_prompt_injection",
    "build_cryptographic_source_id",
    "chunk_code",
    "chunk_document",
    "chunk_markdown",
    "chunk_pdf",
    "compute_chunk_sha256",
    "compute_doc_sha256",
    "extract_pdf_pages",
    "frame_untrusted_chunk",
    "normalize_text",
    "parse_source_id",
]
