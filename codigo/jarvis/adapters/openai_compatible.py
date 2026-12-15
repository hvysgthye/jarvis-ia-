"""
Adaptador HTTP Puro OpenAI-Compatible sobre `httpx` con Guardia Fail-Closed LOCAL_ONLY (ADR-022 / G07).

Garantías:
- Cero dependencias de SDKs propietarios (usa exclusivamente `httpx` y biblioteca estándar).
- Guardia fail-closed de salida antes de abrir cualquier socket/conexión HTTP:
  si `privacy_scope == "LOCAL_ONLY"` o `offline_mode=True` y `base_url` no es loopback
  (`127.0.0.1`, `localhost`, `::1`), lanza `PrivacyEgressViolationError`.
- Inferencia `chat_complete()` (`POST /v1/chat/completions`) y streaming SSE `stream_chat_complete()`
  (`data: ...` / `data: [DONE]`), con reintentos acotados únicamente ante HTTP 429/5xx o timeouts de transporte.
"""

from dataclasses import dataclass, field
import ipaddress
import json
import os
import re
import time
from types import MappingProxyType
from typing import Any, Callable, Dict, FrozenSet, Iterable, Iterator, List, Mapping, Optional, Tuple
from urllib.parse import urlparse

import httpx

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_SINGLE_LABEL_DNS_RE = re.compile(r"^[a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?$")
_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


def _is_safe_trusted_local_host(host: str) -> bool:
    """
    Valida que un host declarado en `JARVIS_TRUSTED_LOCAL_LLM_HOSTS` sea estrictamente
    local/privado (loopback, IP RFC1918/ULA/link-local, servicio interno Docker sin puntos,
    o sufijo `.local` / `.internal`), rechazando IPs o dominios públicos externos.
    """
    cleaned = (host or "").strip().lower().strip("[]")
    if not cleaned:
        return False
    if cleaned in _LOOPBACK_HOSTS:
        return True
    try:
        ip = ipaddress.ip_address(cleaned)
        return bool(ip.is_loopback or ip.is_private or ip.is_link_local)
    except ValueError:
        pass
    if cleaned.endswith(".local") or cleaned.endswith(".internal"):
        labels = cleaned.split(".")
        return all(_SINGLE_LABEL_DNS_RE.match(lbl) for lbl in labels if lbl)
    # Nombre de servicio DNS interno de Docker Compose (una sola etiqueta, sin dominio público)
    return bool(_SINGLE_LABEL_DNS_RE.match(cleaned))


def get_trusted_local_llm_hosts(extra_hosts: Optional[Iterable[str]] = None) -> FrozenSet[str]:
    """Retorna el conjunto efectivo de hosts locales confiables para `LOCAL_ONLY`."""
    trusted = set(_LOOPBACK_HOSTS)
    raw_env = os.environ.get("JARVIS_TRUSTED_LOCAL_LLM_HOSTS", "")
    for item in raw_env.split(","):
        cand = item.strip().lower().strip("[]")
        if cand and _is_safe_trusted_local_host(cand):
            trusted.add(cand)
    if extra_hosts is not None:
        for item in extra_hosts:
            cand = str(item or "").strip().lower().strip("[]")
            if cand and _is_safe_trusted_local_host(cand):
                trusted.add(cand)
    return frozenset(trusted)


def is_trusted_local_base_url(
    base_url: str,
    extra_trusted_hosts: Optional[Iterable[str]] = None,
) -> bool:
    """
    Valida que `base_url` use HTTP/HTTPS y apunte a loopback o a un host interno
    explícitamente declarado en `JARVIS_TRUSTED_LOCAL_LLM_HOSTS` (p. ej. `http://ollama:11434`).
    """
    if not isinstance(base_url, str) or not base_url.strip():
        return False
    parsed = urlparse(base_url.strip())
    if parsed.scheme.lower() not in ("http", "https"):
        return False
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return False
    return host in get_trusted_local_llm_hosts(extra_hosts=extra_trusted_hosts)


