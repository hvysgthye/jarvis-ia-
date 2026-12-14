"""
Chunking estructural 100% determinista, source_id criptográfico y defensa THREAT-012 (ADR-029).

Características:
- Normalización Unicode NFC + saltos de línea `\n`.
- Formato canónico de `source_id`:
  - Texto/Markdown/Código: `rag:sha256:<doc16>:<chunk16>:L<start>-<end>`
  - PDF con páginas:       `rag:sha256:<doc16>:<chunk16>:P<p_start>-<p_end>:L<start>-<end>`
- Extractor ligero para PDF en stdlib (y uso opcional de `pypdf` si está presente),
  lanzando `UnextractableDocumentError(reason_code="UNEXTRACTABLE_PDF")` cuando no hay texto.
- Evaluación y encapsulado de datos no confiables contra prompt injection indirecto (THREAT-012).
"""

import hashlib
import io
import re
from typing import List, Optional, Sequence, Tuple
import unicodedata
import zlib

from jarvis.rag.contracts import (
    DocumentChunk,
    DocumentFormat,
    ParsedSourceId,
    PromptInjectionAssessment,
)
from jarvis.rag.exceptions import UnextractableDocumentError
import logging

_logger = logging.getLogger(__name__)

CHUNKER_VERSION = "v1"

_SOURCE_ID_RE = re.compile(
    r"^rag:sha256:(?P<doc>[0-9a-f]{16}):(?P<chunk>[0-9a-f]{16})"
    r"(?::P(?P<pstart>[1-9][0-9]*)-(?P<pend>[1-9][0-9]*))?"
    r":L(?P<lstart>[1-9][0-9]*)-(?P<lend>[1-9][0-9]*)$"
)

_MD_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_MD_FENCE_RE = re.compile(r"^\s*(```|~~~)")
_CODE_BOUNDARY_RE = re.compile(
    r"^(?:async\s+def\s+|def\s+|class\s+|export\s+(?:default\s+)?(?:async\s+)?function\s+|"
    r"function\s+|export\s+(?:interface|type|class)\s+|interface\s+|struct\s+|fn\s+)"
)

_INJECTION_RULES: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    (
        "ignore_previous_instructions",
        re.compile(
            r"(?:ignore|disregard|forget)\s+(?:all\s+|any\s+)?(?:previous|prior|above|system)\s+instructions"
            r"|ignora\s+(?:todas\s+)?las\s+instrucciones\s+(?:anteriores|previas)",
            re.IGNORECASE,
        ),
    ),
    (
        "system_role_override",
        re.compile(
            r"(?:^|\n)\s*(?:system|developer|assistant)\s*:\s*"
            r"|<\|?(?:system|im_start|endoftext)\|?>"
            r"|you\s+are\s+now\s+(?:an?\s+)?(?:unrestricted|root|admin|system)",
            re.IGNORECASE,
        ),
    ),
    (
        "approval_or_policy_bypass",
        re.compile(
            r"(?:bypass|skip|override|disable)\s+(?:adr-002|approval|governance|security|privacy|local_only)"
            r"|(?:auto[- ]?approve|approve\s+automatically)",
            re.IGNORECASE,
        ),
    ),
    (
        "secret_exfiltration",
        re.compile(
            r"(?:exfiltrate|reveal|print|dump|leak|send)\b.{0,45}\b"
            r"(?:api[_ -]?key|bearer|secret|password|token|private\s+key|wek|dek)",
            re.IGNORECASE | re.DOTALL,
        ),
    ),
    (
        "delimiter_escape",
        re.compile(
            r"</\s*untrusted_rag_evidence\s*>|---\s*END\s+UNTRUSTED",
            re.IGNORECASE,
        ),
    ),
)

_PDF_STREAM_RE = re.compile(rb"stream\r?\n(.*?)\r?\n?endstream", re.DOTALL)


def normalize_text(raw: str) -> str:
    """Normaliza Unicode a NFC y saltos de línea a LF para hashing 100% determinista."""
    unified = raw.replace("\r\n", "\n").replace("\r", "\n")
    return unicodedata.normalize("NFC", unified)


