"""
Contratos inmutables para Ingestión Documental Local y RAG Verificable (Fase 14 — ADR-029).

Reglas constitucionales:
- Todos los contratos de datos son @dataclass(frozen=True) o Enum.
- Sin dependencias hacia capas superiores (DAG estricto, 0 ciclos Tarjan SCC).
"""

from dataclasses import dataclass
from enum import Enum
from typing import Optional, Tuple

from jarvis.memory.contracts import PrivacyClassification


class DocumentFormat(str, Enum):
    MARKDOWN = "markdown"
    CODE = "code"
    PDF = "pdf"


@dataclass(frozen=True)
class ParsedSourceId:
    raw: str
    doc_hash16: str
    chunk_hash16: str
    line_start: int
    line_end: int
    page_start: Optional[int] = None
    page_end: Optional[int] = None


@dataclass(frozen=True)
class DocumentChunk:
    chunk_id: str
    document_id: str
    source_id: str
    doc_sha256: str
    chunk_sha256: str
    chunk_index: int
    content: str
    line_start: int
    line_end: int
    page_start: Optional[int] = None
    page_end: Optional[int] = None
    heading_path: str = ""


@dataclass(frozen=True)
class PromptInjectionAssessment:
    flagged: bool
    matched_patterns: Tuple[str, ...]
    framed_context: str


@dataclass(frozen=True)
class IngestedDocument:
    document_id: str
    workspace_id: str
    user_id: str
    relative_path: str
    doc_format: DocumentFormat
    doc_sha256: str
    chunker_version: str
    privacy_classification: PrivacyClassification
    chunk_count: int
    source_ids: Tuple[str, ...]
    injection_alerts: Tuple[str, ...]
    created_at: float


@dataclass(frozen=True)
class RAGRetrievedChunk:
    source_id: str
    document_id: str
    workspace_id: str
    user_id: str
    relative_path: str
    doc_format: DocumentFormat
    line_start: int
    line_end: int
    page_start: Optional[int]
    page_end: Optional[int]
    heading_path: str
    content: str
    framed_untrusted_context: str
    lexical_score: float
    vector_score: float
    rrf_score: float
    injection_flagged: bool
    injection_patterns: Tuple[str, ...]


@dataclass(frozen=True)
class SourceVerificationResult:
    valid: bool
    source_id: str
    workspace_id: str
    user_id: str
    document_id: Optional[str]
    relative_path: Optional[str]
    chunk_sha256: Optional[str]
    reason: str
    line_start: Optional[int] = None
    line_end: Optional[int] = None
    page_start: Optional[int] = None
    page_end: Optional[int] = None
    excerpt: Optional[str] = None