class PrivacyEgressViolationError(PermissionError):
    """Lanzada fail-closed cuando una solicitud LOCAL_ONLY u offline intenta salir a un endpoint no loopback."""

    def __init__(
        self,
        message: str,
        *,
        base_url: str = "",
        privacy_scope: str = "",
        offline_mode: bool = False,
    ) -> None:
        super().__init__(message)
        self.base_url = base_url
        self.privacy_scope = privacy_scope
        self.offline_mode = offline_mode


def is_loopback_base_url(base_url: str) -> bool:
    """Valida estrictamente que `base_url` use HTTP/HTTPS apuntando solo a 127.0.0.1, localhost o ::1."""
    if not isinstance(base_url, str) or not base_url.strip():
        return False
    parsed = urlparse(base_url.strip())
    if parsed.scheme.lower() not in ("http", "https"):
        return False
    host = (parsed.hostname or "").strip().lower()
    return host in _LOOPBACK_HOSTS


@dataclass(frozen=True)
class OpenAICompatibleConfig:
    """Configuración inmutable para cualquier servidor HTTP compatible con `/v1/chat/completions`."""

    base_url: str
    api_key: str = ""
    model: str = "local-model"
    timeout_s: float = 30.0
    max_retries: int = 2
    offline_mode: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.base_url, str) or not self.base_url.strip():
            raise ValueError("base_url no puede estar vacío.")
        parsed = urlparse(self.base_url.strip())
        if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
            raise ValueError(f"base_url inválida: {self.base_url!r}")
        if float(self.timeout_s) <= 0.0:
            raise ValueError("timeout_s debe ser > 0.")
        if int(self.max_retries) < 0:
            raise ValueError("max_retries debe ser >= 0.")


@dataclass(frozen=True)
class ChatCompletionMessage:
    role: str
    content: str


@dataclass(frozen=True)
class OpenAICompatibleRequest:
    messages: Tuple[ChatCompletionMessage, ...]
    model: Optional[str] = None
    temperature: float = 0.2
    max_tokens: Optional[int] = None
    privacy_scope: str = "PRIVATE"
    workspace_id: str = "default"
    stream: bool = False
    extra_headers: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        msgs = tuple(self.messages) if self.messages else ()
        if not msgs:
            raise ValueError("OpenAICompatibleRequest requiere al menos un ChatCompletionMessage.")
        hdrs = MappingProxyType(dict(self.extra_headers)) if self.extra_headers else MappingProxyType({})
        object.__setattr__(self, "messages", msgs)
        object.__setattr__(self, "extra_headers", hdrs)


@dataclass(frozen=True)
class OpenAICompatibleResponse:
    model: str
    content: str
    finish_reason: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    latency_ms: float
    status_code: int
    attempts: int


