"""
Intelligence Gateway Soberano Local-First con Guardia LOCAL_ONLY y Streaming SSE (ADR-022 / ADR-024 / G08 / G12).

Garantías:
- Enrutamiento local-first: si `privacy_scope == "LOCAL_ONLY"` o `offline_mode=True`,
  enruta exclusivamente a un proveedor loopback (`127.0.0.1` / `localhost` / `::1`) y
  bloquea fail-closed si no existe nodo local disponible o si falla (0 llamadas a externos).
- Integración nativa con `LocalModelRuntimeProvider` (Ollama / llama.cpp): selecciona
  modelo por ruta cognitiva (`FAST_DIRECT` vs `DELIBERATIVE_7_PHASE`), propaga
  `degraded_model`, `ttft_ms` y `tokens_per_s`, y retorna estado `BLOCKED`
  (`LocalModelUnavailableError`) sin fallback externo silencioso.
- Streaming SSE extremo a extremo (`stream_chat`) con eventos tipados (`meta`, `delta`,
  `error`, `done`), sanitización de secretos por chunk, aborto inmediato del transporte
  `httpx` al cancelar/desconectar y backpressure con cola acotada.
- Validación fail-closed de `(workspace_id, user_id)` para impedir fugas cruzadas.
"""

from dataclasses import dataclass, field
import json
import queue
import re
import threading
import time
from types import MappingProxyType
from typing import Any, Iterator, List, Mapping, Optional, Sequence, Tuple
import uuid

from jarvis.adapters.local_runtime import (
    LocalModelRuntimeProvider,
    LocalModelUnavailableError,
    LocalRuntimeContractError,
    RuntimeAvailabilityState,
)
from jarvis.adapters.openai_compatible import (
    ChatCompletionMessage,
    OpenAICompatibleAdapter,
    OpenAICompatibleRequest,
    PrivacyEgressViolationError,
    is_loopback_base_url,
)

_VALID_PRIVACY_SCOPES = frozenset({"LOCAL_ONLY", "PRIVATE", "WORKSPACE"})

_SECRET_PATTERNS: Tuple[Tuple[re.Pattern, str], ...] = (
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-~+/=]{6,}"), "Bearer [REDACTED]"),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{10,}"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{12,}"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bAQ\.[0-9A-Za-z._\-]{10,}"), "[REDACTED_API_KEY]"),
    (re.compile(r"(?i)(api[_-]?key\s*[:=]\s*)['\"]?[A-Za-z0-9._\-]{6,}['\"]?"), r"\1[REDACTED]"),
)


class GatewayRoutingViolationError(PermissionError):
    """Error fail-closed ante violaciones de privacidad LOCAL_ONLY, offline_mode o alcance `(workspace_id, user_id)`."""

    def __init__(
        self,
        message: str,
        *,
        reason: str = "routing_violation",
        privacy_scope: str = "",
        workspace_id: str = "",
    ) -> None:
        super().__init__(message)
        self.reason = reason
        self.privacy_scope = privacy_scope
        self.workspace_id = workspace_id


@dataclass(frozen=True)
class IntelligenceGatewayRequest:
    workspace_id: str
    user_id: str
    messages: Tuple[ChatCompletionMessage, ...]
    privacy_scope: str = "PRIVATE"
    model: Optional[str] = None
    temperature: float = 0.2
    max_tokens: Optional[int] = None
    offline_mode: bool = False
    prefer_local: bool = True
    route_name: Optional[str] = None

    def __post_init__(self) -> None:
        msgs = tuple(self.messages) if self.messages else ()
        object.__setattr__(self, "messages", msgs)


@dataclass(frozen=True)
class IntelligenceGatewayResponse:
    request_id: str
    workspace_id: str
    user_id: str
    provider_used: str
    model: str
    content: str
    privacy_scope: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    latency_ms: float
    status_code: int
    routed_local: bool
    degraded_model: bool = False
    ttft_ms: float = 0.0
    tokens_per_s: float = 0.0
    availability_state: str = "PASS"
    route_name: Optional[str] = None