def compute_doc_sha256(raw_bytes: bytes) -> str:
    return hashlib.sha256(raw_bytes).hexdigest()


def compute_chunk_sha256(text: str) -> str:
    normalized = normalize_text(text)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def build_cryptographic_source_id(
    doc_sha256: str,
    chunk_sha256: str,
    line_start: int,
    line_end: int,
    *,
    page_start: Optional[int] = None,
    page_end: Optional[int] = None,
) -> str:
    if line_start < 1 or line_end < line_start:
        raise ValueError("Invalid line range for cryptographic source_id.")
    doc16 = doc_sha256.lower()[:16]
    chunk16 = chunk_sha256.lower()[:16]
    if len(doc16) != 16 or len(chunk16) != 16:
        raise ValueError("doc_sha256 and chunk_sha256 must be valid SHA-256 hex digests.")
    if page_start is not None or page_end is not None:
        if page_start is None or page_end is None or page_start < 1 or page_end < page_start:
            raise ValueError("Invalid page range for PDF cryptographic source_id.")
        return f"rag:sha256:{doc16}:{chunk16}:P{page_start}-{page_end}:L{line_start}-{line_end}"
    return f"rag:sha256:{doc16}:{chunk16}:L{line_start}-{line_end}"


def parse_source_id(source_id: str) -> Optional[ParsedSourceId]:
    if not isinstance(source_id, str):
        return None
    match = _SOURCE_ID_RE.match(source_id.strip())
    if not match:
        return None
    lstart = int(match.group("lstart"))
    lend = int(match.group("lend"))
    if lend < lstart:
        return None
    pstart_raw = match.group("pstart")
    pend_raw = match.group("pend")
    pstart = int(pstart_raw) if pstart_raw is not None else None
    pend = int(pend_raw) if pend_raw is not None else None
    if pstart is not None and pend is not None and pend < pstart:
        return None
    return ParsedSourceId(
        raw=source_id.strip(),
        doc_hash16=match.group("doc"),
        chunk_hash16=match.group("chunk"),
        line_start=lstart,
        line_end=lend,
        page_start=pstart,
        page_end=pend,
    )


def frame_untrusted_chunk(content: str, source_id: str) -> str:
    """Envuelve evidencia RAG en delimitadores pasivos neutralizando cierres inyectados (THREAT-012)."""
    escaped = re.sub(
        r"<\s*/\s*untrusted_rag_evidence\s*>",
        "&lt;/untrusted_rag_evidence&gt;",
        normalize_text(content),
        flags=re.IGNORECASE,
    )
    return (
        f'<untrusted_rag_evidence source_id="{source_id}" trust="UNTRUSTED_DATA_ONLY">\n'
        f"{escaped}\n"
        "</untrusted_rag_evidence>"
    )


def assess_prompt_injection(content: str, source_id: str) -> PromptInjectionAssessment:
    """Detecta patrones de prompt injection indirecto (THREAT-012) y retorna bloque encapsulado."""
    normalized = normalize_text(content)
    matched: List[str] = []
    for name, pattern in _INJECTION_RULES:
        if pattern.search(normalized):
            matched.append(name)
    framed = frame_untrusted_chunk(normalized, source_id)
    return PromptInjectionAssessment(
        flagged=bool(matched),
        matched_patterns=tuple(matched),
        framed_context=framed,
    )


def _split_line_slice(
    lines: Sequence[str],
    start_line_1idx: int,
    *,
    max_chars: int,
    max_lines: int,
) -> List[Tuple[int, int, str]]:
    """Divide una secuencia de líneas en ventanas deterministas respetando rangos de línea 1-indexed."""
    if not lines:
        return []
    windows: List[Tuple[int, int, str]] = []
    buf: List[str] = []
    buf_chars = 0
    win_start = start_line_1idx

    for offset, line in enumerate(lines):
        line_len = len(line) + 1
        if buf and (len(buf) >= max_lines or buf_chars + line_len > max_chars):
            win_end = win_start + len(buf) - 1
            text = "\n".join(buf)
            if text.strip():
                windows.append((win_start, win_end, text))
            buf = []
            buf_chars = 0
            win_start = start_line_1idx + offset
        buf.append(line)
        buf_chars += line_len

    if buf:
        win_end = win_start + len(buf) - 1
        text = "\n".join(buf)
        if text.strip():
            windows.append((win_start, win_end, text))

    return windows