class OpenAICompatibleAdapter:
    """Cliente HTTP puro sobre `httpx` para endpoints `/v1/chat/completions` con guardia fail-closed."""

    def __init__(
        self,
        config: OpenAICompatibleConfig,
        *,
        transport: Optional[httpx.BaseTransport] = None,
        sleep_fn: Optional[Callable[[float], None]] = None,
    ) -> None:
        self.config = config
        self._transport = transport
        self._sleep_fn: Callable[[float], None] = sleep_fn or time.sleep

    def _redact(self, text: str) -> str:
        if self.config.api_key:
            return text.replace(self.config.api_key, "[REDACTED_API_KEY]")
        return text

    def _enforce_egress_guard(self, privacy_scope: str) -> None:
        scope_norm = (privacy_scope or "").strip().upper()
        if scope_norm == "LOCAL_ONLY" or self.config.offline_mode:
            if not is_trusted_local_base_url(self.config.base_url):
                reason = (
                    "offline_mode=True"
                    if self.config.offline_mode
                    else "privacy_scope='LOCAL_ONLY'"
                )
                raise PrivacyEgressViolationError(
                    f"Bloqueo fail-closed (ADR-022): {reason} prohíbe salida hacia endpoint no confiable '{self.config.base_url}'.",
                    base_url=self.config.base_url,
                    privacy_scope=scope_norm,
                    offline_mode=self.config.offline_mode,
                )

    def _completions_url(self) -> str:
        base = self.config.base_url.strip().rstrip("/")
        if base.endswith("/v1"):
            return f"{base}/chat/completions"
        if base.endswith("/v1/chat/completions"):
            return base
        return f"{base}/v1/chat/completions"

    def _build_headers(self, request: OpenAICompatibleRequest) -> Dict[str, str]:
        headers: Dict[str, str] = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream" if request.stream else "application/json",
        }
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        for k, v in request.extra_headers.items():
            headers[str(k)] = str(v)
        return headers

    def _build_payload(self, request: OpenAICompatibleRequest, *, stream: bool) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "model": (request.model or self.config.model),
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
            "temperature": float(request.temperature),
            "stream": bool(stream),
        }
        if request.max_tokens is not None:
            payload["max_tokens"] = int(request.max_tokens)
        return payload

    def _make_client(self) -> httpx.Client:
        kwargs: Dict[str, Any] = {"timeout": float(self.config.timeout_s)}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.Client(**kwargs)

    @staticmethod
    def _is_retryable_status(status_code: int) -> bool:
        return status_code in _RETRYABLE_STATUS_CODES or (500 <= status_code < 600)

    def _backoff_delay(self, attempt_index: int) -> float:
        return min(2.0, 0.05 * (2 ** attempt_index))

    def chat_complete(self, request: OpenAICompatibleRequest) -> OpenAICompatibleResponse:
        """Ejecuta POST /v1/chat/completions con guardia LOCAL_ONLY y reintentos acotados en 429/5xx/timeouts."""
        self._enforce_egress_guard(request.privacy_scope)

        url = self._completions_url()
        headers = self._build_headers(request)
        payload = self._build_payload(request, stream=False)
        max_attempts = 1 + int(self.config.max_retries)
        t0 = time.perf_counter()
        last_error: Optional[Exception] = None

        with self._make_client() as client:
            for attempt in range(1, max_attempts + 1):
                try:
                    resp = client.post(url, headers=headers, json=payload)
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    last_error = exc
                    if attempt < max_attempts:
                        self._sleep_fn(self._backoff_delay(attempt - 1))
                        continue
                    raise RuntimeError(
                        self._redact(
                            f"Error de transporte/timeout en OpenAICompatibleAdapter tras {attempt} intento(s): {exc}"
                        )
                    ) from exc

                if resp.status_code == 200:
                    try:
                        data = resp.json()
                    except (ValueError, json.JSONDecodeError) as exc:
                        raise RuntimeError(
                            self._redact(
                                f"Respuesta JSON malformada en {url}: {exc} (body={resp.text[:200]})"
                            )
                        ) from exc
                    if not isinstance(data, dict):
                        raise RuntimeError(
                            self._redact(
                                f"Respuesta JSON inválida en {url}: se esperaba objeto, recibido {type(data).__name__}"
                            )
                        )
                    raw_choices = data.get("choices")
                    choices = raw_choices if isinstance(raw_choices, list) else []
                    first_choice = choices[0] if (choices and isinstance(choices[0], dict)) else {}
                    raw_msg = first_choice.get("message")
                    msg = raw_msg if isinstance(raw_msg, dict) else {}
                    content = str(msg.get("content") or msg.get("reasoning") or msg.get("reasoning_content") or "")
                    finish_reason = str(first_choice.get("finish_reason") or "stop")
                    raw_usage = data.get("usage")
                    usage = raw_usage if isinstance(raw_usage, dict) else {}
                    try:
                        prompt_tokens = int(usage.get("prompt_tokens") or 0)
                    except (TypeError, ValueError):
                        prompt_tokens = 0
                    try:
                        completion_tokens = int(usage.get("completion_tokens") or 0)
                    except (TypeError, ValueError):
                        completion_tokens = 0
                    try:
                        total_tokens = int(usage.get("total_tokens") or (prompt_tokens + completion_tokens))
                    except (TypeError, ValueError):
                        total_tokens = prompt_tokens + completion_tokens
                    elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    return OpenAICompatibleResponse(
                        model=str(data.get("model") or payload["model"]),
                        content=content,
                        finish_reason=finish_reason,
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        total_tokens=total_tokens,
                        latency_ms=round(elapsed_ms, 4),
                        status_code=200,
                        attempts=attempt,
                    )

                if self._is_retryable_status(resp.status_code) and attempt < max_attempts:
                    self._sleep_fn(self._backoff_delay(attempt - 1))
                    continue

                body_preview = self._redact(resp.text[:300])
                raise RuntimeError(
                    f"HTTP {resp.status_code} en {url} (intento {attempt}/{max_attempts}): {body_preview}"
                )

        raise RuntimeError(self._redact(f"Fallo inesperado en chat_complete: {last_error}"))

    def stream_chat_complete(self, request: OpenAICompatibleRequest) -> Iterator[str]:
        """Ejecuta streaming SSE (`data: ...` / `data: [DONE]`) con guardia fail-closed previa a la conexión."""
        self._enforce_egress_guard(request.privacy_scope)
        return self._stream_generator(request)

    def _stream_generator(self, request: OpenAICompatibleRequest) -> Iterator[str]:
        url = self._completions_url()
        headers = self._build_headers(
            OpenAICompatibleRequest(
                messages=request.messages,
                model=request.model,
                temperature=request.temperature,
                max_tokens=request.max_tokens,
                privacy_scope=request.privacy_scope,
                workspace_id=request.workspace_id,
                stream=True,
                extra_headers=request.extra_headers,
            )
        )
        payload = self._build_payload(request, stream=True)
        max_attempts = 1 + int(self.config.max_retries)

        with self._make_client() as client:
            for attempt in range(1, max_attempts + 1):
                emitted_any = False
                try:
                    with client.stream("POST", url, headers=headers, json=payload) as resp:
                        if resp.status_code != 200:
                            body_bytes = resp.read()
                            body_preview = self._redact(body_bytes.decode("utf-8", errors="replace")[:300])
                            if self._is_retryable_status(resp.status_code) and attempt < max_attempts:
                                self._sleep_fn(self._backoff_delay(attempt - 1))
                                continue
                            raise RuntimeError(
                                f"HTTP {resp.status_code} en streaming {url}: {body_preview}"
                            )

                        for raw_line in resp.iter_lines():
                            line = raw_line.strip()
                            if not line or not line.startswith("data:"):
                                continue
                            data_str = line[5:].strip()
                            if data_str == "[DONE]":
                                return
                            try:
                                chunk = json.loads(data_str)
                            except (ValueError, json.JSONDecodeError) as exc:
                                raise RuntimeError(
                                    self._redact(
                                        f"Chunk SSE JSON malformado en streaming {url}: {exc}"
                                    )
                                ) from exc
                            if not isinstance(chunk, dict):
                                raise RuntimeError(
                                    self._redact(
                                        f"Chunk SSE inválido en streaming {url}: se esperaba objeto JSON"
                                    )
                                )
                            raw_choices = chunk.get("choices")
                            if not isinstance(raw_choices, list) or not raw_choices:
                                continue
                            first_choice = raw_choices[0] if isinstance(raw_choices[0], dict) else {}
                            raw_delta = first_choice.get("delta")
                            delta = raw_delta if isinstance(raw_delta, dict) else {}
                            piece = delta.get("content") or delta.get("reasoning") or delta.get("reasoning_content")
                            if isinstance(piece, str) and piece:
                                emitted_any = True
                                yield piece
                        return
                except (httpx.TimeoutException, httpx.TransportError, httpx.HTTPError) as exc:
                    if not emitted_any and attempt < max_attempts:
                        self._sleep_fn(self._backoff_delay(attempt - 1))
                        continue
                    raise RuntimeError(
                        self._redact(
                            f"Error de transporte/timeout en stream_chat_complete tras {attempt} intento(s): {exc}"
                        )
                    ) from exc
