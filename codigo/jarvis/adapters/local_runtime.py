"""
Runtime Local-First con Modelos Reales para Ollama y llama.cpp (ADR-024 / Micro-paso 13.1-A).

Garantías:
- Cero SDKs propietarios (`openai`, `anthropic`, `ollama`, `llama-cpp-python`): usa exclusivamente
  `httpx` y `OpenAICompatibleAdapter`.
- Verificación estricta de loopback (`127.0.0.1`, `localhost`, `::1`) vía `is_loopback_base_url`.
- Descubrimiento local acotado por timeout con caché TTL configurable (`/api/tags` + `/api/ps`
  en Ollama; `/health` + `/v1/models` en `llama.cpp`).
- Enrutamiento cognitivo por perfil (`FAST_DIRECT` vs `DELIBERATIVE_7_PHASE`) con diferenciación
  explícita `PASS`, `FAIL` y `BLOCKED` y prohibición absoluta de fallback externo silencioso.
"""

from dataclasses import dataclass, field
from enum import Enum
import json
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx

from jarvis.adapters.openai_compatible import (
    OpenAICompatibleAdapter,
    OpenAICompatibleConfig,
    PrivacyEgressViolationError,
    is_trusted_local_base_url,
)

_ROUTE_FAST_DIRECT = "FAST_DIRECT"
_ROUTE_DELIBERATIVE = "DELIBERATIVE_7_PHASE"
_VALID_ROUTES = frozenset({_ROUTE_FAST_DIRECT, _ROUTE_DELIBERATIVE})


class LocalRuntimeBackend(str, Enum):
    """Backends de inferencia local-first soportados en Fase 13 (ADR-024)."""

    OLLAMA = "ollama"
    LLAMA_CPP = "llama_cpp"


class RuntimeAvailabilityState(str, Enum):
    """Semántica formal de disponibilidad local (ADR-024 §7)."""

    PASS = "PASS"
    FAIL = "FAIL"
    BLOCKED = "BLOCKED"


class LocalModelUnavailableError(RuntimeError):
    """Error fail-closed cuando el daemon local está caído o el modelo requerido no está disponible (BLOCKED)."""

    def __init__(
        self,
        message: str,
        *,
        reason_code: str = "LOCAL_MODEL_UNAVAILABLE",
        backend: Optional[LocalRuntimeBackend] = None,
        requested_model: Optional[str] = None,
    ) -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.backend = backend
        self.requested_model = requested_model


class LocalRuntimeContractError(RuntimeError):
    """Error de invariante/contrato cuando el servidor local responde con esquema inválido o fallo interno (FAIL)."""

    def __init__(
        self,
        message: str,
        *,
        reason_code: str = "LOCAL_RUNTIME_CONTRACT_FAILURE",
        backend: Optional[LocalRuntimeBackend] = None,
    ) -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.backend = backend


@dataclass(frozen=True)
class LocalModelDescriptor:
    """Metadatos inmutables de un modelo descubierto en Ollama o llama.cpp."""

    model_id: str
    backend: LocalRuntimeBackend
    parameter_size: str = ""
    quantization: str = ""
    context_window: int = 0
    supports_streaming: bool = True
    loaded_in_memory: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.model_id, str) or not self.model_id.strip():
            raise ValueError("model_id no puede estar vacío.")
        if not isinstance(self.backend, LocalRuntimeBackend):
            raise TypeError("backend debe ser una instancia de LocalRuntimeBackend.")
        if int(self.context_window) < 0:
            raise ValueError("context_window debe ser >= 0.")


@dataclass(frozen=True)
class LocalRoutingProfile:
    """Perfil inmutable de modelos locales por ruta cognitiva (calibrado para 16 GB RAM / 2 GB UMA)."""

    fast_model: str = "gemma3:4b-it-qat"
    deliberative_model: str = "qwen3:8b"
    allow_intra_local_fallback: bool = False
    keep_alive: str = "30s"

    def __post_init__(self) -> None:
        if not isinstance(self.fast_model, str) or not self.fast_model.strip():
            raise ValueError("fast_model no puede estar vacío.")
        if not isinstance(self.deliberative_model, str) or not self.deliberative_model.strip():
            raise ValueError("deliberative_model no puede estar vacío.")
        if not isinstance(self.keep_alive, str) or not self.keep_alive.strip():
            raise ValueError("keep_alive no puede estar vacío.")