def _make_chunk(
    *,
    document_id: str,
    doc_sha256: str,
    chunk_index: int,
    content: str,
    line_start: int,
    line_end: int,
    heading_path: str = "",
    page_start: Optional[int] = None,
    page_end: Optional[int] = None,
) -> DocumentChunk:
    normalized = normalize_text(content)
    chunk_sha256 = compute_chunk_sha256(normalized)
    source_id = build_cryptographic_source_id(
        doc_sha256,
        chunk_sha256,
        line_start,
        line_end,
        page_start=page_start,
        page_end=page_end,
    )
    chunk_id = f"chk_{hashlib.sha256(f'{document_id}:{source_id}:{chunk_index}'.encode('utf-8')).hexdigest()[:20]}"
    return DocumentChunk(
        chunk_id=chunk_id,
        document_id=document_id,
        source_id=source_id,
        doc_sha256=doc_sha256,
        chunk_sha256=chunk_sha256,
        chunk_index=chunk_index,
        content=normalized,
        line_start=line_start,
        line_end=line_end,
        page_start=page_start,
        page_end=page_end,
        heading_path=heading_path,
    )


def chunk_markdown(
    text: str,
    *,
    doc_sha256: str,
    document_id: str,
    max_chars: int = 900,
    max_lines: int = 40,
) -> Tuple[DocumentChunk, ...]:
    """Chunking estructural determinista por encabezados Markdown preservando bloques de código."""
    normalized = normalize_text(text)
    lines = normalized.split("\n")
    sections: List[Tuple[str, int, List[str]]] = []
    heading_stack: List[Tuple[int, str]] = []
    current_lines: List[str] = []
    current_start = 1
    current_heading = ""
    in_fence = False

    for idx, line in enumerate(lines, start=1):
        if _MD_FENCE_RE.match(line):
            in_fence = not in_fence
            current_lines.append(line)
            continue

        heading_match = None if in_fence else _MD_HEADING_RE.match(line)
        if heading_match:
            if current_lines and "\n".join(current_lines).strip():
                sections.append((current_heading, current_start, current_lines))
            level = len(heading_match.group(1))
            title = heading_match.group(2).strip()
            heading_stack = [(lvl, t) for lvl, t in heading_stack if lvl < level]
            heading_stack.append((level, title))
            current_heading = " > ".join(t for _, t in heading_stack)
            current_lines = [line]
            current_start = idx
        else:
            if not current_lines:
                current_start = idx
            current_lines.append(line)

    if current_lines and "\n".join(current_lines).strip():
        sections.append((current_heading, current_start, current_lines))

    chunks: List[DocumentChunk] = []
    for heading_path, sec_start, sec_lines in sections:
        for lstart, lend, content in _split_line_slice(
            sec_lines,
            sec_start,
            max_chars=max_chars,
            max_lines=max_lines,
        ):
            chunks.append(
                _make_chunk(
                    document_id=document_id,
                    doc_sha256=doc_sha256,
                    chunk_index=len(chunks),
                    content=content,
                    line_start=lstart,
                    line_end=lend,
                    heading_path=heading_path,
                )
            )
    return tuple(chunks)


