"""
Proveedores de Embeddings para JARVIS IA (Fase F).
Ecosistema activo: GeminiEmbeddingProvider, OllamaEmbeddingProvider y DeterministicEmbeddingProvider.
"""

from abc import ABC, abstractmethod
from array import array
import hashlib
import json
import math
import os
import re
import sqlite3
import struct
import sys
import urllib.parse
from typing import Any, Dict, List, Optional, Sequence, Union
import httpx
import logging

_logger = logging.getLogger(__name__)

try:
    import sqlite_vec as _sqlite_vec
except ImportError:
    _sqlite_vec = None  # type: ignore[assignment]


_FLOAT32_MAX_ABS = 3.4e38


def pack_vector_f32(vec: Sequence[float]) -> bytes:
    """Empaqueta un vector de floats finitos en rango float32 a BLOB binario compacto little-endian."""
    if not vec:
        return b""
    validated: List[float] = []
    for idx, raw_v in enumerate(vec):
        val = float(raw_v)
        if not math.isfinite(val) or abs(val) > _FLOAT32_MAX_ABS:
            raise ValueError(
                f"Elemento de vector inválido en índice {idx}: debe ser finito y abs(v) <= {_FLOAT32_MAX_ABS:g} (recibido {raw_v!r})"
            )
        validated.append(val)
    arr = array("f", validated)
    if sys.byteorder != "little":
        arr.byteswap()
    return arr.tobytes()


def unpack_vector_f32(raw: Union[bytes, bytearray, memoryview, str, None]) -> List[float]:
    """Desempaqueta un vector desde BLOB float32 little-endian o lectura migratoria legacy JSON TEXT."""
    if raw is None:
        return []
    if isinstance(raw, (bytes, bytearray, memoryview)):
        buf = bytes(raw)
        if not buf or (len(buf) % 4) != 0:
            return []
        arr = array("f")
        arr.frombytes(buf)
        if sys.byteorder != "little":
            arr.byteswap()
        return list(arr)
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return []
        try:
            parsed = json.loads(text)
            return [float(x) for x in parsed] if isinstance(parsed, list) else []
        except (ValueError, TypeError):
            return []
    return []


def vector_norm(vec: Sequence[float]) -> float:
    if not vec:
        return 0.0
    norm_sq = 0.0
    for raw_v in vec:
        v = float(raw_v)
        if not math.isfinite(v):
            return 0.0
        norm_sq += v * v
    if not math.isfinite(norm_sq) or norm_sq <= 0.0:
        return 0.0
    norm = math.sqrt(norm_sq)
    return norm if math.isfinite(norm) else 0.0


def cosine_similarity_f32(
    query_vec: Sequence[float],
    query_norm: float,
    blob: Union[bytes, bytearray, memoryview, None],
    legacy_json: Optional[str] = None,
) -> float:
    """Calcula similitud coseno directamente desde BLOB float32 (con fallback migratorio JSON)."""
    if not query_vec or not math.isfinite(query_norm) or query_norm <= 0.0:
        return 0.0
    if blob is not None:
        buf = bytes(blob)
        n = len(query_vec)
        if len(buf) != n * 4:
            return 0.0
        vals = struct.unpack(f"<{n}f", buf)
    elif legacy_json:
        vals_list = unpack_vector_f32(legacy_json)
        if len(vals_list) != len(query_vec):
            return 0.0
        vals = tuple(vals_list)
    else:
        return 0.0

    dot = 0.0
    norm_sq = 0.0
    for a, b in zip(query_vec, vals):
        if not (math.isfinite(a) and math.isfinite(b)):
            return 0.0
        dot += a * b
        norm_sq += b * b
    if not math.isfinite(norm_sq) or norm_sq <= 0.0 or not math.isfinite(dot):
        return 0.0
    denom = query_norm * math.sqrt(norm_sq)
    if not math.isfinite(denom) or denom <= 0.0:
        return 0.0
    sim = dot / denom
    if not math.isfinite(sim):
        return 0.0
    return max(-1.0, min(1.0, sim))


