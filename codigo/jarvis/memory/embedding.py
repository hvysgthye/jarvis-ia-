"""
Proveedores de Embeddings para JARVIS IA (Fase F).
Ecosistema activo: GeminiEmbeddingProvider, OllamaEmbeddingProvider y DeterministicEmbeddingProvider.
"""

from abc import ABC, abstractmethod
import hashlib
import math
import os
import re
import urllib.parse
from typing import Any, Dict, List, Optional
import httpx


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
            idx = int(hashlib.md5(cleaned.encode("utf-8")).hexdigest(), 16) % self.dimensions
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