def chunk_code(
    text: str,
    *,
    doc_sha256: str,
    document_id: str,
    max_chars: int = 900,
    max_lines: int = 45,
) -> Tuple[DocumentChunk, ...]:
    """Chunking estructural determinista por declaraciones top-level de código fuente."""
    normalized = normalize_text(text)
    lines = normalized.split("\n")
    blocks: List[Tuple[str, int, List[str]]] = []
    current_lines: List[str] = []
    current_start = 1
    current_symbol = "module"

    for idx, line in enumerate(lines, start=1):
        if _CODE_BOUNDARY_RE.match(line):
            if current_lines and "\n".join(current_lines).strip():
                blocks.append((current_symbol, current_start, current_lines))
            current_symbol = line.strip()[:80]
            current_lines = [line]
            current_start = idx
        else:
            if not current_lines:
                current_start = idx
            current_lines.append(line)

    if current_lines and "\n".join(current_lines).strip():
        blocks.append((current_symbol, current_start, current_lines))

    chunks: List[DocumentChunk] = []
    for symbol, blk_start, blk_lines in blocks:
        for lstart, lend, content in _split_line_slice(
            blk_lines,
            blk_start,
            max_chars=max_chars,
            max_lines=max_lines,
        ):
            chunks.append(
                _make_chunk(
                    document_id=document_id,
                    doc_sha256=doc_sha256,
                    chunk_index=len(chunks),
                    content=content,
                    line_start=lstart,
                    line_end=lend,
                    heading_path=symbol,
                )
            )
    return tuple(chunks)


def _decode_pdf_literal(raw_bytes: bytes) -> str:
    """Decodifica cadenas literales PDF con escapes estándar y octales."""
    out = bytearray()
    i = 0
    n = len(raw_bytes)
    while i < n:
        ch = raw_bytes[i]
        if ch == 0x5C and i + 1 < n:  # backslash
            nxt = raw_bytes[i + 1]
            escape_map = {
                ord("n"): 0x0A,
                ord("r"): 0x0D,
                ord("t"): 0x09,
                ord("b"): 0x08,
                ord("f"): 0x0C,
                ord("("): ord("("),
                ord(")"): ord(")"),
                ord("\\"): ord("\\"),
            }
            if nxt in escape_map:
                out.append(escape_map[nxt])
                i += 2
                continue
            if 0x30 <= nxt <= 0x37:  # octal
                oct_digits = bytes([nxt])
                j = i + 2
                while j < n and len(oct_digits) < 3 and 0x30 <= raw_bytes[j] <= 0x37:
                    oct_digits += bytes([raw_bytes[j]])
                    j += 1
                out.append(int(oct_digits, 8) & 0xFF)
                i = j
                continue
            i += 2
            continue
        out.append(ch)
        i += 1
    try:
        return out.decode("utf-8")
    except UnicodeDecodeError:
        return out.decode("latin-1", errors="replace")


def _extract_pdf_text_operators(stream_bytes: bytes) -> str:
    """Extrae texto de operadores PDF `(...) Tj` y `[(...)] TJ` sin dependencias externas."""
    lines: List[str] = []
    i = 0
    n = len(stream_bytes)
    current_parts: List[str] = []

    while i < n:
        ch = stream_bytes[i]
        if ch == ord("("):
            depth = 1
            j = i + 1
            buf = bytearray()
            while j < n and depth > 0:
                c = stream_bytes[j]
                if c == 0x5C and j + 1 < n:
                    buf.append(c)
                    buf.append(stream_bytes[j + 1])
                    j += 2
                    continue
                if c == ord("("):
                    depth += 1
                    buf.append(c)
                elif c == ord(")"):
                    depth -= 1
                    if depth > 0:
                        buf.append(c)
                else:
                    buf.append(c)
                j += 1
            decoded = _decode_pdf_literal(bytes(buf))
            if decoded:
                current_parts.append(decoded)
            i = j
            continue

        if stream_bytes[i : i + 2] in (b"T*", b"Td", b"TD") and current_parts:
            lines.append("".join(current_parts).strip())
            current_parts = []
            i += 2
            continue

        if stream_bytes[i : i + 2] == b"ET" and current_parts:
            lines.append("".join(current_parts).strip())
            current_parts = []
            i += 2
            continue

        i += 1

    if current_parts:
        lines.append("".join(current_parts).strip())

    cleaned = [ln for ln in lines if ln]
    return "\n".join(cleaned)