def try_load_sqlite_vec(conn: sqlite3.Connection) -> bool:
    """Carga opcionalmente la extensión nativa `sqlite-vec` (`vec0`) si está instalada en el entorno."""
    if _sqlite_vec is None:
        return False
    enable_fn = getattr(conn, "enable_load_extension", None)
    if not callable(enable_fn):
        return False
    try:
        enable_fn(True)
        _sqlite_vec.load(conn)
        return True
    except Exception:  # noqa: BLE001
        return False
    finally:
        try:
            enable_fn(False)
        except Exception as _exc:  # noqa: BLE001
            _logger.debug("Suppressed non-fatal exception: %s", _exc)


_GEMINI_KEY_RE = re.compile(r"(?:AIza[0-9A-Za-z_-]+|AQ\.[0-9A-Za-z._-]+)")


def _redact(text: str, api_key: str) -> str:
    cleaned = _GEMINI_KEY_RE.sub("[REDACTED_KEY]", text)
    if api_key:
        cleaned = cleaned.replace(api_key, "[REDACTED_KEY]")
    return cleaned


class EmbeddingProvider(ABC):
    @abstractmethod
    def get_embedding(self, text: str) -> List[float]:
        pass


class DeterministicEmbeddingProvider(EmbeddingProvider):
    """
    Proveedor de embeddings local, estricto y determinista.
    Genera vectores normalizados para pruebas reproducibles y fallback offline.
    """

    def __init__(self, dimensions: int = 128):
        self.dimensions = dimensions

    def get_embedding(self, text: str) -> List[float]:
        vec = [0.0] * self.dimensions
        if not text:
            return vec

        for word in text.lower().split():
            cleaned = word.strip(".,;:!?()[]{}")
            if not cleaned:
                continue
            idx = (
                int(hashlib.blake2b(cleaned.encode("utf-8"), digest_size=8, person=b"jarvis").hexdigest(), 16)
                % self.dimensions
            )
            vec[idx] += 1.0

        norm = math.sqrt(sum(v * v for v in vec))
        if norm > 0:
            vec = [v / norm for v in vec]
        return vec


class GeminiEmbeddingProvider(EmbeddingProvider):
    """Proveedor de embeddings densos usando Google Gemini API (gemini-embedding-001) sobre httpx."""

    _BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
    _VERTEX_EXPRESS_BASE_URL = "https://aiplatform.googleapis.com/v1/publishers/google"

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        timeout_seconds: float = 15.0,
        transport: Optional[httpx.BaseTransport] = None,
        base_url: Optional[str] = None,
    ):
        self.api_key = (api_key if api_key is not None else os.environ.get("GEMINI_API_KEY", "")).strip()
        resolved_model = model if model is not None else (os.environ.get("JARVIS_GEMINI_EMBEDDING_MODEL", "").strip() or "gemini-embedding-001")
        self.model = resolved_model
        self.timeout_seconds = float(timeout_seconds)
        self._transport = transport
        env_base = os.environ.get("JARVIS_GEMINI_BASE_URL", "").strip()
        resolved_base = base_url or env_base or self._BASE_URL
        self._base_url = resolved_base.rstrip("/")

    def _make_client(self) -> httpx.Client:
        kwargs: Dict[str, Any] = {"timeout": self.timeout_seconds}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.Client(**kwargs)

    def get_embedding(self, text: str) -> List[float]:
        if not self.api_key:
            raise RuntimeError("GEMINI_API_KEY missing for GeminiEmbeddingProvider")
        if not text:
            return []

        endpoint = f"{self._base_url}/models/{self.model}:embedContent"
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self.api_key,
        }
        payload: Dict[str, Any] = {
            "content": {"parts": [{"text": text}]},
        }
        if "aiplatform.googleapis.com" not in self._base_url:
            payload["model"] = f"models/{self.model}"
        try:
            with self._make_client() as client:
                resp = client.post(endpoint, headers=headers, json=payload)
            if resp.status_code >= 400:
                raise RuntimeError(f"HTTP {resp.status_code}: {_redact(resp.text[:200], self.api_key)}")
            data = resp.json()
            values = (data.get("embedding") or {}).get("values")
            if not isinstance(values, list):
                raise RuntimeError("Missing 'embedding.values' in Gemini response")
            return [float(v) for v in values]
        except Exception as exc:
            raise RuntimeError(f"Gemini Embedding API failed: {_redact(str(exc), self.api_key)}") from exc