@dataclass(frozen=True)
class IntelligenceStreamEvent:
    """Evento SSE tipado e inmutable emitido por `IntelligenceGateway.stream_chat()`."""

    event: str
    data: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        if self.event not in ("meta", "delta", "error", "done"):
            raise ValueError(f"Tipo de evento SSE no soportado: {self.event!r}")
        frozen_data = MappingProxyType(dict(self.data)) if self.data else MappingProxyType({})
        object.__setattr__(self, "data", frozen_data)

    def to_sse(self) -> str:
        """Serializa el evento al formato estándar `text/event-stream`."""
        payload = json.dumps(dict(self.data), ensure_ascii=False)
        return f"event: {self.event}\ndata: {payload}\n\n"


@dataclass(frozen=True)
class GatewayHealthStatus:
    status: str
    local_provider_configured: bool
    local_provider_loopback_valid: bool
    remote_provider_configured: bool
    offline_mode: bool
    local_only_guard_active: bool
    checked_at: float


def sanitize_secrets(text: str, extra_secrets: Sequence[str] = ()) -> str:
    """Elimina tokens Bearer, claves API y secretos registrados en texto saliente o errores."""
    cleaned = text or ""
    for secret in extra_secrets:
        if secret and len(secret) >= 4:
            cleaned = cleaned.replace(secret, "[REDACTED_SECRET]")
    for pattern, repl in _SECRET_PATTERNS:
        cleaned = pattern.sub(repl, cleaned)
    return cleaned


def _validate_scope(workspace_id: str, user_id: str) -> Tuple[str, str]:
    if not isinstance(workspace_id, str) or not workspace_id.strip():
        raise GatewayRoutingViolationError(
            "workspace_id es obligatorio y no puede estar vacío.",
            reason="invalid_workspace_id",
        )
    if not isinstance(user_id, str) or not user_id.strip():
        raise GatewayRoutingViolationError(
            "user_id es obligatorio y no puede estar vacío.",
            reason="invalid_user_id",
            workspace_id=workspace_id.strip(),
        )
    ws = workspace_id.strip()
    uid = user_id.strip()
    if any(ch in ws for ch in ("\n", "\r", "\x00")) or any(ch in uid for ch in ("\n", "\r", "\x00")):
        raise GatewayRoutingViolationError(
            "workspace_id y user_id no pueden contener caracteres de control.",
            reason="control_chars_in_scope",
            workspace_id=ws,
        )
    return ws, uid


def _compute_tokens_per_s(tokens: int, elapsed_ms: float) -> float:
    if tokens <= 0 or elapsed_ms <= 0.0:
        return 0.0
    return round(tokens / (elapsed_ms / 1000.0), 4)