@dataclass(frozen=True)
class LocalSelectionOutcome:
    """Resultado auditable e inmutable de selección de modelo local por ruta cognitiva."""

    state: RuntimeAvailabilityState
    selected_model: Optional[str]
    backend: LocalRuntimeBackend
    degraded_model: bool = False
    reason_code: str = "OK"
    detail: str = ""
    discovery_latency_ms: float = 0.0
    adapter: Optional[OpenAICompatibleAdapter] = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not isinstance(self.state, RuntimeAvailabilityState):
            raise TypeError("state debe ser una instancia de RuntimeAvailabilityState.")
        if not isinstance(self.backend, LocalRuntimeBackend):
            raise TypeError("backend debe ser una instancia de LocalRuntimeBackend.")
        if float(self.discovery_latency_ms) < 0.0:
            raise ValueError("discovery_latency_ms debe ser >= 0.")
        if self.state == RuntimeAvailabilityState.PASS and not self.selected_model:
            raise ValueError("LocalSelectionOutcome con state=PASS requiere selected_model no vacío.")


def _default_base_url_for_backend(backend: LocalRuntimeBackend) -> str:
    if backend == LocalRuntimeBackend.OLLAMA:
        return "http://127.0.0.1:11434"
    return "http://127.0.0.1:8080"


def _normalize_route_name(route_name: Any) -> str:
    raw = route_name.value if isinstance(route_name, Enum) else str(route_name or "")
    return raw.strip().upper()


def _match_model_descriptor(
    requested_model: str,
    descriptors: Tuple[LocalModelDescriptor, ...],
) -> Optional[LocalModelDescriptor]:
    target = requested_model.strip()
    if not target:
        return None
    for desc in descriptors:
        if desc.model_id == target:
            return desc
    # Coincidencia auxiliar estándar de Ollama cuando se omite ":latest".
    if ":" not in target:
        latest_target = f"{target}:latest"
        for desc in descriptors:
            if desc.model_id == latest_target:
                return desc
    return None


