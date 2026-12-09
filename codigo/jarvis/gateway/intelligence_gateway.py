"""
Intelligence Gateway Soberano Local-First con Guardia LOCAL_ONLY (ADR-022 / G08).

Garantías:
- Enrutamiento local-first: si `privacy_scope == "LOCAL_ONLY"` o `offline_mode=True`,
  enruta exclusivamente a un proveedor loopback (`127.0.0.1` / `localhost` / `::1`) y
  bloquea fail-closed si no existe nodo local disponible o si falla (0 llamadas a externos).
- Validación fail-closed de `(workspace_id, user_id)` para impedir fugas cruzadas.
- Sanitización automática de secretos (`api_key`, `Bearer ...`, claves `sk-`/`AIza`/`AQ.`)
  en todas las respuestas y excepciones.
"""

from dataclasses import dataclass
import re
import time
from typing import Optional, Sequence, Tuple
import uuid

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


class IntelligenceGateway:
    """Frontera soberana local-first que aplica guardia LOCAL_ONLY, aislamiento de alcance y sanitización."""

    def __init__(
        self,
        *,
        local_adapter: Optional[OpenAICompatibleAdapter] = None,
        remote_adapter: Optional[OpenAICompatibleAdapter] = None,
        offline_mode: bool = False,
    ) -> None:
        self._local_adapter = local_adapter
        self._remote_adapter = remote_adapter
        self._offline_mode = bool(offline_mode)

    def _known_secrets(self) -> Tuple[str, ...]:
        secrets = []
        for adp in (self._local_adapter, self._remote_adapter):
            if adp is not None and adp.config.api_key:
                secrets.append(adp.config.api_key)
        return tuple(secrets)

    def _local_is_valid_loopback(self) -> bool:
        return (
            self._local_adapter is not None
            and is_loopback_base_url(self._local_adapter.config.base_url)
        )

    def health(self) -> GatewayHealthStatus:
        """Retorna el estado de salud inmutable del IntelligenceGateway sin exponer credenciales."""
        local_configured = self._local_adapter is not None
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

    def chat(self, request: IntelligenceGatewayRequest) -> IntelligenceGatewayResponse:
        """Ejecuta una solicitud de chat aplicando enrutamiento soberano local-first y sanitización."""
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
        known_secrets = self._known_secrets()
        req_id = f"igw_{uuid.uuid4().hex[:12]}"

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
            if not self._local_is_valid_loopback():
                raise GatewayRoutingViolationError(
                    "Bloqueo fail-closed (ADR-022): no existe proveedor loopback local válido para LOCAL_ONLY/offline_mode.",
                    reason="no_local_provider_available",
                    privacy_scope=scope,
                    workspace_id=ws,
                )
            assert self._local_adapter is not None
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
            )

        # Ruta online (PRIVATE / WORKSPACE): local-first con fallback controlado a remoto
        candidates = []
        if request.prefer_local:
            if self._local_is_valid_loopback():
                candidates.append(("local", self._local_adapter))
            if self._remote_adapter is not None:
                candidates.append(("remote", self._remote_adapter))
        else:
            if self._remote_adapter is not None:
                candidates.append(("remote", self._remote_adapter))
            if self._local_is_valid_loopback():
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
            assert adapter is not None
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