class IntelligenceGateway:
    """Frontera soberana local-first que aplica guardia LOCAL_ONLY, aislamiento de alcance, runtime local y SSE."""

    def __init__(
        self,
        *,
        local_adapter: Optional[OpenAICompatibleAdapter] = None,
        remote_adapter: Optional[OpenAICompatibleAdapter] = None,
        local_runtime_provider: Optional[LocalModelRuntimeProvider] = None,
        offline_mode: bool = False,
    ) -> None:
        self._local_adapter = local_adapter
        self._remote_adapter = remote_adapter
        self._local_runtime_provider = local_runtime_provider
        self._offline_mode = bool(offline_mode)

    def _known_secrets(self) -> Tuple[str, ...]:
        secrets: List[str] = []
        for adp in (self._local_adapter, self._remote_adapter):
            if adp is not None and adp.config.api_key:
                secrets.append(adp.config.api_key)
        if self._local_runtime_provider is not None and self._local_runtime_provider.api_key:
            secrets.append(self._local_runtime_provider.api_key)
        return tuple(secrets)

    def _local_is_valid_loopback(self) -> bool:
        adapter_ok = (
            self._local_adapter is not None
            and is_loopback_base_url(self._local_adapter.config.base_url)
        )
        runtime_ok = (
            self._local_runtime_provider is not None
            and is_loopback_base_url(self._local_runtime_provider.base_url)
        )
        return adapter_ok or runtime_ok

    def health(self) -> GatewayHealthStatus:
        """Retorna el estado de salud inmutable del IntelligenceGateway sin exponer credenciales."""
        local_configured = (self._local_adapter is not None) or (self._local_runtime_provider is not None)
        local_loopback = self._local_is_valid_loopback()
        remote_configured = self._remote_adapter is not None

        if local_loopback:
            status_label = "offline_ready" if self._offline_mode else "healthy"
        elif (not self._offline_mode) and remote_configured:
            status_label = "degraded"
        else:
            status_label = "unhealthy"

        return GatewayHealthStatus(
            status=status_label,
            local_provider_configured=local_configured,
            local_provider_loopback_valid=local_loopback,
            remote_provider_configured=remote_configured,
            offline_mode=self._offline_mode,
            local_only_guard_active=True,
            checked_at=time.time(),
        )

    def _validate_request(self, request: IntelligenceGatewayRequest) -> Tuple[str, str, str, bool]:
        ws, uid = _validate_scope(request.workspace_id, request.user_id)
        if not request.messages:
            raise ValueError("IntelligenceGatewayRequest requiere al menos un mensaje.")

        scope = (request.privacy_scope or "").strip().upper()
        if scope not in _VALID_PRIVACY_SCOPES:
            raise GatewayRoutingViolationError(
                f"privacy_scope inválido: {request.privacy_scope!r}.",
                reason="invalid_privacy_scope",
                privacy_scope=scope,
                workspace_id=ws,
            )

        must_stay_local = (scope == "LOCAL_ONLY") or self._offline_mode or bool(request.offline_mode)
        return ws, uid, scope, must_stay_local

    def _resolve_runtime_local_adapter(
        self,
        *,
        route_name: Optional[str],
        scope: str,
        must_stay_local: bool,
        known_secrets: Sequence[str],
    ) -> Tuple[OpenAICompatibleAdapter, str, bool, str]:
        """Resuelve modelo/adaptador vía `LocalModelRuntimeProvider` sin fallback externo silencioso."""
        assert self._local_runtime_provider is not None
        effective_route = (route_name or "FAST_DIRECT").strip().upper()
        outcome = self._local_runtime_provider.select_model_for_route(
            route_name=effective_route,
            privacy_scope=scope,
            offline_mode=must_stay_local,
        )
        if outcome.state == RuntimeAvailabilityState.BLOCKED:
            raise LocalModelUnavailableError(
                sanitize_secrets(outcome.detail, known_secrets),
                reason_code=outcome.reason_code,
                backend=outcome.backend,
            )
        if outcome.state == RuntimeAvailabilityState.FAIL or outcome.adapter is None or not outcome.selected_model:
            raise LocalRuntimeContractError(
                sanitize_secrets(outcome.detail or "Fallo de contrato en runtime local.", known_secrets),
                reason_code=outcome.reason_code,
                backend=outcome.backend,
            )
        return outcome.adapter, outcome.selected_model, outcome.degraded_model, effective_route

    def chat(self, request: IntelligenceGatewayRequest) -> IntelligenceGatewayResponse:
        """Ejecuta una solicitud de chat aplicando enrutamiento soberano local-first y sanitización."""
        ws, uid, scope, must_stay_local = self._validate_request(request)
        known_secrets = self._known_secrets()
        req_id = f"igw_{uuid.uuid4().hex[:12]}"

        # Ruta gestionada por LocalModelRuntimeProvider (ADR-024): sin fallback externo silencioso.
        if self._local_runtime_provider is not None and (must_stay_local or request.prefer_local):
            adapter, selected_model, degraded_model, effective_route = self._resolve_runtime_local_adapter(
                route_name=request.route_name,
                scope=scope,
                must_stay_local=must_stay_local,
                known_secrets=known_secrets,
            )
            adapter_req = OpenAICompatibleRequest(
                messages=request.messages,
                model=selected_model,
                temperature=request.temperature,
                max_tokens=request.max_tokens,
                privacy_scope=scope,
                workspace_id=ws,
                stream=False,
            )
            try:
                resp = adapter.chat_complete(adapter_req)
            except PrivacyEgressViolationError as exc:
                raise GatewayRoutingViolationError(
                    sanitize_secrets(str(exc), known_secrets),
                    reason="privacy_egress_violation",
                    privacy_scope=scope,
                    workspace_id=ws,
                ) from exc
            except Exception as exc:
                raise RuntimeError(
                    sanitize_secrets(
                        f"Fallo en proveedor local '{selected_model}' (sin fallback remoto silencioso): {exc}",
                        known_secrets,
                    )
                ) from exc

            return IntelligenceGatewayResponse(
                request_id=req_id,
                workspace_id=ws,
                user_id=uid,
                provider_used="local",
                model=resp.model,
                content=sanitize_secrets(resp.content, known_secrets),
                privacy_scope=scope,
                prompt_tokens=resp.prompt_tokens,
                completion_tokens=resp.completion_tokens,
                total_tokens=resp.total_tokens,
                latency_ms=resp.latency_ms,
                status_code=resp.status_code,
                routed_local=True,
                degraded_model=degraded_model,
                ttft_ms=resp.latency_ms,
                tokens_per_s=_compute_tokens_per_s(resp.completion_tokens, resp.latency_ms),
                availability_state=RuntimeAvailabilityState.PASS.value,
                route_name=effective_route,
            )

        adapter_req = OpenAICompatibleRequest(
            messages=request.messages,
            model=request.model,
            temperature=request.temperature,
            max_tokens=request.max_tokens,
            privacy_scope=scope,
            workspace_id=ws,
            stream=False,
        )

        # Ruta estrictamente local (LOCAL_ONLY u offline_mode): 0 llamadas a remote_adapter
        if must_stay_local:
            if not self._local_is_valid_loopback() or self._local_adapter is None:
                raise GatewayRoutingViolationError(
                    "Bloqueo fail-closed (ADR-022): no existe proveedor loopback local válido para LOCAL_ONLY/offline_mode.",
                    reason="no_local_provider_available",
                    privacy_scope=scope,
                    workspace_id=ws,
                )
            try:
                resp = self._local_adapter.chat_complete(adapter_req)
            except PrivacyEgressViolationError as exc:
                raise GatewayRoutingViolationError(
                    sanitize_secrets(str(exc), known_secrets),
                    reason="privacy_egress_violation",
                    privacy_scope=scope,
                    workspace_id=ws,
                ) from exc
            except Exception as exc:
                raise RuntimeError(
                    sanitize_secrets(
                        f"Fallo en proveedor local (sin fallback remoto por LOCAL_ONLY/offline): {exc}",
                        known_secrets,
                    )
                ) from exc

            return IntelligenceGatewayResponse(
                request_id=req_id,
                workspace_id=ws,
                user_id=uid,
                provider_used="local",
                model=resp.model,
                content=sanitize_secrets(resp.content, known_secrets),
                privacy_scope=scope,
                prompt_tokens=resp.prompt_tokens,
                completion_tokens=resp.completion_tokens,
                total_tokens=resp.total_tokens,
                latency_ms=resp.latency_ms,
                status_code=resp.status_code,
                routed_local=True,
                degraded_model=False,
                ttft_ms=resp.latency_ms,
                tokens_per_s=_compute_tokens_per_s(resp.completion_tokens, resp.latency_ms),
                availability_state=RuntimeAvailabilityState.PASS.value,
                route_name=request.route_name,
            )

        # Ruta online (PRIVATE / WORKSPACE): local-first con fallback controlado a remoto
        candidates: List[Tuple[str, OpenAICompatibleAdapter]] = []
        if request.prefer_local:
            if self._local_adapter is not None and is_loopback_base_url(self._local_adapter.config.base_url):
                candidates.append(("local", self._local_adapter))
            if self._remote_adapter is not None:
                candidates.append(("remote", self._remote_adapter))
        else:
            if self._remote_adapter is not None:
                candidates.append(("remote", self._remote_adapter))
            if self._local_adapter is not None and is_loopback_base_url(self._local_adapter.config.base_url):
                candidates.append(("local", self._local_adapter))

        if not candidates:
            raise GatewayRoutingViolationError(
                "No hay proveedores configurados en IntelligenceGateway.",
                reason="no_providers_configured",
                privacy_scope=scope,
                workspace_id=ws,
            )

        last_exc: Optional[Exception] = None
        for provider_label, adapter in candidates:
            try:
                resp = adapter.chat_complete(adapter_req)
                return IntelligenceGatewayResponse(
                    request_id=req_id,
                    workspace_id=ws,
                    user_id=uid,
                    provider_used=provider_label,
                    model=resp.model,
                    content=sanitize_secrets(resp.content, known_secrets),
                    privacy_scope=scope,
                    prompt_tokens=resp.prompt_tokens,
                    completion_tokens=resp.completion_tokens,
                    total_tokens=resp.total_tokens,
                    latency_ms=resp.latency_ms,
                    status_code=resp.status_code,
                    routed_local=(provider_label == "local"),
                    degraded_model=False,
                    ttft_ms=resp.latency_ms,
                    tokens_per_s=_compute_tokens_per_s(resp.completion_tokens, resp.latency_ms),
                    availability_state=RuntimeAvailabilityState.PASS.value,
                    route_name=request.route_name,
                )
            except PrivacyEgressViolationError as exc:
                raise GatewayRoutingViolationError(
                    sanitize_secrets(str(exc), known_secrets),
                    reason="privacy_egress_violation",
                    privacy_scope=scope,
                    workspace_id=ws,
                ) from exc
            except Exception as exc:
                last_exc = exc
                continue

        raise RuntimeError(
            sanitize_secrets(
                f"Todos los proveedores de IntelligenceGateway fallaron: {last_exc}",
                known_secrets,
            )
        ) from last_exc

    def stream_chat(
        self,
        request: IntelligenceGatewayRequest,
        *,
        cancel_event: Optional[threading.Event] = None,
        max_queue_size: int = 64,
        consumer_timeout_s: float = 5.0,
    ) -> Iterator[IntelligenceStreamEvent]:
        """
        Ejecuta streaming SSE extremo a extremo con validación fail-closed previa al stream,
        eventos tipados (`meta`, `delta`, `error`, `done`), sanitización por chunk,
        cancelación inmediata de transporte `httpx` y backpressure con cola acotada.
        """
        if int(max_queue_size) < 1:
            raise ValueError("max_queue_size debe ser >= 1.")
        if float(consumer_timeout_s) <= 0.0:
            raise ValueError("consumer_timeout_s debe ser > 0.")

        ws, uid, scope, must_stay_local = self._validate_request(request)
        known_secrets = self._known_secrets()
        req_id = f"igws_{uuid.uuid4().hex[:12]}"

        provider_label = "local"
        degraded_model = False
        effective_route = request.route_name
        selected_model = request.model
        adapter: Optional[OpenAICompatibleAdapter] = None

        if self._local_runtime_provider is not None and (must_stay_local or request.prefer_local):
            adapter, selected_model, degraded_model, effective_route = self._resolve_runtime_local_adapter(
                route_name=request.route_name,
                scope=scope,
                must_stay_local=must_stay_local,
                known_secrets=known_secrets,
            )
            provider_label = "local"
        elif must_stay_local:
            if not self._local_is_valid_loopback() or self._local_adapter is None:
                raise GatewayRoutingViolationError(
                    "Bloqueo fail-closed (ADR-022): no existe proveedor loopback local válido para LOCAL_ONLY/offline_mode.",
                    reason="no_local_provider_available",
                    privacy_scope=scope,
                    workspace_id=ws,
                )
            adapter = self._local_adapter
            selected_model = request.model or adapter.config.model
            provider_label = "local"
        else:
            if request.prefer_local and self._local_adapter is not None and is_loopback_base_url(self._local_adapter.config.base_url):
                adapter = self._local_adapter
                provider_label = "local"
            elif self._remote_adapter is not None:
                adapter = self._remote_adapter
                provider_label = "remote"
            elif self._local_adapter is not None and is_loopback_base_url(self._local_adapter.config.base_url):
                adapter = self._local_adapter
                provider_label = "local"
            else:
                raise GatewayRoutingViolationError(
                    "No hay proveedores configurados en IntelligenceGateway.",
                    reason="no_providers_configured",
                    privacy_scope=scope,
                    workspace_id=ws,
                )
            selected_model = request.model or adapter.config.model

        assert adapter is not None
        resolved_model = selected_model or adapter.config.model
        adapter_req = OpenAICompatibleRequest(
            messages=request.messages,
            model=resolved_model,
            temperature=request.temperature,
            max_tokens=request.max_tokens,
            privacy_scope=scope,
            workspace_id=ws,
            stream=True,
        )

        # Validación fail-closed previa a la apertura de cualquier conexión HTTP.
        try:
            raw_stream = adapter.stream_chat_complete(adapter_req)
        except PrivacyEgressViolationError as exc:
            raise GatewayRoutingViolationError(
                sanitize_secrets(str(exc), known_secrets),
                reason="privacy_egress_violation",
                privacy_scope=scope,
                workspace_id=ws,
            ) from exc

        return self._stream_event_generator(
            raw_stream=raw_stream,
            request_id=req_id,
            workspace_id=ws,
            user_id=uid,
            provider_label=provider_label,
            model=resolved_model,
            privacy_scope=scope,
            degraded_model=degraded_model,
            route_name=effective_route,
            known_secrets=known_secrets,
            cancel_event=cancel_event or threading.Event(),
            max_queue_size=int(max_queue_size),
            consumer_timeout_s=float(consumer_timeout_s),
        )

    def _stream_event_generator(
        self,
        *,
        raw_stream: Iterator[str],
        request_id: str,
        workspace_id: str,
        user_id: str,
        provider_label: str,
        model: str,
        privacy_scope: str,
        degraded_model: bool,
        route_name: Optional[str],
        known_secrets: Tuple[str, ...],
        cancel_event: threading.Event,
        max_queue_size: int,
        consumer_timeout_s: float,
    ) -> Iterator[IntelligenceStreamEvent]:
        chunk_queue: "queue.Queue[str]" = queue.Queue(maxsize=max_queue_size)
        backpressure_event = threading.Event()
        done_event = threading.Event()
        error_holder: List[Exception] = []
        t0 = time.perf_counter()

        def _producer() -> None:
            try:
                for chunk in raw_stream:
                    if cancel_event.is_set():
                        break
                    deadline = time.monotonic() + consumer_timeout_s
                    enqueued = False
                    while not cancel_event.is_set():
                        remaining = deadline - time.monotonic()
                        if remaining <= 0.0:
                            backpressure_event.set()
                            cancel_event.set()
                            break
                        try:
                            chunk_queue.put(chunk, timeout=min(0.02, remaining))
                            enqueued = True
                            break
                        except queue.Full:
                            continue
                    if not enqueued:
                        break
            except Exception as exc:  # noqa: BLE001
                if not cancel_event.is_set():
                    error_holder.append(exc)
            finally:
                close_fn = getattr(raw_stream, "close", None)
                if callable(close_fn):
                    try:
                        close_fn()
                    except Exception:  # noqa: BLE001
                        pass
                done_event.set()

        producer_thread = threading.Thread(
            target=_producer,
            name=f"jarvis-sse-{request_id}",
            daemon=True,
        )
        producer_thread.start()

        chunk_index = 0
        ttft_ms = 0.0
        first_token_at: Optional[float] = None
        last_token_at: Optional[float] = None

        try:
            yield IntelligenceStreamEvent(
                event="meta",
                data={
                    "request_id": request_id,
                    "workspace_id": workspace_id,
                    "user_id": user_id,
                    "provider_used": provider_label,
                    "model": model,
                    "privacy_scope": privacy_scope,
                    "routed_local": (provider_label == "local"),
                    "degraded_model": degraded_model,
                    "route_name": route_name,
                    "availability_state": RuntimeAvailabilityState.PASS.value,
                },
            )

            while True:
                if backpressure_event.is_set():
                    yield IntelligenceStreamEvent(
                        event="error",
                        data={
                            "request_id": request_id,
                            "reason_code": "SSE_BACKPRESSURE_TIMEOUT",
                            "detail": (
                                "Stream SSE abortado por backpressure: el consumidor no drenó "
                                f"la cola acotada (maxsize={max_queue_size}) dentro de {consumer_timeout_s}s."
                            ),
                            "chunks_emitted": chunk_index,
                        },
                    )
                    return

                if cancel_event.is_set():
                    return

                try:
                    raw_chunk = chunk_queue.get(timeout=0.02)
                except queue.Empty:
                    if backpressure_event.is_set():
                        yield IntelligenceStreamEvent(
                            event="error",
                            data={
                                "request_id": request_id,
                                "reason_code": "SSE_BACKPRESSURE_TIMEOUT",
                                "detail": (
                                    "Stream SSE abortado por backpressure: el consumidor no drenó "
                                    f"la cola acotada (maxsize={max_queue_size}) dentro de {consumer_timeout_s}s."
                                ),
                                "chunks_emitted": chunk_index,
                            },
                        )
                        return
                    if done_event.is_set() and chunk_queue.empty():
                        if error_holder:
                            yield IntelligenceStreamEvent(
                                event="error",
                                data={
                                    "request_id": request_id,
                                    "reason_code": "STREAM_PROVIDER_ERROR",
                                    "detail": sanitize_secrets(str(error_holder[0]), known_secrets),
                                    "chunks_emitted": chunk_index,
                                },
                            )
                            return
                        break
                    continue

                now_perf = time.perf_counter()
                if first_token_at is None:
                    first_token_at = now_perf
                    ttft_ms = round((first_token_at - t0) * 1000.0, 4)
                last_token_at = now_perf

                clean_chunk = sanitize_secrets(raw_chunk, known_secrets)
                yield IntelligenceStreamEvent(
                    event="delta",
                    data={
                        "request_id": request_id,
                        "index": chunk_index,
                        "text": clean_chunk,
                        "ttft_ms": ttft_ms,
                    },
                )
                chunk_index += 1

            total_latency_ms = round((time.perf_counter() - t0) * 1000.0, 4)
            gen_window_ms = (
                max((last_token_at - first_token_at) * 1000.0, 1.0)
                if (first_token_at is not None and last_token_at is not None and chunk_index > 1)
                else total_latency_ms
            )
            tokens_per_s = _compute_tokens_per_s(chunk_index, gen_window_ms)

            yield IntelligenceStreamEvent(
                event="done",
                data={
                    "request_id": request_id,
                    "model": model,
                    "provider_used": provider_label,
                    "routed_local": (provider_label == "local"),
                    "degraded_model": degraded_model,
                    "route_name": route_name,
                    "total_chunks": chunk_index,
                    "ttft_ms": ttft_ms,
                    "total_latency_ms": total_latency_ms,
                    "tokens_per_s": tokens_per_s,
                    "availability_state": RuntimeAvailabilityState.PASS.value,
                },
            )
        finally:
            cancel_event.set()
            while True:
                try:
                    chunk_queue.get_nowait()
                except queue.Empty:
                    break
            producer_thread.join(timeout=2.0)
            # Defensa en profundidad: si el hilo productor sigue cerrando, asegura cierre del stream.
            if not done_event.is_set():
                close_fn = getattr(raw_stream, "close", None)
                if callable(close_fn):
                    try:
                        close_fn()
                    except Exception:  # noqa: BLE001
                        pass