class LocalModelRuntimeProvider:
    """Proveedor local-first para descubrimiento y selección de modelos sobre Ollama y llama.cpp."""

    def __init__(
        self,
        *,
        backend: LocalRuntimeBackend = LocalRuntimeBackend.OLLAMA,
        base_url: Optional[str] = None,
        profile: Optional[LocalRoutingProfile] = None,
        discovery_timeout_s: float = 2.5,
        inference_timeout_s: float = 60.0,
        max_retries: int = 1,
        cache_ttl_s: float = 15.0,
        api_key: str = "",
        transport: Optional[httpx.BaseTransport] = None,
        clock_fn: Optional[Callable[[], float]] = None,
        sleep_fn: Optional[Callable[[float], None]] = None,
    ) -> None:
        if not isinstance(backend, LocalRuntimeBackend):
            raise TypeError("backend debe ser una instancia de LocalRuntimeBackend.")

        resolved_url = (base_url or _default_base_url_for_backend(backend)).strip().rstrip("/")
        if not is_trusted_local_base_url(resolved_url):
            raise PrivacyEgressViolationError(
                f"Bloqueo fail-closed (ADR-024/ADR-022): LocalModelRuntimeProvider exige endpoint loopback "
                f"o host interno confiable (JARVIS_TRUSTED_LOCAL_LLM_HOSTS), se recibió '{resolved_url}'.",
                base_url=resolved_url,
                privacy_scope="LOCAL_ONLY",
                offline_mode=True,
            )

        if float(discovery_timeout_s) <= 0.0:
            raise ValueError("discovery_timeout_s debe ser > 0.")
        if float(inference_timeout_s) <= 0.0:
            raise ValueError("inference_timeout_s debe ser > 0.")
        if int(max_retries) < 0:
            raise ValueError("max_retries debe ser >= 0.")
        if float(cache_ttl_s) < 0.0:
            raise ValueError("cache_ttl_s debe ser >= 0.")

        self.backend = backend
        self.base_url = resolved_url
        self.profile = profile or LocalRoutingProfile()
        self.discovery_timeout_s = float(discovery_timeout_s)
        self.inference_timeout_s = float(inference_timeout_s)
        self.max_retries = int(max_retries)
        self.cache_ttl_s = float(cache_ttl_s)
        self.api_key = api_key
        self._transport = transport
        self._clock_fn: Callable[[], float] = clock_fn or time.monotonic
        self._sleep_fn = sleep_fn

        self._lock = threading.RLock()
        self._cached_models: Optional[Tuple[LocalModelDescriptor, ...]] = None
        self._cache_expires_at: float = 0.0

    def _make_discovery_client(self) -> httpx.Client:
        kwargs: Dict[str, Any] = {"timeout": self.discovery_timeout_s}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.Client(**kwargs)

    def invalidate_cache(self) -> None:
        """Limpia la caché TTL de modelos descubiertos."""
        with self._lock:
            self._cached_models = None
            self._cache_expires_at = 0.0

    def _parse_json_response(self, response: httpx.Response, endpoint: str) -> Dict[str, Any]:
        try:
            payload = response.json()
        except (ValueError, json.JSONDecodeError) as exc:
            raise LocalRuntimeContractError(
                f"Respuesta JSON inválida en {self.backend.value} {endpoint}: {exc}",
                backend=self.backend,
            ) from exc
        if not isinstance(payload, dict):
            raise LocalRuntimeContractError(
                f"Se esperaba objeto JSON en {self.backend.value} {endpoint}, se obtuvo {type(payload).__name__}.",
                backend=self.backend,
            )
        return payload

    def _discover_ollama(self, client: httpx.Client) -> Tuple[LocalModelDescriptor, ...]:
        tags_url = f"{self.base_url}/api/tags"
        ps_url = f"{self.base_url}/api/ps"

        try:
            tags_resp = client.get(tags_url)
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise LocalModelUnavailableError(
                f"Ollama no responde en {self.base_url}: {exc}",
                backend=self.backend,
            ) from exc

        if tags_resp.status_code == 503:
            raise LocalModelUnavailableError(
                f"Ollama temporalmente no disponible (HTTP 503) en {tags_url}.",
                backend=self.backend,
            )
        if tags_resp.status_code != 200:
            raise LocalRuntimeContractError(
                f"Error de contrato HTTP {tags_resp.status_code} en {tags_url}.",
                backend=self.backend,
            )

        tags_payload = self._parse_json_response(tags_resp, "/api/tags")
        raw_models = tags_payload.get("models")
        if not isinstance(raw_models, list):
            raise LocalRuntimeContractError(
                "Esquema inválido en Ollama /api/tags: se requiere la lista 'models'.",
                backend=self.backend,
            )

        loaded_ids: set[str] = set()
        loaded_ctx: Dict[str, int] = {}
        try:
            ps_resp = client.get(ps_url)
            if ps_resp.status_code == 200:
                ps_payload = self._parse_json_response(ps_resp, "/api/ps")
                ps_models = ps_payload.get("models")
                if isinstance(ps_models, list):
                    for item in ps_models:
                        if not isinstance(item, dict):
                            continue
                        mid = str(item.get("name") or item.get("model") or "").strip()
                        if mid:
                            loaded_ids.add(mid)
                            ctx = item.get("context_length")
                            if isinstance(ctx, int) and ctx > 0:
                                loaded_ctx[mid] = ctx
            elif ps_resp.status_code >= 500 and ps_resp.status_code != 503:
                raise LocalRuntimeContractError(
                    f"Error de contrato HTTP {ps_resp.status_code} en {ps_url}.",
                    backend=self.backend,
                )
        except (httpx.TimeoutException, httpx.TransportError):
            # /api/ps es best-effort si /api/tags ya respondió correctamente.
            pass

        descriptors: List[LocalModelDescriptor] = []
        for entry in raw_models:
            if not isinstance(entry, dict):
                raise LocalRuntimeContractError(
                    "Entrada inválida en Ollama /api/tags: cada elemento de 'models' debe ser un objeto.",
                    backend=self.backend,
                )
            model_id = str(entry.get("name") or entry.get("model") or "").strip()
            if not model_id:
                continue
            details = entry.get("details") if isinstance(entry.get("details"), dict) else {}
            param_size = str(details.get("parameter_size") or "")
            quant = str(details.get("quantization_level") or "")
            ctx_raw = entry.get("context_length") or details.get("context_length") or loaded_ctx.get(model_id, 0)
            ctx_window = int(ctx_raw) if isinstance(ctx_raw, int) and ctx_raw >= 0 else 0
            descriptors.append(
                LocalModelDescriptor(
                    model_id=model_id,
                    backend=LocalRuntimeBackend.OLLAMA,
                    parameter_size=param_size,
                    quantization=quant,
                    context_window=ctx_window,
                    supports_streaming=True,
                    loaded_in_memory=(model_id in loaded_ids),
                )
            )
        return tuple(descriptors)

    def _discover_llama_cpp(self, client: httpx.Client) -> Tuple[LocalModelDescriptor, ...]:
        health_url = f"{self.base_url}/health"
        models_url = f"{self.base_url}/v1/models"

        try:
            health_resp = client.get(health_url)
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise LocalModelUnavailableError(
                f"llama.cpp server no responde en {self.base_url}: {exc}",
                backend=self.backend,
            ) from exc

        if health_resp.status_code == 503:
            raise LocalModelUnavailableError(
                f"llama.cpp server cargando modelo o no disponible (HTTP 503) en {health_url}.",
                backend=self.backend,
            )
        if health_resp.status_code != 200:
            raise LocalRuntimeContractError(
                f"Error de contrato HTTP {health_resp.status_code} en {health_url}.",
                backend=self.backend,
            )

        health_payload = self._parse_json_response(health_resp, "/health")
        health_status = str(health_payload.get("status") or "ok").strip().lower()
        if health_status in ("loading", "loading model", "starting", "unavailable"):
            raise LocalModelUnavailableError(
                f"llama.cpp server aún no listo (status='{health_status}').",
                backend=self.backend,
            )
        if health_status not in ("ok", "healthy", "ready"):
            raise LocalRuntimeContractError(
                f"Estado inesperado en llama.cpp /health: '{health_status}'.",
                backend=self.backend,
            )

        try:
            models_resp = client.get(models_url)
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise LocalModelUnavailableError(
                f"llama.cpp /v1/models inaccesible en {self.base_url}: {exc}",
                backend=self.backend,
            ) from exc

        if models_resp.status_code == 503:
            raise LocalModelUnavailableError(
                f"llama.cpp /v1/models no disponible (HTTP 503) en {models_url}.",
                backend=self.backend,
            )
        if models_resp.status_code != 200:
            raise LocalRuntimeContractError(
                f"Error de contrato HTTP {models_resp.status_code} en {models_url}.",
                backend=self.backend,
            )

        models_payload = self._parse_json_response(models_resp, "/v1/models")
        raw_models = models_payload.get("data")
        if raw_models is None and isinstance(models_payload.get("models"), list):
            raw_models = models_payload["models"]
        if not isinstance(raw_models, list):
            raise LocalRuntimeContractError(
                "Esquema inválido en llama.cpp /v1/models: se requiere la lista 'data'.",
                backend=self.backend,
            )

        descriptors: List[LocalModelDescriptor] = []
        for entry in raw_models:
            if not isinstance(entry, dict):
                raise LocalRuntimeContractError(
                    "Entrada inválida en llama.cpp /v1/models: cada elemento debe ser un objeto.",
                    backend=self.backend,
                )
            model_id = str(entry.get("id") or entry.get("name") or "").strip()
            if not model_id:
                continue
            meta = entry.get("meta") if isinstance(entry.get("meta"), dict) else {}
            param_size = str(entry.get("parameter_size") or meta.get("parameter_size") or "")
            quant = str(entry.get("quantization") or meta.get("quantization") or "")
            ctx_raw = (
                entry.get("context_window")
                or entry.get("n_ctx")
                or meta.get("n_ctx_train")
                or meta.get("context_window")
                or 0
            )
            ctx_window = int(ctx_raw) if isinstance(ctx_raw, int) and ctx_raw >= 0 else 0
            descriptors.append(
                LocalModelDescriptor(
                    model_id=model_id,
                    backend=LocalRuntimeBackend.LLAMA_CPP,
                    parameter_size=param_size,
                    quantization=quant,
                    context_window=ctx_window,
                    supports_streaming=True,
                    loaded_in_memory=True,
                )
            )
        return tuple(descriptors)

    def discover_models(self, *, force_refresh: bool = False) -> Tuple[LocalModelDescriptor, ...]:
        """Descubre modelos locales disponibles en el daemon con caché TTL acotada."""
        now = self._clock_fn()
        with self._lock:
            if (
                not force_refresh
                and self._cached_models is not None
                and self.cache_ttl_s > 0.0
                and now < self._cache_expires_at
            ):
                return self._cached_models

        with self._make_discovery_client() as client:
            if self.backend == LocalRuntimeBackend.OLLAMA:
                discovered = self._discover_ollama(client)
            else:
                discovered = self._discover_llama_cpp(client)

        with self._lock:
            self._cached_models = discovered
            self._cache_expires_at = self._clock_fn() + self.cache_ttl_s
        return discovered

    def _build_adapter(self, model_id: str, *, offline_mode: bool) -> OpenAICompatibleAdapter:
        config = OpenAICompatibleConfig(
            base_url=self.base_url,
            api_key=self.api_key,
            model=model_id,
            timeout_s=self.inference_timeout_s,
            max_retries=self.max_retries,
            offline_mode=offline_mode,
        )
        return OpenAICompatibleAdapter(
            config=config,
            transport=self._transport,
            sleep_fn=self._sleep_fn,
        )

    def _select_intra_local_fallback(
        self,
        route_norm: str,
        descriptors: Tuple[LocalModelDescriptor, ...],
    ) -> Optional[LocalModelDescriptor]:
        if not descriptors:
            return None
        preferred_alt = (
            self.profile.fast_model
            if route_norm == _ROUTE_DELIBERATIVE
            else self.profile.deliberative_model
        )
        alt_match = _match_model_descriptor(preferred_alt, descriptors)
        if alt_match is not None:
            return alt_match
        # Preferir un modelo ya cargado en memoria para evitar swap/VRAM thrashing.
        for desc in descriptors:
            if desc.loaded_in_memory:
                return desc
        return descriptors[0]

    def select_model_for_route(
        self,
        route_name: Any,
        privacy_scope: str = "LOCAL_ONLY",
        offline_mode: bool = False,
        *,
        external_fallback_url: Optional[str] = None,
        force_refresh: bool = False,
    ) -> LocalSelectionOutcome:
        """
        Resuelve el modelo local para `FAST_DIRECT` o `DELIBERATIVE_7_PHASE` según ADR-024.

        - Devuelve `BLOCKED` si el daemon local está caído o falta el modelo requerido (nunca `PASS`
          ni fallback externo silencioso).
        - Devuelve `FAIL` si hay violación de ruta/contrato del servidor local.
        - Lanza `PrivacyEgressViolationError` si se intenta configurar un fallback externo bajo
          `LOCAL_ONLY` o `offline_mode=True`.
        - Si `state == PASS`, adjunta en `outcome.adapter` el `OpenAICompatibleAdapter` configurado.
        """
        scope_norm = (privacy_scope or "LOCAL_ONLY").strip().upper()
        effective_offline = bool(offline_mode or scope_norm == "LOCAL_ONLY")

        if external_fallback_url is not None and not is_trusted_local_base_url(external_fallback_url):
            if effective_offline:
                raise PrivacyEgressViolationError(
                    f"Bloqueo fail-closed (ADR-024/ADR-022): prohibido fallback externo "
                    f"('{external_fallback_url}') bajo privacy_scope='{scope_norm}' / offline_mode={offline_mode}.",
                    base_url=external_fallback_url,
                    privacy_scope=scope_norm,
                    offline_mode=effective_offline,
                )
            return LocalSelectionOutcome(
                state=RuntimeAvailabilityState.FAIL,
                selected_model=None,
                backend=self.backend,
                degraded_model=False,
                reason_code="SILENT_EXTERNAL_FALLBACK_FORBIDDEN",
                detail=(
                    f"LocalModelRuntimeProvider prohíbe fallback externo silencioso hacia '{external_fallback_url}'."
                ),
                discovery_latency_ms=0.0,
                adapter=None,
            )

        route_norm = _normalize_route_name(route_name)
        if route_norm not in _VALID_ROUTES:
            return LocalSelectionOutcome(
                state=RuntimeAvailabilityState.FAIL,
                selected_model=None,
                backend=self.backend,
                degraded_model=False,
                reason_code="INVALID_COGNITIVE_ROUTE",
                detail=f"Ruta cognitiva no soportada: {route_name!r}. Se esperaba FAST_DIRECT o DELIBERATIVE_7_PHASE.",
                discovery_latency_ms=0.0,
                adapter=None,
            )

        requested_model = (
            self.profile.fast_model
            if route_norm == _ROUTE_FAST_DIRECT
            else self.profile.deliberative_model
        )

        t0 = time.perf_counter()
        try:
            discovered = self.discover_models(force_refresh=force_refresh)
        except LocalModelUnavailableError as exc:
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 4)
            return LocalSelectionOutcome(
                state=RuntimeAvailabilityState.BLOCKED,
                selected_model=None,
                backend=self.backend,
                degraded_model=False,
                reason_code=exc.reason_code,
                detail=str(exc),
                discovery_latency_ms=elapsed_ms,
                adapter=None,
            )
        except LocalRuntimeContractError as exc:
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 4)
            return LocalSelectionOutcome(
                state=RuntimeAvailabilityState.FAIL,
                selected_model=None,
                backend=self.backend,
                degraded_model=False,
                reason_code=exc.reason_code,
                detail=str(exc),
                discovery_latency_ms=elapsed_ms,
                adapter=None,
            )
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 4)

        exact = _match_model_descriptor(requested_model, discovered)
        if exact is not None:
            adapter = self._build_adapter(exact.model_id, offline_mode=effective_offline)
            return LocalSelectionOutcome(
                state=RuntimeAvailabilityState.PASS,
                selected_model=exact.model_id,
                backend=self.backend,
                degraded_model=False,
                reason_code="OK",
                detail=(
                    f"Modelo local '{exact.model_id}' seleccionado para {route_norm} "
                    f"(backend={self.backend.value}, keep_alive={self.profile.keep_alive})."
                ),
                discovery_latency_ms=elapsed_ms,
                adapter=adapter,
            )

        if self.profile.allow_intra_local_fallback:
            fallback_desc = self._select_intra_local_fallback(route_norm, discovered)
            if fallback_desc is not None:
                adapter = self._build_adapter(fallback_desc.model_id, offline_mode=effective_offline)
                return LocalSelectionOutcome(
                    state=RuntimeAvailabilityState.PASS,
                    selected_model=fallback_desc.model_id,
                    backend=self.backend,
                    degraded_model=True,
                    reason_code="INTRA_LOCAL_FALLBACK",
                    detail=(
                        f"Modelo primario '{requested_model}' ausente para {route_norm}; "
                        f"degradación intra-local explícita a '{fallback_desc.model_id}' "
                        f"(degraded_model=True, keep_alive={self.profile.keep_alive})."
                    ),
                    discovery_latency_ms=elapsed_ms,
                    adapter=adapter,
                )

        available_ids = ", ".join(d.model_id for d in discovered) if discovered else "ninguno"
        return LocalSelectionOutcome(
            state=RuntimeAvailabilityState.BLOCKED,
            selected_model=None,
            backend=self.backend,
            degraded_model=False,
            reason_code="LOCAL_MODEL_UNAVAILABLE",
            detail=(
                f"Modelo local '{requested_model}' no disponible para {route_norm} "
                f"en {self.backend.value} ({self.base_url}). Disponibles: [{available_ids}]."
            ),
            discovery_latency_ms=elapsed_ms,
            adapter=None,
        )

    def require_adapter_for_route(
        self,
        route_name: Any,
        privacy_scope: str = "LOCAL_ONLY",
        offline_mode: bool = False,
        *,
        external_fallback_url: Optional[str] = None,
        force_refresh: bool = False,
    ) -> Tuple[LocalSelectionOutcome, OpenAICompatibleAdapter]:
        """Retorna `(outcome, adapter)` o lanza fail-closed `LocalModelUnavailableError` / `LocalRuntimeContractError`."""
        outcome = self.select_model_for_route(
            route_name=route_name,
            privacy_scope=privacy_scope,
            offline_mode=offline_mode,
            external_fallback_url=external_fallback_url,
            force_refresh=force_refresh,
        )
        if outcome.state == RuntimeAvailabilityState.BLOCKED:
            raise LocalModelUnavailableError(
                outcome.detail,
                reason_code=outcome.reason_code,
                backend=outcome.backend,
            )
        if outcome.state == RuntimeAvailabilityState.FAIL or outcome.adapter is None:
            raise LocalRuntimeContractError(
                outcome.detail or "Fallo de contrato al construir OpenAICompatibleAdapter local.",
                reason_code=outcome.reason_code,
                backend=outcome.backend,
            )
        return outcome, outcome.adapter


__all__ = [
    "LocalModelDescriptor",
    "LocalModelRuntimeProvider",
    "LocalModelUnavailableError",
    "LocalRoutingProfile",
    "LocalRuntimeBackend",
    "LocalRuntimeContractError",
    "LocalSelectionOutcome",
    "RuntimeAvailabilityState",
]