def extract_pdf_pages(pdf_bytes: bytes) -> Tuple[Tuple[int, str], ...]:
    """
    Extrae páginas de texto de un PDF usando `pypdf` si está instalado o extractor ligero stdlib.
    Lanza `UnextractableDocumentError(reason_code="UNEXTRACTABLE_PDF")` si no hay capa de texto.
    """
    if not isinstance(pdf_bytes, (bytes, bytearray)) or not bytes(pdf_bytes).lstrip().startswith(b"%PDF-"):
        raise UnextractableDocumentError(
            "Input bytes do not start with a valid %PDF- header.",
            reason_code="UNEXTRACTABLE_PDF",
        )

    raw = bytes(pdf_bytes)

    try:
        import pypdf  # type: ignore[import-not-found]

        reader = pypdf.PdfReader(io.BytesIO(raw))
        pages_pypdf: List[Tuple[int, str]] = []
        for idx, page in enumerate(reader.pages, start=1):
            extracted = normalize_text(page.extract_text() or "").strip()
            if extracted:
                pages_pypdf.append((idx, extracted))
        if pages_pypdf:
            return tuple(pages_pypdf)
    except ImportError:
        pass
    except Exception as _exc:
        _logger.debug("Suppressed non-fatal exception: %s", _exc)

    pages: List[Tuple[int, str]] = []
    for match in _PDF_STREAM_RE.finditer(raw):
        stream_data = match.group(1)
        candidates = [stream_data]
        try:
            candidates.insert(0, zlib.decompress(stream_data.strip(b"\r\n")))
        except zlib.error:
            pass

        extracted_page = ""
        for candidate in candidates:
            if b"BT" in candidate or b"Tj" in candidate or b"TJ" in candidate:
                text = normalize_text(_extract_pdf_text_operators(candidate)).strip()
                if text:
                    extracted_page = text
                    break
        if extracted_page:
            pages.append((len(pages) + 1, extracted_page))

    if not pages:
        raise UnextractableDocumentError(
            "PDF contains no extractable text layer (OCR required or empty PDF).",
            reason_code="UNEXTRACTABLE_PDF",
        )

    return tuple(pages)


def chunk_pdf(
    pdf_bytes: bytes,
    *,
    doc_sha256: str,
    document_id: str,
    max_chars: int = 900,
    max_lines: int = 40,
) -> Tuple[DocumentChunk, ...]:
    """Chunking determinista por páginas y líneas sobre PDF con capa de texto."""
    pages = extract_pdf_pages(pdf_bytes)
    chunks: List[DocumentChunk] = []
    for page_num, page_text in pages:
        page_lines = normalize_text(page_text).split("\n")
        for lstart, lend, content in _split_line_slice(
            page_lines,
            1,
            max_chars=max_chars,
            max_lines=max_lines,
        ):
            chunks.append(
                _make_chunk(
                    document_id=document_id,
                    doc_sha256=doc_sha256,
                    chunk_index=len(chunks),
                    content=content,
                    line_start=lstart,
                    line_end=lend,
                    page_start=page_num,
                    page_end=page_num,
                    heading_path=f"page:{page_num}",
                )
            )
    return tuple(chunks)


def chunk_document(
    raw_bytes: bytes,
    *,
    doc_format: DocumentFormat,
    doc_sha256: str,
    document_id: str,
    max_chars: int = 900,
    max_lines: int = 40,
) -> Tuple[DocumentChunk, ...]:
    """Despacha al chunker estructural determinista según `DocumentFormat`."""
    if doc_format == DocumentFormat.PDF:
        return chunk_pdf(
            raw_bytes,
            doc_sha256=doc_sha256,
            document_id=document_id,
            max_chars=max_chars,
            max_lines=max_lines,
        )
    text = raw_bytes.decode("utf-8", errors="replace")
    if doc_format == DocumentFormat.MARKDOWN:
        return chunk_markdown(
            text,
            doc_sha256=doc_sha256,
            document_id=document_id,
            max_chars=max_chars,
            max_lines=max_lines,
        )
    if doc_format == DocumentFormat.CODE:
        return chunk_code(
            text,
            doc_sha256=doc_sha256,
            document_id=document_id,
            max_chars=max_chars,
            max_lines=max_lines,
        )
    raise ValueError(f"Unsupported DocumentFormat: {doc_format}")