class OllamaEmbeddingProvider(EmbeddingProvider):
    """Proveedor de embeddings locales usando Ollama (/api/embed) sobre httpx."""

    def __init__(
        self,
        host_url: Optional[str] = None,
        model: Optional[str] = None,
        timeout_seconds: float = 15.0,
        transport: Optional[httpx.BaseTransport] = None,
    ):
        resolved_url = (
            host_url
            if host_url is not None
            else (
                os.environ.get("OLLAMA_BASE_URL")
                or os.environ.get("OLLAMA_HOST")
                or os.environ.get("JARVIS_OLLAMA_HOST")
                or "http://localhost:11434"
            )
        )
        parsed = urllib.parse.urlparse(resolved_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"URL de Ollama inválida para embeddings: {resolved_url}")
        self.host_url = resolved_url.rstrip("/")
        resolved_model = model if model is not None else (os.environ.get("JARVIS_OLLAMA_EMBEDDING_MODEL", "").strip() or "nomic-embed-text")
        self.model = resolved_model
        self.timeout_seconds = float(timeout_seconds)
        self._transport = transport

    def _make_client(self) -> httpx.Client:
        kwargs: Dict[str, Any] = {"timeout": self.timeout_seconds}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.Client(**kwargs)

    def get_embedding(self, text: str) -> List[float]:
        if not text:
            return []

        endpoint = f"{self.host_url}/api/embed"
        payload = {"model": self.model, "input": text}
        try:
            with self._make_client() as client:
                resp = client.post(endpoint, headers={"Content-Type": "application/json"}, json=payload)
            if resp.status_code >= 400:
                raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
            data = resp.json()
            embeddings = data.get("embeddings")
            if isinstance(embeddings, list) and embeddings and isinstance(embeddings[0], list):
                return [float(v) for v in embeddings[0]]
            single = data.get("embedding")
            if isinstance(single, list):
                return [float(v) for v in single]
            raise RuntimeError("Missing 'embeddings' in Ollama response")
        except Exception as exc:
            raise RuntimeError(f"Ollama Embedding API failed: {exc}") from exc


class HybridSemanticEmbeddingProvider(EmbeddingProvider):
    """Usa GeminiEmbeddingProvider cuando hay API key y cae automáticamente a OllamaEmbeddingProvider (nomic-embed-text)."""

    def __init__(
        self,
        gemini_provider: Optional[GeminiEmbeddingProvider] = None,
        ollama_provider: Optional[OllamaEmbeddingProvider] = None,
    ):
        self._gemini = gemini_provider if (gemini_provider and getattr(gemini_provider, "api_key", "")) else None
        self._ollama = ollama_provider or OllamaEmbeddingProvider()
        self.model = (
            str(getattr(self._gemini, "model", "gemini-embedding-001"))
            if self._gemini is not None
            else str(getattr(self._ollama, "model", "nomic-embed-text"))
        )

    def get_embedding(self, text: str) -> List[float]:
        if not text:
            return []
        if self._gemini is not None:
            try:
                return self._gemini.get_embedding(text)
            except Exception as exc:  # noqa: BLE001
                _logger.warning("GeminiEmbeddingProvider falló; usando fallback Ollama (nomic-embed-text): %s", exc)
        return self._ollama.get_embedding(text)
