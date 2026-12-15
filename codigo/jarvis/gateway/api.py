import asyncio
from collections import OrderedDict
from collections.abc import Mapping
from contextlib import asynccontextmanager
import contextvars
import hashlib
import hmac
import html
import json
import logging
import os
import secrets
import sqlite3
import threading
import time
from typing import Any, Callable, Optional, Protocol, Set, Tuple
import uuid
import anyio
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, PlainTextResponse, StreamingResponse
import httpx
from pydantic import BaseModel, Field, field_validator
from starlette import status

from jarvis.adapters.local_runtime import (
    LocalModelRuntimeProvider,
    LocalModelUnavailableError,
    LocalRoutingProfile,
    LocalRuntimeBackend,
    LocalRuntimeContractError,
)
from jarvis.adapters.openai_compatible import (
    ChatCompletionMessage,
    OpenAICompatibleAdapter,
    OpenAICompatibleConfig,
    is_trusted_local_base_url,
)
from jarvis.agents.contracts import AgentTaskRequest, ExecutionContext
from jarvis.gateway.cockpit_service import (
    ApprovalConflictError,
    ApprovalNotFoundError,
    CockpitSecurityError,
    CockpitTelemetryService,
)
from jarvis.gateway.intelligence_gateway import (
    GatewayRoutingViolationError,
    IntelligenceGateway,
    IntelligenceGatewayRequest,
)
from jarvis.core.confirmation_store import RESERVED_CONFIRMATION_KEYS
from jarvis.core.exceptions import CoreException
from jarvis.core.lifecycle import CoreState
from jarvis.events.contracts import SystemEvent
from jarvis.events.exceptions import (
    EventBusBackpressureException,
    SecurityPolicyException,
    WorkspaceAccessDeniedException,
)
from jarvis.events.subscribers import EventSubscriber, SubscriberPool
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.memory.contracts import EvaluationVerdict, MemoryQuery, MemoryType, PrivacyClassification
from jarvis.memory.device_keys import DeviceKeySecurityError
from jarvis.memory.embedding import GeminiEmbeddingProvider, OllamaEmbeddingProvider
from jarvis.memory.encrypted_sync import SyncSecurityError
from jarvis.memory.sync_network import (
    SyncChannelKind,
    SyncNodeEndpoint,
    deserialize_crl,
    deserialize_envelope,
    serialize_crl,
    serialize_enrollment_token,
    serialize_envelope,
    serialize_wrapped_epoch_key,
)
from jarvis.rag import (
    DocumentFormat,
    LocalRAGStore,
    RAGScopeViolationError,
    UnextractableDocumentError,
)
from jarvis.resilience.rate_limiter import RateLimiter, RateLimiterExceededException
from jarvis.security.contracts import UserIdentity
from jarvis.security.signature import EventSigner
from jarvis.voice import (
    LocalVoicePipeline,
    PCMFrame,
    PiperTTSProvider,
    VoicePrivacyViolationError,
    VoiceUnavailableError,
    WhisperCppSTTProvider,
)

_logger = logging.getLogger(__name__)
_RESERVED_WORKSPACES = frozenset({"system", "system_security"})
_FORBIDDEN_CLIENT_METADATA_KEYS = RESERVED_CONFIRMATION_KEYS | frozenset(
    {"target", "tool_params", "start_step", "is_recovery"}
)
_SESSION_COOKIE_NAME = "jarvis_session"
_CSRF_COOKIE_NAME = "jarvis_csrf"
_CSRF_HEADER_NAME = "x-csrf-token"
_WS_TICKET_TTL_SECONDS = 30.0
_MAX_SESSION_AUX_ENTRIES = 10000

_current_http_request: contextvars.ContextVar[Optional[Request]] = contextvars.ContextVar(
    "jarvis_current_http_request",
    default=None,
)
_session_aux_lock = threading.RLock()
_csrf_tokens: "OrderedDict[str, str]" = OrderedDict()
_ws_tickets: "OrderedDict[str, Tuple[str, str, Optional[str], float, UserIdentity]]" = OrderedDict()


def _hash_aux_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _issue_csrf_token_for_session(session_token: str) -> str:
    tok_hash = _hash_aux_token(session_token)
    csrf_tok = secrets.token_urlsafe(32)
    with _session_aux_lock:
        _csrf_tokens[tok_hash] = csrf_tok
        _csrf_tokens.move_to_end(tok_hash)
        while len(_csrf_tokens) > _MAX_SESSION_AUX_ENTRIES:
            _csrf_tokens.popitem(last=False)
    return csrf_tok


def _get_csrf_token_for_session(session_token: str) -> Optional[str]:
    tok_hash = _hash_aux_token(session_token)
    with _session_aux_lock:
        return _csrf_tokens.get(tok_hash)


def _revoke_csrf_token_for_session(session_token: str) -> None:
    tok_hash = _hash_aux_token(session_token)
    with _session_aux_lock:
        _csrf_tokens.pop(tok_hash, None)


def _issue_ws_ticket(
    identity: UserIdentity,
    workspace_id: str,
    mission_id: Optional[str] = None,
    ttl_seconds: float = _WS_TICKET_TTL_SECONDS,
) -> str:
    ticket = f"wst_{secrets.token_urlsafe(32)}"
    t_hash = _hash_aux_token(ticket)
    now = time.time()
    expires_at = now + max(1.0, float(ttl_seconds))
    with _session_aux_lock:
        expired = [k for k, v in _ws_tickets.items() if now > v[3]]
        for k in expired:
            _ws_tickets.pop(k, None)
        _ws_tickets[t_hash] = (identity.user_id, workspace_id, mission_id, expires_at, identity)
        _ws_tickets.move_to_end(t_hash)
        while len(_ws_tickets) > _MAX_SESSION_AUX_ENTRIES:
            _ws_tickets.popitem(last=False)
    return ticket


def _consume_ws_ticket(
    ticket: str,
    workspace_id: str,
    mission_id: str,
) -> Optional[UserIdentity]:
    if not ticket or not ticket.strip():
        return None
    t_hash = _hash_aux_token(ticket.strip())
    now = time.time()
    with _session_aux_lock:
        entry = _ws_tickets.pop(t_hash, None)
    if entry is None:
        return None
    _, bound_ws, bound_mission, expires_at, identity = entry
    if now > expires_at:
        return None
    if bound_ws != workspace_id:
        return None
    if bound_mission and bound_mission != mission_id:
        return None
    return identity


def _get_cors_origins() -> list[str]:
    raw = os.environ.get(
        "JARVIS_CORS_ORIGINS",
        "http://localhost:3000,http://127.0.0.1:3000",
    )
    origins = [o.strip() for o in raw.split(",") if o.strip() and o.strip() != "*"]
    return origins or ["http://localhost:3000", "http://127.0.0.1:3000"]


def _is_cookie_secure(request: Optional[Request]) -> bool:
    if os.environ.get("JARVIS_COOKIE_SECURE", "").strip().lower() in ("1", "true", "yes"):
        return True
    if request is not None and request.url.scheme == "https":
        return True
    return False


class _DynamicCORSMiddleware:
    """CORS diferido que lee JARVIS_CORS_ORIGINS tras cargar .env (sin wildcard '*')."""

    def __init__(self, app_asgi: Any) -> None:
        self._app = app_asgi
        self._lock = threading.Lock()
        self._cached_raw: Optional[str] = None
        self._cached_middleware: Optional[CORSMiddleware] = None

    def _resolve_middleware(self) -> CORSMiddleware:
        raw = os.environ.get(
            "JARVIS_CORS_ORIGINS",
            "http://localhost:3000,http://127.0.0.1:3000",
        )
        with self._lock:
            if self._cached_middleware is None or self._cached_raw != raw:
                self._cached_raw = raw
                self._cached_middleware = CORSMiddleware(
                    app=self._app,
                    allow_origins=_get_cors_origins(),
                    allow_credentials=True,
                    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
                    allow_headers=[
                        "Authorization",
                        "Content-Type",
                        "X-Workspace-ID",
                        "X-User-ID",
                        "X-Idempotency-Key",
                        "X-CSRF-Token",
                    ],
                )
            return self._cached_middleware

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        middleware = self._resolve_middleware()
        await middleware(scope, receive, send)


class ContainerResolver(Protocol):
    """Contrato estructural de contenedor IoC (rompe ciclo gateway <-> bootstrap)."""

    def resolve(self, token: str) -> Any: ...


_container_factory: Optional[Callable[[], Any]] = None
_runtime_factory: Optional[Callable[[Any], Any]] = None
_intelligence_gateway_override: Optional[IntelligenceGateway] = None
_cockpit_service_override: Optional[CockpitTelemetryService] = None
_default_cockpit_service = CockpitTelemetryService()
_rag_store_override: Optional[LocalRAGStore] = None
_default_rag_store: Optional[LocalRAGStore] = None
_voice_pipeline_override: Optional[LocalVoicePipeline] = None
_rag_delete_lock = threading.RLock()
_RAG_DELETE_IDEMPOTENCY_MAX = 2048
_rag_delete_idempotency: "OrderedDict[tuple[str, str, str], tuple[str, dict[str, Any]]]" = OrderedDict()
_sync_endpoints_registry: dict[str, SyncNodeEndpoint] = {}


def register_voice_pipeline(pipeline: Optional[LocalVoicePipeline]) -> None:
    """Registra (o limpia con None) una instancia explícita de `LocalVoicePipeline`."""
    global _voice_pipeline_override
    _voice_pipeline_override = pipeline


def _resolve_from_active_container(token: str) -> Any:
    """Resuelve un singleton ya registrado en el DependencyContainer activo sin romper overrides de test."""
    try:
        c = get_container()
    except Exception:  # noqa: BLE001
        return None
    try:
        return c.resolve(token)
    except Exception:  # noqa: BLE001
        return None


def get_voice_pipeline() -> LocalVoicePipeline:
    """Retorna el `LocalVoicePipeline` activo (override explícito -> DI singleton -> fallback real)."""
    if _voice_pipeline_override is not None:
        return _voice_pipeline_override
    from_di = _resolve_from_active_container("LocalVoicePipeline")
    if isinstance(from_di, LocalVoicePipeline):
        return from_di
    return LocalVoicePipeline(
        stt_provider=WhisperCppSTTProvider(),
        tts_provider=PiperTTSProvider(),
    )


def register_rag_store(store: Optional[LocalRAGStore]) -> None:
    """Registra (o limpia con None) una instancia explícita de `LocalRAGStore`."""
    global _rag_store_override
    _rag_store_override = store
    with _rag_delete_lock:
        _rag_delete_idempotency.clear()


def _resolve_ollama_base_url() -> str:
    return (
        os.environ.get("OLLAMA_BASE_URL")
        or os.environ.get("OLLAMA_HOST")
        or os.environ.get("JARVIS_OLLAMA_HOST")
        or "http://127.0.0.1:11434"
    ).strip()


def get_rag_store() -> LocalRAGStore:
    """Retorna el `LocalRAGStore` activo para endpoints documentales ADR-029."""
    global _default_rag_store
    if _rag_store_override is not None:
        return _rag_store_override
    if _intelligence_gateway_override is not None and _intelligence_gateway_override.rag_store is not None:
        return _intelligence_gateway_override.rag_store
    from_di = _resolve_from_active_container("LocalRAGStore")
    if isinstance(from_di, LocalRAGStore):
        return from_di
    if _default_rag_store is None:
        db_path = os.environ.get("JARVIS_RAG_DB_PATH", os.path.join("data", "rag_local.db")).strip()
        infra_mode = os.environ.get("JARVIS_INFRA_MODE", "").strip().lower()
        if infra_mode == "real":
            emb_pref = os.environ.get("JARVIS_EMBEDDING_PROVIDER", "").strip().lower()
            if emb_pref in ("deterministic", "mock"):
                raise RuntimeError(
                    "DeterministicEmbeddingProvider prohibido en JARVIS_INFRA_MODE=real; "
                    "configure 'ollama' o 'gemini'."
                )
            gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
            if emb_pref == "gemini" and gemini_key:
                embedder: Any = GeminiEmbeddingProvider(api_key=gemini_key)
            else:
                embedder = OllamaEmbeddingProvider(host_url=_resolve_ollama_base_url())
            _default_rag_store = LocalRAGStore(db_path, embedding_provider=embedder)
        else:
            _default_rag_store = LocalRAGStore(db_path)
    return _default_rag_store


def register_cockpit_service(service: Optional[CockpitTelemetryService]) -> None:
    """Registra (o limpia con None) una instancia explícita de `CockpitTelemetryService`."""
    global _cockpit_service_override
    _cockpit_service_override = service


def get_cockpit_service() -> CockpitTelemetryService:
    """Retorna el `CockpitTelemetryService` activo para endpoints del Cockpit."""
    if _cockpit_service_override is not None:
        return _cockpit_service_override
    from_di = _resolve_from_active_container("CockpitTelemetryService")
    if isinstance(from_di, CockpitTelemetryService):
        return from_di
    return _default_cockpit_service


def register_sync_endpoint(workspace_id: str, endpoint: Optional[SyncNodeEndpoint]) -> None:
    """Registra (o limpia con None) un `SyncNodeEndpoint` E2EE para un workspace."""
    ws = workspace_id.strip()
    if endpoint is None:
        _sync_endpoints_registry.pop(ws, None)
    else:
        _sync_endpoints_registry[ws] = endpoint


def get_sync_endpoint(workspace_id: str) -> SyncNodeEndpoint:
    """Obtiene el `SyncNodeEndpoint` registrado para el workspace (override o DI) o rechaza con 503."""
    ws = workspace_id.strip()
    ep = _sync_endpoints_registry.get(ws)
    if ep is None:
        from_di = _resolve_from_active_container("SyncNodeEndpoint")
        if isinstance(from_di, SyncNodeEndpoint) and from_di.workspace_id == ws:
            ep = from_di
    if ep is None:
        raise HTTPException(
            status_code=503,
            detail=f"E2EE Sync endpoint not configured for workspace '{workspace_id}'",
        )
    return ep


def register_intelligence_gateway(gateway: Optional[IntelligenceGateway]) -> None:
    """Registra (o limpia con None) una instancia explícita de IntelligenceGateway para FastAPI."""
    global _intelligence_gateway_override
    _intelligence_gateway_override = gateway


def get_intelligence_gateway() -> IntelligenceGateway:
    """Obtiene el IntelligenceGateway activo (override explícito -> singleton DI -> fallback local-first)."""
    if _intelligence_gateway_override is not None:
        return _intelligence_gateway_override
    from_di = _resolve_from_active_container("IntelligenceGateway")
    if isinstance(from_di, IntelligenceGateway):
        return from_di

    offline_raw = os.environ.get("JARVIS_OFFLINE_MODE", "false").strip().lower()
    offline_mode = offline_raw in ("true", "1", "yes", "on")
    local_url = _resolve_ollama_base_url()
    local_model = (
        os.environ.get("JARVIS_OLLAMA_MODEL")
        or os.environ.get("OLLAMA_MODEL")
        or "llama3"
    ).strip() or "llama3"
    trusted_local = is_trusted_local_base_url(local_url)
    local_adapter = (
        OpenAICompatibleAdapter(
            OpenAICompatibleConfig(
                base_url=local_url,
                model=local_model,
                offline_mode=offline_mode,
            )
        )
        if trusted_local
        else None
    )
    local_runtime_provider = None
    if trusted_local:
        fast_model = (os.environ.get("JARVIS_LOCAL_FAST_MODEL") or local_model).strip() or local_model
        delib_model = (os.environ.get("JARVIS_LOCAL_DELIBERATIVE_MODEL") or local_model).strip() or local_model
        local_runtime_provider = LocalModelRuntimeProvider(
            backend=LocalRuntimeBackend.OLLAMA,
            base_url=local_url,
            profile=LocalRoutingProfile(
                fast_model=fast_model,
                deliberative_model=delib_model,
            ),
        )
    return IntelligenceGateway(
        local_adapter=local_adapter,
        remote_adapter=None,
        local_runtime_provider=local_runtime_provider,
        rag_store=get_rag_store(),
        offline_mode=offline_mode,
    )


def register_container_factory(factory: Callable[[], Any]) -> None:
    """Registra la fábrica de contenedores IoC desde la raíz de composición (bootstrap)."""
    global _container_factory
    _container_factory = factory


def register_runtime_factory(factory: Callable[[Any], Any]) -> None:
    """Registra la fábrica de RuntimeEngine desde la capa runtime (sin acoplamiento inverso)."""
    global _runtime_factory
    _runtime_factory = factory


def _is_auth_enabled() -> bool:
    """Evalúa dinámicamente si la autenticación HTTP/WS está habilitada (fail-closed por defecto)."""
    raw = os.environ.get("JARVIS_AUTH_ENABLED", "true").strip().lower()
    return raw not in ("false", "0", "no", "off")


def _extract_bearer_token(auth_header: Optional[str]) -> Optional[str]:
    if not auth_header or not isinstance(auth_header, str):
        return None
    scheme, sep, token = auth_header.strip().partition(" ")
    if not sep or scheme.lower() != "bearer":
        return None
    cleaned = token.strip()
    return cleaned or None


def _resolve_request_auth_token(authorization: Optional[str]) -> Tuple[Optional[str], bool]:
    """Resuelve token desde Bearer header o cookie HttpOnly `jarvis_session` con verificación CSRF en mutaciones."""
    bearer = _extract_bearer_token(authorization)
    if bearer:
        return bearer, False

    req = _current_http_request.get()
    if req is None:
        return None, False

    cookie_token = (req.cookies.get(_SESSION_COOKIE_NAME) or "").strip()
    if not cookie_token:
        return None, False

    if req.method.upper() in ("POST", "PUT", "PATCH", "DELETE"):
        expected_csrf = _get_csrf_token_for_session(cookie_token)
        provided_csrf = (req.headers.get(_CSRF_HEADER_NAME) or "").strip()
        if not expected_csrf or not provided_csrf or not hmac.compare_digest(expected_csrf, provided_csrf):
            raise HTTPException(status_code=403, detail="CSRF token missing or invalid")

    return cookie_token, True


def _authenticate_http_request(
    authorization: Optional[str],
    workspace_id: str,
    required_permission: str,
    container: ContainerResolver,
) -> Optional[UserIdentity]:
    ws_id = workspace_id.strip()
    if not ws_id:
        raise HTTPException(status_code=400, detail="X-Workspace-ID header is required")

    if ws_id in _RESERVED_WORKSPACES:
        raise HTTPException(status_code=403, detail="Access denied: reserved workspace")

    if not _is_auth_enabled():
        return None

    token, _ = _resolve_request_auth_token(authorization)
    if not token:
        raise HTTPException(
            status_code=401,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        session_mgr = container.resolve("SessionManager")
        rbac = container.resolve("RBACManager")
    except Exception as exc:  # noqa: BLE001
        _logger.error("Security subsystems unavailable in container: %s", exc)
        raise HTTPException(status_code=503, detail="Security service unavailable")

    identity = session_mgr.validate_session(token)
    if identity is None:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not rbac.has_permission(identity, required_permission):
        raise HTTPException(status_code=403, detail="Insufficient permissions")

    if not rbac.can_access_workspace(identity, ws_id, external_api=True):
        raise HTTPException(status_code=403, detail="Access denied for workspace")

    return identity


@asynccontextmanager
async def lifespan(fastapi_app: FastAPI):
    c = get_container()
    bus = c.resolve("SystemEventBus")
    core = c.resolve("CoreEngine")

    runtime = None
    started_bus = False
    started_core = False

    if _runtime_factory is not None and core.state in (CoreState.UNINITIALIZED, CoreState.SHUTDOWN):
        runtime = _runtime_factory(c)
        runtime.bootstrap_and_start()
        fastapi_app.state.runtime = runtime
    else:
        if not bus.is_running:
            bus.start()
            started_bus = True

        if core.state in (CoreState.UNINITIALIZED, CoreState.SHUTDOWN):
            core.start()
            started_core = True

    try:
        yield
    finally:
        if runtime is not None:
            try:
                runtime.shutdown()
            finally:
                if hasattr(fastapi_app.state, "runtime"):
                    delattr(fastapi_app.state, "runtime")
        else:
            if started_core and core.state != CoreState.SHUTDOWN:
                core.shutdown()
            if started_bus and bus.is_running:
                bus.stop()


app = FastAPI(title="JARVIS API Gateway", version="1.0.0", lifespan=lifespan)

# CORS diferido y restrictivo por defecto (lee JARVIS_CORS_ORIGINS tras cargar .env; nunca wildcard '*')
app.add_middleware(_DynamicCORSMiddleware)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    ctx_token = _current_http_request.set(request)
    try:
        response = await call_next(request)
    finally:
        _current_http_request.reset(ctx_token)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    if "Content-Security-Policy" not in response.headers:
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'self'"
        )
    if request.url.scheme == "https" or os.environ.get("JARVIS_ENV", "").strip().lower() == "production":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


def get_container():
    # Respetar dependency_overrides de FastAPI para que el middleware y los tests
    # usen el mismo contenedor que los route handlers.
    override = app.dependency_overrides.get(get_container)
    if override is not None:
        return override()
    if not hasattr(app.state, "container"):
        if _container_factory is None:
            raise RuntimeError(
                "No container factory registered for JARVIS API Gateway. "
                "Import jarvis.bootstrap or construct via jarvis.bootstrap.create_api_app()."
            )
        app.state.container = _container_factory()
    return app.state.container


def create_gateway_app(container_factory: Optional[Callable[[], Any]] = None) -> FastAPI:
    """Configura la fábrica de contenedores y devuelve la instancia FastAPI del Gateway."""
    if container_factory is not None:
        register_container_factory(container_factory)
        if hasattr(app.state, "container"):
            delattr(app.state, "container")
    return app


def get_rate_limiter() -> RateLimiter:
    if not hasattr(app.state, "rate_limiter"):
        app.state.rate_limiter = RateLimiter(max_calls_per_window=10, window_seconds=1.0)
    return app.state.rate_limiter


class MissionPayload(BaseModel):
    intent: str = Field(..., min_length=1, max_length=10000)
    metadata: Optional[dict] = None

    @field_validator("intent")
    @classmethod
    def intent_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("intent must not be empty or whitespace")
        return value


class MissionConfirmationPayload(BaseModel):
    approved: bool
    reason: Optional[str] = Field(default=None, max_length=1000)


class WsTicketPayload(BaseModel):
    workspace_id: Optional[str] = Field(default=None, max_length=128)
    mission_id: Optional[str] = Field(default=None, max_length=128)


class LoginPayload(BaseModel):
    username: str = Field(..., min_length=1, max_length=128)
    password: str = Field(..., min_length=1, max_length=256)


class WorkspaceCreatePayload(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=128)

    @field_validator("workspace_id")
    @classmethod
    def workspace_must_not_be_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("workspace_id must not be empty or whitespace")
        return cleaned


class WhatsAppPolicyPayload(BaseModel):
    owner_phone: Optional[str] = Field(default=None, max_length=32)
    whitelist_phones: Optional[list[str]] = None
    copilot_default: Optional[bool] = None
    knowledge_workspace_id: Optional[str] = Field(default=None, max_length=128)


class WhatsAppPendingDecisionPayload(BaseModel):
    approved: bool
    reason: Optional[str] = Field(default="", max_length=1000)
    auto_send: bool = True


class OmnichannelCheckPayload(BaseModel):
    drive_folder_id: Optional[str] = Field(default=None, max_length=256)
    gmail_query: str = Field(default="is:unread", max_length=512)
    notify_owner: bool = True
    max_emails: int = Field(default=10, ge=1, le=50)


class MemoryCreatePayload(BaseModel):
    content: str = Field(..., min_length=1, max_length=8000)
    memory_type: str = Field(default="SEMANTIC", max_length=64)
    tags: Optional[list[str]] = None
    metadata: Optional[dict] = None

    @field_validator("content")
    @classmethod
    def content_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("content must not be empty or whitespace")
        return value


class GoogleOAuthConfigPayload(BaseModel):
    client_id: str = Field(..., min_length=1, max_length=512)
    client_secret: str = Field(..., min_length=1, max_length=512)

    @field_validator("client_id", "client_secret")
    @classmethod
    def credential_must_not_be_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("client_id and client_secret must not be blank")
        return cleaned


class WebSocketMissionSubscriber(EventSubscriber):
    """Suscriptor FAST que filtra eventos por workspace y mission_id (ARB-13 Fase D)."""

    def __init__(self, mission_id: str, workspace_id: str, queue: asyncio.Queue, loop: asyncio.AbstractEventLoop):
        self.mission_id = mission_id
        self.workspace_id = workspace_id
        self.queue = queue
        self.loop = loop

    @property
    def pool_type(self) -> SubscriberPool:
        return SubscriberPool.FAST

    def handle_event(self, event: SystemEvent) -> None:
        if event.workspace_id == self.workspace_id:
            payload = event.payload or {}
            if event.correlation_id == self.mission_id or payload.get("mission_id") == self.mission_id:
                try:
                    self.loop.call_soon_threadsafe(self.queue.put_nowait, event)
                except asyncio.QueueFull:
                    pass
                except Exception as _exc:  # noqa: BLE001
                    _logger.debug("WebSocket queue push error for mission %s: %s", self.mission_id, _exc)


def _to_json_safe(value: Any) -> Any:
    """Convierte recursivamente MappingProxyType/Mapping/tuplas a estructuras serializables en JSON."""
    if isinstance(value, Mapping):
        return {str(k): _to_json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_to_json_safe(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def serialize_event(event: SystemEvent) -> dict:
    """Serialización determinista de eventos para clientes WebSocket."""
    return {
        "event_id": event.event_id,
        "event_type": event.event_type,
        "correlation_id": event.correlation_id,
        "causation_id": event.causation_id,
        "aggregate_id": event.aggregate_id,
        "aggregate_type": event.aggregate_type,
        "workspace_id": event.workspace_id,
        "timestamp": event.timestamp,
        "payload": _to_json_safe(event.payload) if event.payload else {},
        "version": event.version,
    }


@app.post("/api/v1/missions", status_code=202)
def create_mission(
    payload: MissionPayload,
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    x_idempotency_key: Optional[str] = Header(None, alias="X-Idempotency-Key"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    ws_id = x_workspace_id.strip()
    identity = _authenticate_http_request(authorization, ws_id, "execute", container)

    # Validar registro del workspace ANTES de rate_limiter para prevenir OOM por fuzzing de headers
    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    # ADR-002 P0: bloquear claves reservadas de control/confirmación/target en MissionPayload.metadata
    clean_metadata: dict[str, Any] = {}
    if payload.metadata is not None:
        forbidden_found = [
            str(k)
            for k in payload.metadata.keys()
            if str(k).strip().lower() in _FORBIDDEN_CLIENT_METADATA_KEYS
        ]
        if forbidden_found:
            raise HTTPException(
                status_code=400,
                detail=f"Reserved metadata key(s) forbidden: {', '.join(sorted(forbidden_found))}",
            )
        clean_metadata = dict(payload.metadata)

    # RateLimiter Fail-Closed por workspace (ARB-13 Fase E)
    rate_limiter = get_rate_limiter()
    key = f"gateway:workspace:{ws_id}"
    try:
        rate_limiter.acquire(key)
    except Exception as e:
        if isinstance(e, RateLimiterExceededException) or type(e).__name__ == "RateLimiterExceededException":
            raise HTTPException(status_code=429, detail=f"Rate limit exceeded for workspace '{ws_id}'")
        raise e

    idem_key = x_idempotency_key.strip() if isinstance(x_idempotency_key, str) and x_idempotency_key.strip() else None
    correlation_id = idem_key if idem_key else f"MISSION_{uuid.uuid4().hex}"
    if idem_key:
        try:
            ev_store = container.resolve("EventStore")
            if ev_store.check_correlation_exists(correlation_id) and not ev_store.get_events_by_correlation(correlation_id, ws_id):
                raise HTTPException(
                    status_code=409,
                    detail="X-Idempotency-Key conflict: correlation_id already used in another workspace",
                )
        except HTTPException:
            raise
        except Exception as _exc:  # noqa: BLE001
            _logger.debug("EventStore cross-workspace idempotency check skipped: %s", _exc)

        try:
            conf_store = container.resolve("PendingConfirmationStore")
            if hasattr(conf_store, "has_plan_in_other_workspace") and conf_store.has_plan_in_other_workspace(correlation_id, ws_id):
                raise HTTPException(
                    status_code=409,
                    detail="X-Idempotency-Key conflict: correlation_id already used in another workspace",
                )
        except HTTPException:
            raise
        except Exception as _exc:  # noqa: BLE001
            _logger.debug("PendingConfirmationStore cross-workspace idempotency check skipped: %s", _exc)

    evt_metadata = {"source": "api"}
    if identity is not None:
        evt_metadata["user_id"] = identity.user_id

    bus = container.resolve("SystemEventBus")
    evt = SystemEvent(
        event_id=f"evt_{uuid.uuid4().hex}",
        timestamp=time.time(),
        correlation_id=correlation_id,
        causation_id=correlation_id,
        aggregate_id="gateway",
        aggregate_type="GatewayAPI",
        event_type="MissionReceived",
        payload={"intent": payload.intent, "metadata": clean_metadata},
        metadata=evt_metadata,
        workspace_id=ws_id,
    )

    try:
        bus.publish(evt)
    except EventBusBackpressureException as bp_exc:
        _logger.warning("EventBus backpressure in workspace '%s': %s", ws_id, bp_exc)
        raise HTTPException(
            status_code=503,
            detail="Event queue overloaded; please retry shortly",
            headers={"Retry-After": "2"},
        )
    except (WorkspaceAccessDeniedException, SecurityPolicyException) as exc:
        _logger.warning("Mission rejected by security/governance policy in workspace '%s': %s", ws_id, exc)
        raise HTTPException(status_code=403, detail="Operation denied by security policy")
    except Exception:  # noqa: BLE001
        _logger.exception("Unhandled error publishing mission in workspace '%s'", ws_id)
        raise HTTPException(status_code=500, detail="Internal server error")

    return {"status": "ACCEPTED", "correlation_id": correlation_id}


@app.get("/api/v1/missions/{mission_id}")
def get_mission_status(
    mission_id: str,
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    ws_id = x_workspace_id.strip()
    _authenticate_http_request(authorization, ws_id, "read", container)

    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    store = container.resolve("EventStore")

    workspace_events = store.get_events_by_correlation(mission_id, ws_id)
    if not workspace_events:
        if store.check_correlation_exists(mission_id):
            raise HTTPException(status_code=403, detail="Access denied")
        raise HTTPException(status_code=404, detail="Mission not found")
    event_types = [e.event_type for e in workspace_events]

    terminal_status = None
    for evt_type in reversed(event_types):
        if evt_type == "MissionCompleted":
            terminal_status = "COMPLETED"
            break
        if evt_type == "MissionFailed":
            terminal_status = "FAILED"
            break
        if evt_type == "MissionRejected":
            terminal_status = "REJECTED"
            break
        if evt_type == "ConfirmationRequested":
            terminal_status = "AWAITING_CONFIRMATION"
            break
        if evt_type in ("ConfirmationApproved", "MissionAccepted"):
            terminal_status = "IN_PROGRESS"
            break

    return {"status": terminal_status or "PENDING", "mission_id": mission_id}


@app.post("/api/v1/missions/{mission_id}/confirm")
def confirm_mission(
    mission_id: str,
    payload: MissionConfirmationPayload,
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    ws_id = x_workspace_id.strip()
    identity = _authenticate_http_request(authorization, ws_id, "approve", container)

    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    store = container.resolve("EventStore")
    workspace_events = store.get_events_by_correlation(mission_id, ws_id)
    if not workspace_events:
        if store.check_correlation_exists(mission_id):
            raise HTTPException(status_code=403, detail="Access denied")
        raise HTTPException(status_code=404, detail="Mission not found")

    core = container.resolve("CoreEngine")
    user_id = identity.user_id if identity is not None else "api_user"
    try:
        resp = core.confirm_mission(
            mission_id=mission_id,
            workspace_id=ws_id,
            approved=payload.approved,
            reason=payload.reason,
            user_id=user_id,
        )
    except WorkspaceAccessDeniedException:
        raise HTTPException(status_code=403, detail="Access denied")
    except CoreException as exc:
        if exc.code == "MISSION_NOT_FOUND":
            raise HTTPException(status_code=404, detail="Mission not found")
        if exc.code == "MISSION_ALREADY_TERMINATED":
            raise HTTPException(status_code=409, detail=exc.message)
        if exc.code == "CONFIRMATION_INTEGRITY_ERROR":
            raise HTTPException(status_code=403, detail=exc.message)
        if exc.code == "CORE_NOT_READY":
            raise HTTPException(status_code=503, detail=exc.message)
        raise HTTPException(status_code=400, detail=exc.message)
    except (RuntimeError, sqlite3.Error) as exc:
        _logger.error("Controlled error confirming mission '%s' in workspace '%s': %s", mission_id, ws_id, exc)
        raise HTTPException(status_code=503, detail="Mission confirmation runtime unavailable") from exc

    status_label = "COMPLETED"
    if not payload.approved or (resp.error and resp.error.code == "MISSION_REJECTED"):
        status_label = "REJECTED"
    elif resp.status.name == "ERROR":
        status_label = "FAILED"
    elif resp.status.name == "REQUIRES_USER_CONFIRMATION":
        status_label = "AWAITING_CONFIRMATION"

    return {
        "status": status_label,
        "mission_id": mission_id,
        "execution_id": resp.execution_id,
        "text_output": resp.text_output,
    }


@app.websocket("/api/v1/ws/missions/{mission_id}")
async def websocket_mission_stream(
    websocket: WebSocket,
    mission_id: str,
):
    """
    Endpoint WebSocket para streaming reactivo de misiones (ARB-13 Fase D + Auth/RBAC Fase B).
    Valida autenticación Bearer/token, RBAC multi-tenant, workspace autorizado y carreras replay/vivo.
    """
    # 0. Validación anti-CSWSH de cabecera Origin cuando está presente (navegadores)
    ws_origin = (websocket.headers.get("origin") or "").strip()
    if ws_origin and ws_origin not in _get_cors_origins():
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Origin not allowed")
        return

    # Prohibir explícitamente ?token= en query string (fuga en logs/proxies); usar /api/v1/auth/ws-ticket
    if "token" in websocket.query_params:
        await websocket.close(
            code=status.WS_1008_POLICY_VIOLATION,
            reason="Query parameter 'token' is forbidden; use /api/v1/auth/ws-ticket",
        )
        return

    # 1. Validación de contexto de workspace: header o query param
    raw_ws = websocket.headers.get("x-workspace-id") or websocket.query_params.get("workspace_id")
    if not raw_ws or not raw_ws.strip():
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="X-Workspace-ID header is required")
        return

    workspace_id = raw_ws.strip()
    if workspace_id in _RESERVED_WORKSPACES:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Access denied: reserved workspace")
        return

    container = get_container()

    if _is_auth_enabled():
        ws_ticket = (websocket.query_params.get("ticket") or "").strip()
        identity: Optional[UserIdentity] = None
        if ws_ticket:
            identity = _consume_ws_ticket(ws_ticket, workspace_id=workspace_id, mission_id=mission_id)
            if identity is None:
                await websocket.close(
                    code=status.WS_1008_POLICY_VIOLATION,
                    reason="Invalid, expired, or already used WebSocket ticket",
                )
                return
        else:
            raw_auth = websocket.headers.get("authorization")
            token = _extract_bearer_token(raw_auth) or (websocket.cookies.get(_SESSION_COOKIE_NAME) or "").strip()
            if not token:
                await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Authentication required")
                return
            try:
                session_mgr = container.resolve("SessionManager")
            except Exception:  # noqa: BLE001
                await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Authentication unavailable")
                return

            identity = session_mgr.validate_session(token)
            if identity is None:
                await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Invalid or expired token")
                return

        try:
            rbac = container.resolve("RBACManager")
        except Exception:  # noqa: BLE001
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Authentication unavailable")
            return

        if not rbac.has_permission(identity, "read") or not rbac.can_access_workspace(identity, workspace_id, external_api=True):
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Access denied")
            return

    if not WorkspaceRegistry.is_authorized(workspace_id):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Workspace not authorized")
        return

    store = container.resolve("EventStore")
    bus = container.resolve("SystemEventBus")

    # 2. Aislamiento multi-tenant: si la misión existe en otro workspace, rechazar con 1008
    workspace_events = await anyio.to_thread.run_sync(store.get_events_by_correlation, mission_id, workspace_id)
    if not workspace_events and await anyio.to_thread.run_sync(store.check_correlation_exists, mission_id):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Access denied: workspace mismatch")
        return

    await websocket.accept()

    loop = asyncio.get_running_loop()
    event_queue: asyncio.Queue = asyncio.Queue(maxsize=100)
    subscriber = WebSocketMissionSubscriber(mission_id=mission_id, workspace_id=workspace_id, queue=event_queue, loop=loop)
    seen_event_ids: Set[str] = set()

    # 3. Suscripción viva al bus primero para no perder eventos concurrentes
    bus.subscribe("*", subscriber)

    try:
        # 4. Replay inicial desde EventStore de eventos históricos para esta misión
        historical_events = await anyio.to_thread.run_sync(store.get_events_by_correlation, mission_id, workspace_id)

        terminal_reached = False
        for h_evt in historical_events:
            seen_event_ids.add(h_evt.event_id)
            await websocket.send_json(serialize_event(h_evt))
            if h_evt.event_type in ("MissionCompleted", "MissionFailed", "MissionRejected"):
                terminal_reached = True
                break

        if terminal_reached:
            await websocket.close()
            return

        # 5. Streaming continuo de eventos en vivo
        while True:
            try:
                evt = await asyncio.wait_for(event_queue.get(), timeout=30.0)
            except asyncio.TimeoutError:
                continue

            if evt.event_id in seen_event_ids:
                continue

            seen_event_ids.add(evt.event_id)
            await websocket.send_json(serialize_event(evt))

            if evt.event_type in ("MissionCompleted", "MissionFailed", "MissionRejected"):
                await websocket.close()
                break

    except WebSocketDisconnect:
        pass
    except Exception as _exc:  # noqa: BLE001
        _logger.warning("WebSocket stream error for mission %s: %s", mission_id, _exc)
        try:
            await websocket.close(code=status.WS_1011_INTERNAL_ERROR)
        except Exception as _exc:  # noqa: BLE001
            _logger.debug("Suppressed non-fatal exception: %s", _exc)
    finally:
        # 6. Desuscripción limpia garantizada en todo camino de terminación
        bus.unsubscribe("*", subscriber)


def _derive_mission_status(event_types: list) -> str:
    for evt_type in reversed(event_types):
        if evt_type == "MissionCompleted":
            return "COMPLETED"
        if evt_type == "MissionFailed":
            return "FAILED"
        if evt_type == "MissionRejected":
            return "REJECTED"
        if evt_type == "ConfirmationRequested":
            return "AWAITING_CONFIRMATION"
        if evt_type in ("ConfirmationApproved", "MissionAccepted"):
            return "IN_PROGRESS"
    return "PENDING"


def _authenticate_permission_token(
    authorization: Optional[str],
    required_permission: str,
    container: ContainerResolver,
) -> Optional[UserIdentity]:
    if not _is_auth_enabled():
        return None
    token, _ = _resolve_request_auth_token(authorization)
    if not token:
        raise HTTPException(
            status_code=401,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        session_mgr = container.resolve("SessionManager")
        rbac = container.resolve("RBACManager")
    except Exception as exc:  # noqa: BLE001
        _logger.error("Security subsystems unavailable in container: %s", exc)
        raise HTTPException(status_code=503, detail="Security service unavailable")
    identity = session_mgr.validate_session(token)
    if identity is None:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not rbac.has_permission(identity, required_permission):
        raise HTTPException(status_code=403, detail="Insufficient permissions")
    return identity


def _authenticate_read_token(authorization: Optional[str], container: ContainerResolver) -> Optional[UserIdentity]:
    return _authenticate_permission_token(authorization, "read", container)


@app.get("/health")
@app.get("/healthz")
def health_liveness():
    """Sonda de liveness 24/7 sin dependencias externas."""
    return {"status": "ok", "service": "jarvis-gateway"}


@app.get("/health/ready")
@app.get("/readyz")
async def health_readiness(container: Any = Depends(get_container)):
    """Sonda de readiness: valida CoreEngine, EventBus y conectividad SQLite."""
    try:
        core = container.resolve("CoreEngine")
        bus = container.resolve("SystemEventBus")
        store = container.resolve("EventStore")
        await anyio.to_thread.run_sync(store.check_correlation_exists, "__healthcheck__")
    except Exception as exc:  # noqa: BLE001
        _logger.warning("Readiness dependency check failed: %s", exc)
        raise HTTPException(status_code=503, detail="Dependency unavailable")

    bus_running = bool(getattr(bus, "is_running", False))
    core_ready = getattr(core, "state", None) == CoreState.READY
    if not core_ready or not bus_running:
        state_name = getattr(getattr(core, "state", None), "name", "UNKNOWN")
        raise HTTPException(
            status_code=503,
            detail=f"Not ready (core_state={state_name}, bus_running={bus_running})",
        )
    return {
        "status": "ready",
        "core_state": core.state.name,
        "bus_running": bus_running,
    }


@app.get("/metrics", response_class=PlainTextResponse)
def prometheus_metrics(
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Exporta métricas operacionales en formato Prometheus."""
    metrics_public = os.environ.get("JARVIS_METRICS_PUBLIC", "false").strip().lower() in ("1", "true", "yes")
    if not metrics_public:
        _authenticate_permission_token(authorization, "audit", container)

    sections = []
    try:
        metrics_engine = container.resolve("MetricsEngine")
        exporter = getattr(metrics_engine, "export_prometheus", None)
        if callable(exporter):
            exported = exporter().strip()
            if exported:
                sections.append(exported)
    except Exception as _exc:  # noqa: BLE001
        _logger.debug("Suppressed non-fatal exception: %s", _exc)

    core_ready = 0.0
    bus_running = 0.0
    try:
        core = container.resolve("CoreEngine")
        if getattr(core, "state", None) == CoreState.READY:
            core_ready = 1.0
    except Exception as _exc:  # noqa: BLE001
        _logger.debug("Suppressed non-fatal exception: %s", _exc)
    try:
        bus = container.resolve("SystemEventBus")
        if getattr(bus, "is_running", False):
            bus_running = 1.0
    except Exception as _exc:  # noqa: BLE001
        _logger.debug("Suppressed non-fatal exception: %s", _exc)

    sections.append("# TYPE jarvis_core_ready gauge")
    sections.append(f"jarvis_core_ready {core_ready}")
    sections.append("# TYPE jarvis_eventbus_running gauge")
    sections.append(f"jarvis_eventbus_running {bus_running}")

    try:
        router = container.resolve("ModelRouter")
        get_usage = getattr(router, "get_all_usage", None) or getattr(router, "get_usage_snapshot", None)
        usage = get_usage() if callable(get_usage) else {}
        if isinstance(usage, Mapping) and usage:
            sections.append("# TYPE jarvis_llm_tokens_total counter")
            sections.append("# TYPE jarvis_llm_cost_usd_total counter")
            for ws, stats in sorted(usage.items()):
                ws_safe = str(ws).replace('"', '\\"')
                tokens = float(stats.get("total_tokens", 0)) if isinstance(stats, Mapping) else 0.0
                cost = float(stats.get("estimated_cost_usd", 0.0)) if isinstance(stats, Mapping) else 0.0
                sections.append(f'jarvis_llm_tokens_total{{workspace="{ws_safe}"}} {tokens}')
                sections.append(f'jarvis_llm_cost_usd_total{{workspace="{ws_safe}"}} {cost}')
    except Exception as _exc:  # noqa: BLE001
        _logger.debug("Suppressed non-fatal exception: %s", _exc)

    return PlainTextResponse(content="\n".join(sections) + "\n", media_type="text/plain; version=0.0.4")


@app.get("/api/v1/missions")
async def list_workspace_missions(
    limit: int = Query(default=25, ge=1, le=100),
    cursor: Optional[float] = Query(default=None),
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Lista misiones recientes del workspace con paginación SQL O(limit) sin fuga multi-tenant."""
    ws_id = x_workspace_id.strip()
    _authenticate_http_request(authorization, ws_id, "read", container)
    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    store = container.resolve("EventStore")
    if hasattr(store, "list_mission_summaries"):
        raw_summaries, next_cursor = await anyio.to_thread.run_sync(
            lambda: store.list_mission_summaries(ws_id, limit=limit, cursor=cursor)
        )
        missions = []
        for data in raw_summaries:
            evt_types = data["event_types"]
            status_label = _derive_mission_status(evt_types)
            missions.append(
                {
                    "mission_id": data["mission_id"],
                    "workspace_id": data["workspace_id"],
                    "status": status_label,
                    "intent": data["intent"],
                    "updated_at": data["updated_at"],
                    "last_event_type": evt_types[-1] if evt_types else "",
                    "pending_action": data["pending_action"] if status_label == "AWAITING_CONFIRMATION" else None,
                    "last_output": data["last_output"],
                }
            )
        return {"workspace_id": ws_id, "missions": missions, "next_cursor": next_cursor}

    events = await anyio.to_thread.run_sync(store.list, ws_id)

    grouped: dict = {}
    for evt in events:
        corr_id = getattr(evt, "correlation_id", None)
        if not corr_id:
            continue
        bucket = grouped.setdefault(
            corr_id,
            {
                "mission_id": corr_id,
                "workspace_id": ws_id,
                "intent": "",
                "event_types": [],
                "updated_at": evt.timestamp,
                "pending_action": None,
                "last_output": None,
            },
        )
        bucket["event_types"].append(evt.event_type)
        bucket["updated_at"] = max(bucket["updated_at"], evt.timestamp)
        payload = _to_json_safe(evt.payload) if evt.payload else {}
        if evt.event_type == "MissionReceived" and isinstance(payload, dict):
            bucket["intent"] = str(payload.get("intent", ""))[:240]
        elif evt.event_type == "ConfirmationRequested" and isinstance(payload, dict):
            bucket["pending_action"] = {
                "tool": payload.get("tool") or payload.get("action") or "sensitive_action",
                "reason": payload.get("reason") or payload.get("description") or "Confirmation required",
            }
        elif evt.event_type in ("MissionCompleted", "MissionFailed", "MissionRejected") and isinstance(payload, dict):
            bucket["last_output"] = payload.get("output") or payload.get("text_output") or payload.get("reason") or payload.get("error")

    missions = []
    for data in grouped.values():
        if cursor is not None and data["updated_at"] >= cursor:
            continue
        evt_types = data["event_types"]
        status_label = _derive_mission_status(evt_types)
        missions.append(
            {
                "mission_id": data["mission_id"],
                "workspace_id": data["workspace_id"],
                "status": status_label,
                "intent": data["intent"],
                "updated_at": data["updated_at"],
                "last_event_type": evt_types[-1] if evt_types else "",
                "pending_action": data["pending_action"] if status_label == "AWAITING_CONFIRMATION" else None,
                "last_output": data["last_output"],
            }
        )
    missions.sort(key=lambda item: item["updated_at"], reverse=True)
    page = missions[:limit]
    next_cursor = page[-1]["updated_at"] if len(missions) > limit and page else None
    return {"workspace_id": ws_id, "missions": page, "next_cursor": next_cursor}


def _mask_phone_pii(phone: str) -> str:
    """Enmascara números telefónicos PII dejando únicamente los últimos 4 dígitos para perfiles no-admin."""
    cleaned = str(phone or "").strip()
    if not cleaned:
        return ""
    if len(cleaned) <= 4:
        return "*" * len(cleaned)
    return ("*" * (len(cleaned) - 4)) + cleaned[-4:]


@app.get("/api/v1/system/status")
def get_system_status(
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Telemetría de estado de runtime, proveedores IA, skills y servidores MCP para el panel."""
    ws_id = x_workspace_id.strip()
    identity = _authenticate_http_request(authorization, ws_id, "read", container)
    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    is_admin = False
    if identity is None:
        is_admin = True
    else:
        try:
            rbac = container.resolve("RBACManager")
            is_admin = bool(rbac.has_permission(identity, "admin"))
        except Exception as _exc:  # noqa: BLE001
            _logger.debug("RBACManager check failed during system/status PII masking: %s", _exc)
            is_admin = False

    core_state = "UNKNOWN"
    bus_running = False
    try:
        core = container.resolve("CoreEngine")
        core_state = getattr(getattr(core, "state", None), "name", "UNKNOWN")
    except Exception as _exc:  # noqa: BLE001
        _logger.debug("Suppressed non-fatal exception: %s", _exc)
    try:
        bus = container.resolve("SystemEventBus")
        bus_running = bool(getattr(bus, "is_running", False))
    except Exception as _exc:  # noqa: BLE001
        _logger.debug("Suppressed non-fatal exception: %s", _exc)

    llm_info: dict = {"router_active": False, "providers": [], "workspace_usage": {}}
    try:
        router = container.resolve("ModelRouter")
        providers = []
        raw_adapters = getattr(router, "adapters", None)
        adapter_seq = list(raw_adapters) if isinstance(raw_adapters, (list, tuple)) else []
        if adapter_seq:
            for idx, adp in enumerate(adapter_seq):
                providers.append(
                    {
                        "role": "primary" if idx == 0 else "fallback",
                        "name": str(getattr(adp, "provider_name", type(adp).__name__)),
                        "model": str(getattr(adp, "default_model", None) or getattr(adp, "model", "")),
                    }
                )
        elif hasattr(router, "provider_name"):
            providers.append(
                {
                    "role": "primary",
                    "name": str(getattr(router, "provider_name", type(router).__name__)),
                    "model": str(getattr(router, "default_model", None) or getattr(router, "model", "")),
                }
            )

        get_ws_usage = getattr(router, "get_workspace_usage", None)
        if callable(get_ws_usage):
            ws_usage = _to_json_safe(get_ws_usage(ws_id) or {})
        else:
            get_all = getattr(router, "get_all_usage", None) or getattr(router, "get_usage_snapshot", None)
            usage_map = get_all() if callable(get_all) else {}
            ws_usage = _to_json_safe(usage_map.get(ws_id, {})) if isinstance(usage_map, Mapping) else {}
        llm_info = {
            "router_active": True,
            "providers": providers,
            "workspace_usage": ws_usage,
        }
    except Exception as _exc:  # noqa: BLE001
        _logger.debug("Suppressed non-fatal exception: %s", _exc)

    skills_list: list = []
    try:
        loader = container.resolve("SkillLoader")
        get_all = getattr(loader, "list_skills", None) or getattr(loader, "get_loaded_skills", None)
        if callable(get_all):
            for sk in get_all():
                skills_list.append(str(getattr(sk, "name", sk)))
        else:
            loaded_map = getattr(loader, "_skills", None) or getattr(loader, "skills", None)
            if isinstance(loaded_map, Mapping):
                skills_list = [str(k) for k in loaded_map.keys()]
    except Exception as _exc:  # noqa: BLE001
        _logger.debug("Suppressed non-fatal exception: %s", _exc)

    mcp_servers: list = []
    mcp_tools: list = []
    try:
        mcp_reg = container.resolve("MCPRegistry")
        list_srv = getattr(mcp_reg, "list_servers", None)
        if callable(list_srv):
            mcp_servers = [str(s) for s in list_srv()]
        list_tools = getattr(mcp_reg, "list_tools", None)
        if callable(list_tools):
            for tool in list_tools():
                if hasattr(tool, "server_name") and hasattr(tool, "name"):
                    mcp_tools.append(f"{tool.server_name}:{tool.name}")
                else:
                    mcp_tools.append(str(tool))
    except Exception as _exc:  # noqa: BLE001
        _logger.debug("Suppressed non-fatal exception: %s", _exc)

    capabilities_list: list = []
    try:
        agent_engine = container.resolve("AgentEngine")
        cap_reg = getattr(agent_engine, "capability_registry", None)
        list_caps = getattr(cap_reg, "list_capabilities", None)
        if callable(list_caps):
            capabilities_list = sorted(str(c) for c in list_caps())
    except Exception as _exc:  # noqa: BLE001
        _logger.debug("Suppressed non-fatal exception: %s", _exc)

    omnichannel_info: dict = {
        "whatsapp_configured": False,
        "pending_count": 0,
        "copilot_default": True,
    }
    try:
        wa_adapter = container.resolve("WhatsAppChannelAdapter")
        pol = wa_adapter.get_policy_state(workspace_id=ws_id)
        pending_items = wa_adapter.list_pending(workspace_id=ws_id)
        raw_owner_phone = str(getattr(pol, "owner_phone", ""))
        omnichannel_info = {
            "whatsapp_configured": bool(raw_owner_phone),
            "owner_phone": raw_owner_phone if is_admin else _mask_phone_pii(raw_owner_phone),
            "whitelist_count": len(getattr(pol, "whitelist_phones", ()) or ()),
            "pending_count": len(pending_items),
            "copilot_default": bool(getattr(pol, "copilot_default", True)),
        }
    except Exception as _exc:  # noqa: BLE001
        _logger.debug("Suppressed non-fatal exception: %s", _exc)

    return {
        "status": "ready" if (core_state == "READY" and bus_running) else "degraded",
        "workspace_id": ws_id,
        "core_state": core_state,
        "bus_running": bus_running,
        "llm": llm_info,
        "skills": skills_list,
        "mcp_servers": mcp_servers,
        "mcp_tools": mcp_tools,
        "capabilities": capabilities_list,
        "omnichannel": omnichannel_info,
    }


@app.post("/api/v1/auth/login")
def login_access_token(
    payload: LoginPayload,
    request: Request,
    response: Response,
    container: Any = Depends(get_container),
):
    """Emite token Bearer + Cookie HttpOnly; SameSite=Strict + X-CSRF-Token validando vía AuthenticationManager."""
    username = payload.username.strip()
    client_ip = (request.client.host if request.client else "unknown") or "unknown"
    rate_limiter = get_rate_limiter()
    try:
        rate_limiter.acquire(f"gateway:login:user:{username}")
        rate_limiter.acquire(f"gateway:login:ip:{client_ip}")
    except Exception as exc:
        if isinstance(exc, RateLimiterExceededException) or type(exc).__name__ == "RateLimiterExceededException":
            raise HTTPException(status_code=429, detail="Rate limit exceeded for login attempts")
        raise

    try:
        auth_mgr = container.resolve("AuthenticationManager")
    except Exception as exc:  # noqa: BLE001
        _logger.error("AuthenticationManager unavailable: %s", exc)
        raise HTTPException(status_code=503, detail="Authentication service unavailable")

    token = auth_mgr.authenticate(username, payload.password)
    if not token:
        raise HTTPException(
            status_code=401,
            detail="Invalid username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    csrf_token = _issue_csrf_token_for_session(token)
    secure_cookie = _is_cookie_secure(request)
    response.set_cookie(
        key=_SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="strict",
        secure=secure_cookie,
        path="/",
        max_age=3600,
    )
    response.set_cookie(
        key=_CSRF_COOKIE_NAME,
        value=csrf_token,
        httponly=False,
        samesite="strict",
        secure=secure_cookie,
        path="/",
        max_age=3600,
    )
    return {"access_token": token, "token_type": "bearer", "csrf_token": csrf_token}


def _resolve_session_status(
    authorization: Optional[str],
    container: Any,
) -> dict[str, Any]:
    if not _is_auth_enabled():
        return {
            "authenticated": True,
            "auth_enabled": False,
            "user_id": "anonymous_dev",
            "username": "dev",
            "role": "ADMIN",
            "permissions": ["*"],
            "csrf_token": "",
        }
    token, _ = _resolve_request_auth_token(authorization)
    if not token:
        raise HTTPException(
            status_code=401,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        session_mgr = container.resolve("SessionManager")
    except Exception as exc:  # noqa: BLE001
        _logger.error("SessionManager unavailable: %s", exc)
        raise HTTPException(status_code=503, detail="Security service unavailable")

    identity = session_mgr.validate_session(token)
    if identity is None:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    csrf_tok = _get_csrf_token_for_session(token) or _issue_csrf_token_for_session(token)
    return {
        "authenticated": True,
        "auth_enabled": True,
        "user_id": identity.user_id,
        "username": identity.username,
        "role": identity.role.value,
        "permissions": list(identity.permissions),
        "csrf_token": csrf_tok,
    }


@app.get("/api/v1/auth/session")
def get_auth_session(
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Consulta la sesión web activa (Cookie HttpOnly o Bearer) y devuelve estado + CSRF token."""
    return _resolve_session_status(authorization, container)


@app.post("/api/v1/auth/session")
def verify_auth_session(
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Valida la sesión web activa (Cookie HttpOnly + X-CSRF-Token o Bearer)."""
    return _resolve_session_status(authorization, container)


@app.post("/api/v1/auth/ws-ticket")
def issue_websocket_ticket(
    payload: Optional[WsTicketPayload] = None,
    x_workspace_id: Optional[str] = Header(None, alias="X-Workspace-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Emite un ticket efímero single-use (TTL 30 s) para autenticar WebSockets sin ?token= en URL."""
    ws_id = ((payload.workspace_id if payload else None) or x_workspace_id or "").strip()
    if not ws_id:
        raise HTTPException(status_code=400, detail="workspace_id or X-Workspace-ID header is required")
    if ws_id in _RESERVED_WORKSPACES:
        raise HTTPException(status_code=403, detail="Access denied: reserved workspace")

    identity = _authenticate_http_request(authorization, ws_id, "read", container)
    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    if identity is None:
        from jarvis.security.contracts import Role

        identity = UserIdentity(
            user_id="anonymous_dev",
            username="dev",
            role=Role.ADMIN,
            permissions=["*"],
            metadata={"workspaces": [ws_id]},
        )

    mission_id = (payload.mission_id.strip() if (payload and payload.mission_id) else None) or None
    ticket = _issue_ws_ticket(
        identity=identity,
        workspace_id=ws_id,
        mission_id=mission_id,
        ttl_seconds=_WS_TICKET_TTL_SECONDS,
    )
    return {
        "ticket": ticket,
        "expires_in": int(_WS_TICKET_TTL_SECONDS),
        "workspace_id": ws_id,
        "mission_id": mission_id,
    }


@app.post("/api/v1/auth/logout")
def logout_access_token(
    response: Response,
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Revoca la sesión activa (Bearer o Cookie HttpOnly + X-CSRF-Token) y limpia cookies."""
    token, _ = _resolve_request_auth_token(authorization)
    if _is_auth_enabled():
        if not token:
            raise HTTPException(
                status_code=401,
                detail="Authentication required",
                headers={"WWW-Authenticate": "Bearer"},
            )
        try:
            session_mgr = container.resolve("SessionManager")
        except Exception as exc:  # noqa: BLE001
            _logger.error("SessionManager unavailable: %s", exc)
            raise HTTPException(status_code=503, detail="Security service unavailable")
        identity = session_mgr.validate_session(token)
        if identity is None:
            raise HTTPException(
                status_code=401,
                detail="Invalid or expired token",
                headers={"WWW-Authenticate": "Bearer"},
            )
        session_mgr.revoke_session(token)
        _revoke_csrf_token_for_session(token)
        response.delete_cookie(_SESSION_COOKIE_NAME, path="/")
        response.delete_cookie(_CSRF_COOKIE_NAME, path="/")
        return {"status": "revoked"}

    if token:
        try:
            session_mgr = container.resolve("SessionManager")
            session_mgr.revoke_session(token)
        except Exception as exc:  # noqa: BLE001
            _logger.debug("SessionManager unavailable during disabled-auth logout: %s", exc)
        _revoke_csrf_token_for_session(token)
    response.delete_cookie(_SESSION_COOKIE_NAME, path="/")
    response.delete_cookie(_CSRF_COOKIE_NAME, path="/")
    return {"status": "revoked"}


@app.post("/api/v1/workspaces", status_code=201)
def register_authorized_workspace(
    payload: WorkspaceCreatePayload,
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Registra un nuevo workspace autorizado (requiere rol ADMIN o permiso 'admin')."""
    _authenticate_permission_token(authorization, "admin", container)
    ws_id = payload.workspace_id
    if ws_id in _RESERVED_WORKSPACES:
        raise HTTPException(status_code=403, detail="Cannot register reserved system workspace")
    WorkspaceRegistry.register(ws_id)
    return {"workspace_id": ws_id, "status": "authorized"}


@app.get("/api/v1/workspaces")
def list_authorized_workspaces(
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Lista los workspaces autorizados para administración."""
    _authenticate_permission_token(authorization, "admin", container)
    return {"workspaces": WorkspaceRegistry.list_authorized(include_reserved=False)}


def _serialize_wa_policy(policy: Any) -> dict:
    return {
        "owner_phone": str(getattr(policy, "owner_phone", "")),
        "whitelist_phones": [str(p) for p in (getattr(policy, "whitelist_phones", ()) or ())],
        "copilot_default": bool(getattr(policy, "copilot_default", True)),
        "knowledge_workspace_id": str(getattr(policy, "knowledge_workspace_id", "default_workspace")),
    }


def _serialize_wa_pending(item: Any) -> dict:
    return {
        "item_id": str(getattr(item, "item_id", "")),
        "kind": str(getattr(item, "kind", "")),
        "recipient_phone": str(getattr(item, "recipient_phone", "")),
        "proposed_reply": str(getattr(item, "proposed_reply", "")),
        "reason": str(getattr(item, "reason", "")),
        "workspace_id": str(getattr(item, "workspace_id", "")),
        "user_id": str(getattr(item, "user_id", "")),
        "mission_id": str(getattr(item, "mission_id", "")),
        "original_message": str(getattr(item, "original_message", "")),
        "sender_name": str(getattr(item, "sender_name", "")),
        "created_at": float(getattr(item, "created_at", 0.0)),
        "status": str(getattr(item, "status", "PENDING")),
    }


def _serialize_wa_routing(res: Any) -> dict:
    gw_resp = getattr(res, "gateway_response", None)
    return {
        "tier": str(getattr(res, "tier", "")),
        "sender_phone": str(getattr(res, "sender_phone", "")),
        "handled_action": str(getattr(res, "handled_action", "")),
        "reply_to_sender": getattr(res, "reply_to_sender", None),
        "owner_notification": getattr(res, "owner_notification", None),
        "pending_item_id": getattr(res, "pending_item_id", None),
        "sent_via_bridge": bool(getattr(res, "sent_via_bridge", False)),
        "knowledge_hits": list(getattr(res, "knowledge_hits", ()) or ()),
        "mission_id": getattr(gw_resp, "mission_id", None) if gw_resp is not None else None,
        "details": _to_json_safe(getattr(res, "details", {}) or {}),
    }


_WA_WEBHOOK_MAX_SKEW_SECONDS = 300.0
_wa_webhook_lock = threading.RLock()
_wa_webhook_seen_sigs: "OrderedDict[str, float]" = OrderedDict()


def _get_wa_bridge_headers(include_json_ct: bool = False) -> dict[str, str]:
    headers: dict[str, str] = {}
    if include_json_ct:
        headers["Content-Type"] = "application/json"
    bridge_secret = os.environ.get("JARVIS_WA_BRIDGE_SECRET", "").strip()
    if bridge_secret:
        headers["X-Jarvis-Bridge-Token"] = bridge_secret
    return headers


def _verify_whatsapp_webhook_signature(raw_body: bytes, request: Request) -> None:
    """Valida obligatoriamente HMAC-SHA256 (`X-Jarvis-Webhook-Signature` + `X-Jarvis-Webhook-Timestamp` ±300s)."""
    secret = os.environ.get("JARVIS_WA_BRIDGE_SECRET", "").strip()
    if not secret:
        raise HTTPException(
            status_code=503,
            detail="WhatsApp webhook secret (JARVIS_WA_BRIDGE_SECRET) is not configured",
        )

    provided_sig = (request.headers.get("x-jarvis-webhook-signature") or "").strip()
    raw_ts = (request.headers.get("x-jarvis-webhook-timestamp") or "").strip()
    if not provided_sig or not raw_ts:
        raise HTTPException(
            status_code=401,
            detail="Missing X-Jarvis-Webhook-Signature or X-Jarvis-Webhook-Timestamp header",
        )

    try:
        ts_val = float(raw_ts)
    except ValueError:
        raise HTTPException(status_code=401, detail="Invalid X-Jarvis-Webhook-Timestamp header")

    now = time.time()
    if abs(now - ts_val) > _WA_WEBHOOK_MAX_SKEW_SECONDS:
        raise HTTPException(status_code=401, detail="Expired or skewed webhook timestamp (anti-replay)")

    signed_payload = f"{raw_ts}.".encode("utf-8") + raw_body
    expected_sig = "sha256=" + hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(provided_sig, expected_sig):
        raise HTTPException(status_code=401, detail="Invalid X-Jarvis-Webhook-Signature")

    replay_key = f"{raw_ts}:{provided_sig}"
    with _wa_webhook_lock:
        expired_keys = [k for k, exp in _wa_webhook_seen_sigs.items() if now > exp]
        for k in expired_keys:
            _wa_webhook_seen_sigs.pop(k, None)
        if replay_key in _wa_webhook_seen_sigs:
            raise HTTPException(status_code=401, detail="Replayed webhook signature rejected")
        _wa_webhook_seen_sigs[replay_key] = now + _WA_WEBHOOK_MAX_SKEW_SECONDS
        _wa_webhook_seen_sigs.move_to_end(replay_key)
        while len(_wa_webhook_seen_sigs) > _MAX_SESSION_AUX_ENTRIES:
            _wa_webhook_seen_sigs.popitem(last=False)


@app.post("/api/v1/channels/whatsapp/webhook")
async def whatsapp_webhook(
    request: Request,
    auto_send: bool = Query(default=True),
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Recibe eventos entrantes de WhatsApp validando HMAC-SHA256 + anti-replay e ignorando workspace_id del body."""
    ws_id = x_workspace_id.strip()
    _authenticate_http_request(authorization, ws_id, "execute", container)
    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    raw_body = await request.body()
    _verify_whatsapp_webhook_signature(raw_body, request)

    try:
        payload = json.loads(raw_body.decode("utf-8")) if raw_body else {}
    except (UnicodeDecodeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid JSON webhook body")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Webhook payload must be a JSON object")

    adapter = container.resolve("WhatsAppChannelAdapter")
    inbound_requests = adapter.parse_webhook_payload(
        payload,
        default_workspace_id=ws_id,
        trust_payload_workspace=False,
    )
    results = [
        _serialize_wa_routing(await anyio.to_thread.run_sync(adapter.process_inbound, req, auto_send))
        for req in inbound_requests
    ]
    return {"processed": len(results), "results": results}


@app.get("/api/v1/channels/whatsapp/status")
def get_whatsapp_status(
    probe_bridge: bool = Query(default=False),
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Retorna política activa, bandeja Copiloto pendiente del workspace y estado del puente Baileys."""
    ws_id = x_workspace_id.strip()
    identity = _authenticate_http_request(authorization, ws_id, "read", container)
    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    is_admin = True
    if identity is not None:
        try:
            rbac_mgr = container.resolve("RBACManager")
            is_admin = bool(rbac_mgr.has_permission(identity, "admin"))
        except Exception as _exc:  # noqa: BLE001
            _logger.debug("Suppressed non-fatal exception: %s", _exc)
            is_admin = False

    adapter = container.resolve("WhatsAppChannelAdapter")
    policy = adapter.get_policy_state(workspace_id=ws_id)
    pending = adapter.list_pending(workspace_id=ws_id)

    proactive_status: dict = {}
    try:
        monitor = container.resolve("ProactiveOmnichannelMonitor")
        proactive_status = _to_json_safe(monitor.get_status() or {})
    except Exception as _exc:  # noqa: BLE001
        _logger.debug("Suppressed non-fatal exception: %s", _exc)

    bridge_url = os.environ.get("JARVIS_WA_BRIDGE_URL", "http://127.0.0.1:8090").rstrip("/")
    bridge_health: Optional[dict] = None
    if probe_bridge:
        bridge_headers = _get_wa_bridge_headers(include_json_ct=False)
        try:
            resp = httpx.get(f"{bridge_url}/status", headers=bridge_headers, timeout=1.2)
            if resp.status_code != 200:
                resp = httpx.get(f"{bridge_url}/health", timeout=1.2)
            if resp.status_code == 200:
                raw_bridge = resp.json()
                if isinstance(raw_bridge, dict):
                    bridge_health = {
                        **raw_bridge,
                        "status": raw_bridge.get("status", "ok"),
                        "bridge_status": raw_bridge.get("bridge_status") or raw_bridge.get("status") or "unknown",
                        "connected": bool(raw_bridge.get("connected", False)),
                        "qr_data_url": raw_bridge.get("qr_data_url") if is_admin else None,
                        "user": raw_bridge.get("user") if is_admin else None,
                        "lastError": raw_bridge.get("lastError"),
                    }
                else:
                    bridge_health = {"status": "ok", "bridge_status": "unknown", "connected": False, "qr_data_url": None, "user": None, "lastError": None}
            else:
                bridge_health = {
                    "status": "error",
                    "bridge_status": "error",
                    "connected": False,
                    "qr_data_url": None,
                    "user": None,
                    "lastError": f"HTTP {resp.status_code}",
                    "code": resp.status_code,
                }
        except Exception as exc:  # noqa: BLE001
            bridge_health = {
                "status": "offline",
                "bridge_status": "offline",
                "connected": False,
                "qr_data_url": None,
                "user": None,
                "lastError": str(exc),
                "error": str(exc),
            }

    return {
        "workspace_id": ws_id,
        "policy": _serialize_wa_policy(policy),
        "pending_count": len(pending),
        "pending": [_serialize_wa_pending(item) for item in pending],
        "proactive_monitor": proactive_status,
        "bridge_url": bridge_url,
        "bridge_health": bridge_health,
    }


@app.post("/api/v1/channels/whatsapp/policy")
def update_whatsapp_policy(
    payload: WhatsAppPolicyPayload,
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Actualiza el número propietario, whitelist y modo copiloto de WhatsApp del workspace."""
    ws_id = x_workspace_id.strip()
    _authenticate_http_request(authorization, ws_id, "write", container)
    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    adapter = container.resolve("WhatsAppChannelAdapter")
    updated = adapter.update_policy(
        owner_phone=payload.owner_phone,
        whitelist_phones=payload.whitelist_phones,
        copilot_default=payload.copilot_default,
        knowledge_workspace_id=payload.knowledge_workspace_id or ws_id,
        workspace_id=ws_id,
    )
    return {"workspace_id": ws_id, "policy": _serialize_wa_policy(updated)}


@app.post("/api/v1/channels/whatsapp/pending/{item_id}/decision")
def decide_whatsapp_pending(
    item_id: str,
    payload: WhatsAppPendingDecisionPayload,
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Aprueba o rechaza un borrador Copiloto / confirmación Core pendiente acotado al workspace."""
    ws_id = x_workspace_id.strip()
    _authenticate_http_request(authorization, ws_id, "approve", container)
    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    adapter = container.resolve("WhatsAppChannelAdapter")
    result = adapter.decide_pending(
        item_id=item_id,
        approved=payload.approved,
        reason=payload.reason or "",
        auto_send=payload.auto_send,
        workspace_id=ws_id,
    )
    if result is None:
        raise HTTPException(status_code=404, detail=f"Pending item '{item_id}' not found in workspace")
    return {
        "workspace_id": ws_id,
        "decision": _serialize_wa_routing(result),
        "pending": [_serialize_wa_pending(item) for item in adapter.list_pending(workspace_id=ws_id)],
    }


@app.post("/api/v1/integrations/omnicanal/check")
def trigger_omnichannel_check(
    payload: OmnichannelCheckPayload,
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Dispara bajo demanda un ciclo de supervisión proactiva Gmail + Google Drive + WhatsApp."""
    ws_id = x_workspace_id.strip()
    _authenticate_http_request(authorization, ws_id, "execute", container)
    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    monitor = container.resolve("ProactiveOmnichannelMonitor")
    res = monitor.run_cycle(
        workspace_id=ws_id,
        drive_folder_id=payload.drive_folder_id,
        gmail_query=payload.gmail_query,
        notify_owner=payload.notify_owner,
        max_emails=payload.max_emails,
    )
    return {
        "workspace_id": ws_id,
        "checked_at": float(getattr(res, "checked_at", 0.0)),
        "unread_emails_count": int(getattr(res, "unread_emails_count", 0)),
        "urgent_emails_count": int(getattr(res, "urgent_emails_count", 0)),
        "urgent_subjects": list(getattr(res, "urgent_subjects", ()) or ()),
        "drive_chunks_synced": int(getattr(res, "drive_chunks_synced", 0)),
        "owner_notified": bool(getattr(res, "owner_notified", False)),
        "alert_text": str(getattr(res, "alert_text", "")),
        "errors": list(getattr(res, "errors", ()) or ()),
    }


@app.post("/api/v1/channels/whatsapp/bridge/{action}")
def control_whatsapp_bridge(
    action: str,
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Reenvía comandos de control (reconnect/logout) al puente privado WhatsApp con X-Jarvis-Bridge-Token."""
    ws_id = x_workspace_id.strip()
    if not ws_id:
        raise HTTPException(status_code=400, detail="X-Workspace-ID header is required")
    _authenticate_permission_token(authorization, "admin", container)
    if ws_id in _RESERVED_WORKSPACES or not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    clean_action = action.strip().lower()
    if clean_action not in ("reconnect", "logout"):
        raise HTTPException(status_code=400, detail="Unsupported bridge action; allowed: reconnect, logout")

    bridge_url = os.environ.get("JARVIS_WA_BRIDGE_URL", "http://127.0.0.1:8090").rstrip("/")
    bridge_headers = _get_wa_bridge_headers(include_json_ct=True)
    try:
        resp = httpx.post(f"{bridge_url}/{clean_action}", json={}, headers=bridge_headers, timeout=5.0)
    except Exception as exc:  # noqa: BLE001
        _logger.warning("WhatsApp bridge control failed for action '%s': %s", clean_action, exc)
        raise HTTPException(status_code=502, detail="WhatsApp bridge unreachable")

    if resp.status_code >= 400:
        raise HTTPException(status_code=502, detail=f"WhatsApp bridge error ({resp.status_code})")

    try:
        body = resp.json()
    except ValueError:
        body = {"raw": resp.text}
    if isinstance(body, dict):
        return {"ok": True, "workspace_id": ws_id, "action": clean_action, **body}
    return {"ok": True, "workspace_id": ws_id, "action": clean_action, "result": body}


@app.get("/api/v1/sessions")
async def list_workspace_sessions(
    limit: int = Query(default=30, ge=1, le=100),
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Lista sesiones conversacionales activas del workspace."""
    ws_id = x_workspace_id.strip()
    _authenticate_http_request(authorization, ws_id, "read", container)
    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    conv_store = container.resolve("ConversationStore")
    sessions = await anyio.to_thread.run_sync(conv_store.list_sessions, ws_id, limit)
    return {"workspace_id": ws_id, "sessions": sessions}


@app.get("/api/v1/sessions/{session_id}/history")
async def get_session_history(
    session_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Devuelve el historial detallado de turnos de una sesión."""
    ws_id = x_workspace_id.strip()
    _authenticate_http_request(authorization, ws_id, "read", container)
    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    conv_store = container.resolve("ConversationStore")
    messages = await anyio.to_thread.run_sync(conv_store.get_history_detailed, ws_id, session_id, limit)
    return {"workspace_id": ws_id, "session_id": session_id, "messages": messages}


@app.delete("/api/v1/sessions/{session_id}")
async def delete_workspace_session(
    session_id: str,
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Elimina los turnos persistidos de una sesión en el workspace."""
    ws_id = x_workspace_id.strip()
    _authenticate_http_request(authorization, ws_id, "write", container)
    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    conv_store = container.resolve("ConversationStore")
    await anyio.to_thread.run_sync(conv_store.clear_session, ws_id, session_id)
    return {"workspace_id": ws_id, "session_id": session_id, "deleted": True}


@app.get("/api/v1/memory/search")
async def search_workspace_memory(
    q: Optional[str] = Query(default=None, max_length=512),
    query: Optional[str] = Query(default=None, max_length=512),
    limit: int = Query(default=20, ge=1, le=100),
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Busca o lista memorias cognitivas del workspace."""
    ws_id = x_workspace_id.strip()
    _authenticate_http_request(authorization, ws_id, "read", container)
    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    search_text = (q if q is not None else (query or "")).strip()
    mem_engine = container.resolve("MemoryEngine")
    mem_query = MemoryQuery(workspace_id=ws_id, query_text=search_text, limit=limit)
    try:
        res = await anyio.to_thread.run_sync(mem_engine.query_context, mem_query)
    except (RuntimeError, httpx.HTTPError, sqlite3.OperationalError) as exc:
        _logger.error("Memory search failed in workspace '%s': %s", ws_id, exc)
        raise HTTPException(
            status_code=503,
            detail="Memory embedding or storage provider unavailable",
        ) from exc
    items = [
        {
            "memory_id": item.memory_id,
            "workspace_id": item.workspace_id,
            "memory_type": item.memory_type.value if hasattr(item.memory_type, "value") else str(item.memory_type),
            "content": item.content,
            "tags": list(item.tags or ()),
            "metadata": _to_json_safe(item.metadata) if item.metadata else {},
            "timestamp": float(item.timestamp or 0.0),
        }
        for item in res.items
    ]
    return {"workspace_id": ws_id, "query": search_text, "count": len(items), "items": items}


@app.post("/api/v1/memory", status_code=201)
async def create_workspace_memory(
    payload: MemoryCreatePayload,
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Crea una nueva nota en la memoria cognitiva del workspace."""
    ws_id = x_workspace_id.strip()
    identity = _authenticate_http_request(authorization, ws_id, "write", container)
    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    raw_type = (payload.memory_type or "SEMANTIC").strip().upper()
    try:
        mem_type = MemoryType[raw_type]
    except KeyError:
        raise HTTPException(status_code=400, detail=f"Invalid memory_type: {payload.memory_type}")

    meta = dict(payload.metadata or {})
    if payload.tags:
        meta["tags"] = list(payload.tags)

    mem_engine = container.resolve("MemoryEngine")
    try:
        eval_res = await anyio.to_thread.run_sync(
            mem_engine.evaluate_and_store,
            ws_id,
            payload.content.strip(),
            mem_type,
            meta,
        )
        if eval_res.verdict == EvaluationVerdict.DISCARD or eval_res.proposed_item is None:
            raise HTTPException(status_code=400, detail=eval_res.reason)
        if eval_res.requires_user_confirmation:
            can_approve = True
            if identity is not None:
                try:
                    rbac_mgr = container.resolve("RBACManager")
                    can_approve = bool(rbac_mgr.has_permission(identity, "approve"))
                except Exception as _exc:  # noqa: BLE001
                    _logger.debug("Suppressed non-fatal exception: %s", _exc)
                    can_approve = False
            if not can_approve:
                raise HTTPException(
                    status_code=403,
                    detail="Permanent memory requires explicit approval ('approve' permission, ADR-002)",
                )
            await anyio.to_thread.run_sync(mem_engine.save_confirmed_item, eval_res.proposed_item)
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (RuntimeError, httpx.HTTPError, sqlite3.OperationalError) as exc:
        _logger.error("Memory create failed in workspace '%s': %s", ws_id, exc)
        raise HTTPException(
            status_code=503,
            detail="Memory embedding or storage provider unavailable",
        ) from exc

    item = eval_res.proposed_item
    return {
        "workspace_id": ws_id,
        "memory_id": item.memory_id,
        "memory_type": item.memory_type.value if hasattr(item.memory_type, "value") else str(item.memory_type),
        "content": item.content,
        "timestamp": float(item.timestamp or 0.0),
    }


@app.delete("/api/v1/memory/{memory_id}")
async def delete_workspace_memory(
    memory_id: str,
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Marca como eliminada una memoria del workspace."""
    ws_id = x_workspace_id.strip()
    _authenticate_http_request(authorization, ws_id, "write", container)
    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    mem_engine = container.resolve("MemoryEngine")
    try:
        await anyio.to_thread.run_sync(mem_engine.forget, ws_id, memory_id)
    except (RuntimeError, httpx.HTTPError, sqlite3.OperationalError) as exc:
        _logger.error("Memory delete failed in workspace '%s': %s", ws_id, exc)
        raise HTTPException(
            status_code=503,
            detail="Memory storage provider unavailable",
        ) from exc
    return {"workspace_id": ws_id, "memory_id": memory_id, "deleted": True}


@app.get("/api/v1/skills/catalog")
def get_skills_catalog(
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Retorna el catálogo completo de Skills declarativas, herramientas MCP y capacidades."""
    ws_id = x_workspace_id.strip()
    _authenticate_http_request(authorization, ws_id, "read", container)
    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    skills_list: list = []
    try:
        loader = container.resolve("SkillLoader")
        list_fn = getattr(loader, "list_skills", None) or getattr(loader, "get_loaded_skills", None)
        raw_skills = list_fn() if callable(list_fn) else []
        for sk in raw_skills:
            name = str(getattr(sk, "name", sk))
            skills_list.append(
                {
                    "skill_id": str(getattr(sk, "skill_id", name)),
                    "name": name,
                    "description": str(getattr(sk, "description", "")),
                    "allowed_tools": [str(t) for t in (getattr(sk, "allowed_tools", ()) or ())],
                    "requires_confirmation": bool(getattr(sk, "requires_confirmation", False)),
                    "target": f"skill:{name}",
                }
            )
    except Exception as _exc:  # noqa: BLE001
        _logger.debug("Suppressed non-fatal exception: %s", _exc)

    mcp_servers: list = []
    mcp_tools: list = []
    mcp_tool_details: list = []
    try:
        mcp_reg = container.resolve("MCPRegistry")
        list_srv = getattr(mcp_reg, "list_servers", None)
        if callable(list_srv):
            mcp_servers = [str(s) for s in list_srv()]
        list_tools = getattr(mcp_reg, "list_tools", None)
        if callable(list_tools):
            for tool in list_tools():
                srv_name = str(getattr(tool, "server_name", ""))
                tool_name = str(getattr(tool, "name", tool))
                mcp_tools.append(f"{srv_name}:{tool_name}" if srv_name else tool_name)
                mcp_tool_details.append(
                    {
                        "server_name": srv_name,
                        "name": tool_name,
                        "description": str(getattr(tool, "description", "")),
                        "requires_confirmation": bool(getattr(tool, "requires_confirmation", True)),
                        "target": f"mcp:{srv_name}:{tool_name}" if srv_name else tool_name,
                    }
                )
    except Exception as _exc:  # noqa: BLE001
        _logger.debug("Suppressed non-fatal exception: %s", _exc)

    capabilities_list: list = []
    try:
        agent_engine = container.resolve("AgentEngine")
        cap_reg = getattr(agent_engine, "capability_registry", None)
        list_caps = getattr(cap_reg, "list_capabilities", None)
        if callable(list_caps):
            capabilities_list = sorted(str(c) for c in list_caps())
    except Exception as _exc:  # noqa: BLE001
        _logger.debug("Suppressed non-fatal exception: %s", _exc)

    return {
        "workspace_id": ws_id,
        "skills": skills_list,
        "mcp_servers": mcp_servers,
        "mcp_tools": mcp_tools,
        "mcp_tool_details": mcp_tool_details,
        "capabilities": capabilities_list,
    }


@app.get("/api/v1/integrations/google/status")
def get_google_integration_status(
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Retorna el estado de autenticación Google particionado por (workspace_id, user_id)."""
    ws_id = x_workspace_id.strip()
    identity = _authenticate_http_request(authorization, ws_id, "read", container)
    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    uid = identity.user_id if identity is not None else "default_user"
    oauth_mgr = container.resolve("GoogleOAuthManager")
    return {"workspace_id": ws_id, **oauth_mgr.get_status(workspace_id=ws_id, user_id=uid)}


@app.post("/api/v1/integrations/google/oauth/config")
def save_google_oauth_config(
    payload: GoogleOAuthConfigPayload,
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Guarda CLIENT_ID y CLIENT_SECRET de Google OAuth2 en la bóveda cifrada por (workspace_id, user_id)."""
    ws_id = x_workspace_id.strip()
    identity = _authenticate_http_request(authorization, ws_id, "write", container)
    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    uid = identity.user_id if identity is not None else "default_user"
    oauth_mgr = container.resolve("GoogleOAuthManager")
    try:
        res = oauth_mgr.save_client_credentials(
            payload.client_id,
            payload.client_secret,
            workspace_id=ws_id,
            user_id=uid,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"workspace_id": ws_id, **res, **oauth_mgr.get_status(workspace_id=ws_id, user_id=uid)}


@app.get("/api/v1/integrations/google/oauth/start")
def start_google_oauth(
    redirect_uri: Optional[str] = Query(default=None, max_length=1024),
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Inicia flujo OAuth2 + PKCE para Google y devuelve URL de autorización."""
    ws_id = x_workspace_id.strip()
    identity = _authenticate_http_request(authorization, ws_id, "write", container)
    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    uid = identity.user_id if identity is not None else "default_user"
    oauth_mgr = container.resolve("GoogleOAuthManager")
    try:
        res = oauth_mgr.start_authorization(workspace_id=ws_id, redirect_uri=redirect_uri, user_id=uid)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"workspace_id": ws_id, **res}


@app.get("/api/v1/integrations/google/oauth/callback", response_class=HTMLResponse)
async def google_oauth_callback(
    code: Optional[str] = Query(default=None),
    state: Optional[str] = Query(default=None),
    error: Optional[str] = Query(default=None),
    container: Any = Depends(get_container),
):
    """Callback OAuth2 de Google (popup) que intercambia el código y notifica a window.opener con origen restringido."""
    if error:
        safe_err = html.escape(error)
        return HTMLResponse(
            content=(
                "<!doctype html><html lang='es'><head><meta charset='utf-8'>"
                "<title>Error OAuth2 Google</title></head>"
                "<body style='font-family:sans-serif;background:#070b12;color:#ff6b81;padding:24px;'>"
                f"<h2>Error de autorización Google</h2><p>{safe_err}</p></body></html>"
            ),
            status_code=400,
        )
    if not code or not state:
        return HTMLResponse(
            content=(
                "<!doctype html><html lang='es'><head><meta charset='utf-8'>"
                "<title>Callback OAuth2 inválido</title></head>"
                "<body style='font-family:sans-serif;background:#070b12;color:#ff6b81;padding:24px;'>"
                "<h2>Faltan parámetros code o state</h2></body></html>"
            ),
            status_code=400,
        )

    oauth_mgr = container.resolve("GoogleOAuthManager")
    try:
        result = await anyio.to_thread.run_sync(oauth_mgr.handle_callback, code, state)
    except Exception as exc:  # noqa: BLE001
        safe_err = html.escape(str(exc))
        return HTMLResponse(
            content=(
                "<!doctype html><html lang='es'><head><meta charset='utf-8'>"
                "<title>Error OAuth2 Google</title></head>"
                "<body style='font-family:sans-serif;background:#070b12;color:#ff6b81;padding:24px;'>"
                f"<h2>No se pudo completar OAuth2</h2><p>{safe_err}</p></body></html>"
            ),
            status_code=400,
        )

    connected_email = str(result.get("connected_email") or "")
    safe_email_html = html.escape(connected_email or "Cuenta Google")
    msg_payload = json.dumps(
        {
            "type": "JARVIS_GOOGLE_OAUTH_OK",
            "connected_email": connected_email,
            "workspace_id": result.get("workspace_id", "default_workspace"),
        }
    )
    allowed_origins = _get_cors_origins()
    target_origin = allowed_origins[0]
    target_origin_js = json.dumps(target_origin)
    script_nonce = secrets.token_urlsafe(16)
    resp = HTMLResponse(
        content=(
            "<!doctype html><html lang='es'><head><meta charset='utf-8'>"
            "<title>Google Conectado — JARVIS</title></head>"
            "<body style='font-family:sans-serif;background:#070b12;color:#00f0ff;padding:24px;'>"
            "<h2>Google conectado correctamente</h2>"
            f"<p style='color:#e6f4ff;'>Cuenta: {safe_email_html}</p>"
            "<p style='color:#9fb4c7;'>Puedes cerrar esta ventana.</p>"
            f"<script nonce='{script_nonce}'>"
            f"try{{if(window.opener){{window.opener.postMessage({msg_payload},{target_origin_js});}}}}catch(e){{}}"
            "setTimeout(function(){window.close();},400);"
            "</script></body></html>"
        ),
        status_code=200,
    )
    resp.headers["Content-Security-Policy"] = (
        f"default-src 'none'; style-src 'unsafe-inline'; script-src 'nonce-{script_nonce}'; frame-ancestors 'none'"
    )
    return resp


@app.post("/api/v1/integrations/google/oauth/disconnect")
def disconnect_google_oauth(
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Elimina tokens OAuth2 de Google de la bóveda cifrada para (workspace_id, user_id)."""
    ws_id = x_workspace_id.strip()
    identity = _authenticate_http_request(authorization, ws_id, "write", container)
    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    uid = identity.user_id if identity is not None else "default_user"
    oauth_mgr = container.resolve("GoogleOAuthManager")
    res = oauth_mgr.disconnect(workspace_id=ws_id, user_id=uid)
    return {"workspace_id": ws_id, **res, **oauth_mgr.get_status(workspace_id=ws_id, user_id=uid)}


@app.get("/api/v1/integrations/gmail/messages")
async def list_gmail_messages_quick(
    q: Optional[str] = Query(default=None, max_length=512),
    query: Optional[str] = Query(default=None, max_length=512),
    max_results: int = Query(default=10, ge=1, le=50),
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Consulta rápida de bandeja Gmail vía GmailCapability (REST/OAuth o CLI)."""
    ws_id = x_workspace_id.strip()
    identity = _authenticate_http_request(authorization, ws_id, "read", container)
    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    resolved_query = (q if q is not None else (query or "is:unread")).strip() or "is:unread"
    agent_engine = container.resolve("AgentEngine")
    gmail_cap = agent_engine.capability_registry.resolve("GMAIL_CAPABILITY")
    req = AgentTaskRequest(
        task_id=f"gw_gm_{uuid.uuid4().hex}",
        mission_id=f"gw_gm_{uuid.uuid4().hex}",
        agent_type="GMAIL_CAPABILITY",
        objective="Listar correos Gmail",
        parameters={"action": "list_messages", "query": resolved_query, "max_results": max_results},
        execution_context=ExecutionContext(
            workspace_id=ws_id,
            user_id=identity.user_id if identity is not None else "default_user",
        ),
    )
    res = await anyio.to_thread.run_sync(gmail_cap.execute, req)
    if not res.success:
        return {
            "workspace_id": ws_id,
            "ok": False,
            "query": resolved_query,
            "count": 0,
            "messages": [],
            "error": res.error_message,
        }
    data = dict(res.data or {})
    messages = list(data.get("messages") or [])
    return {
        "workspace_id": ws_id,
        "ok": True,
        "query": resolved_query,
        "count": len(messages),
        "messages": _to_json_safe(messages),
        "summary": res.output_text,
        "backend": str(data.get("backend") or "unknown"),
    }


@app.get("/api/v1/integrations/gdrive/files")
async def list_gdrive_files_quick(
    q: Optional[str] = Query(default=None, max_length=512),
    query: Optional[str] = Query(default=None, max_length=512),
    folder_id: Optional[str] = Query(default=None, max_length=256),
    max_results: int = Query(default=20, ge=1, le=100),
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Listado/búsqueda rápida de Google Drive vía GoogleDriveCapability (REST/OAuth o CLI)."""
    ws_id = x_workspace_id.strip()
    identity = _authenticate_http_request(authorization, ws_id, "read", container)
    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    resolved_query = (q if q is not None else (query or "")).strip()
    action = "search_files" if resolved_query else "list_files"
    agent_engine = container.resolve("AgentEngine")
    drive_cap = agent_engine.capability_registry.resolve("GDRIVE_CAPABILITY")
    req = AgentTaskRequest(
        task_id=f"gw_gd_{uuid.uuid4().hex}",
        mission_id=f"gw_gd_{uuid.uuid4().hex}",
        agent_type="GDRIVE_CAPABILITY",
        objective="Listar archivos Google Drive",
        parameters={
            "action": action,
            "query": resolved_query,
            "folder_id": (folder_id or "").strip(),
            "max_results": max_results,
        },
        execution_context=ExecutionContext(
            workspace_id=ws_id,
            user_id=identity.user_id if identity is not None else "default_user",
        ),
    )
    res = await anyio.to_thread.run_sync(drive_cap.execute, req)
    if not res.success:
        return {
            "workspace_id": ws_id,
            "ok": False,
            "query": resolved_query,
            "folder_id": (folder_id or "").strip(),
            "count": 0,
            "files": [],
            "error": res.error_message,
        }
    data = dict(res.data or {})
    files = list(data.get("files") or [])
    return {
        "workspace_id": ws_id,
        "ok": True,
        "query": resolved_query,
        "folder_id": (folder_id or "").strip(),
        "count": len(files),
        "files": _to_json_safe(files),
        "summary": res.output_text,
        "backend": str(data.get("backend") or "unknown"),
    }


@app.post("/api/v1/integrations/omnicanal/monitor/{action}")
def control_proactive_monitor(
    action: str,
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Inicia o detiene de forma idempotente el monitor proactivo omnicanal en background."""
    ws_id = x_workspace_id.strip()
    if not ws_id:
        raise HTTPException(status_code=400, detail="X-Workspace-ID header is required")
    _authenticate_permission_token(authorization, "admin", container)
    if ws_id in _RESERVED_WORKSPACES or not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    clean_action = action.strip().lower()
    if clean_action not in ("start", "stop"):
        raise HTTPException(status_code=400, detail="Unsupported monitor action; allowed: start, stop")

    monitor = container.resolve("ProactiveOmnichannelMonitor")
    if clean_action == "start":
        monitor.start()
    else:
        monitor.stop()
    return {"workspace_id": ws_id, "action": clean_action, **_to_json_safe(monitor.get_status() or {})}


@app.get("/api/v1/system/backups")
async def list_system_backups(
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Lista respaldos SQLite disponibles y el estado del programador periódico."""
    ws_id = x_workspace_id.strip()
    if not ws_id:
        raise HTTPException(status_code=400, detail="X-Workspace-ID header is required")
    _authenticate_permission_token(authorization, "admin", container)
    if ws_id in _RESERVED_WORKSPACES or not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    bm = container.resolve("BackupManager")
    scheduler = await anyio.to_thread.run_sync(bm.get_scheduler_status)
    backups = await anyio.to_thread.run_sync(bm.list_sqlite_backups)
    return {
        "workspace_id": ws_id,
        "scheduler": _to_json_safe(scheduler),
        "backups": _to_json_safe(backups),
    }


@app.post("/api/v1/system/backups")
async def create_system_backup(
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Ejecuta bajo demanda un respaldo online SQLite con verificación PRAGMA integrity_check."""
    ws_id = x_workspace_id.strip()
    if not ws_id:
        raise HTTPException(status_code=400, detail="X-Workspace-ID header is required")
    _authenticate_permission_token(authorization, "admin", container)
    if ws_id in _RESERVED_WORKSPACES or not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    bm = container.resolve("BackupManager")
    db_path = getattr(bm, "_db_path", None)
    if not db_path or not os.path.exists(db_path):
        raise HTTPException(
            status_code=400,
            detail=f"SQLite backup unavailable: database path is missing or does not exist ({db_path})",
        )

    path = await anyio.to_thread.run_sync(bm.backup_sqlite)
    integrity_ok = await anyio.to_thread.run_sync(bm.verify_sqlite_integrity, path)
    scheduler = await anyio.to_thread.run_sync(bm.get_scheduler_status)
    backups = await anyio.to_thread.run_sync(bm.list_sqlite_backups)
    return {
        "workspace_id": ws_id,
        "backup_file": os.path.basename(path),
        "path": path,
        "integrity_ok": bool(integrity_ok),
        "scheduler": _to_json_safe(scheduler),
        "backups": _to_json_safe(backups),
    }


@app.post("/api/v1/system/backups/bundle")
async def create_system_backup_bundle(
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Crea un bundle atómico verificado (SHA-256 + integrity_check) de todas las bases SQLite activas."""
    ws_id = x_workspace_id.strip()
    if not ws_id:
        raise HTTPException(status_code=400, detail="X-Workspace-ID header is required")
    _authenticate_permission_token(authorization, "admin", container)
    if ws_id in _RESERVED_WORKSPACES or not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    bm = container.resolve("BackupManager")
    try:
        bundle = await anyio.to_thread.run_sync(bm.create_multi_db_bundle)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    backups = await anyio.to_thread.run_sync(bm.list_sqlite_backups)
    return {
        "workspace_id": ws_id,
        "bundle": _to_json_safe(bundle),
        "backups": _to_json_safe(backups),
    }


class BackupRestorePayload(BaseModel):
    bundle_id: str = Field(..., min_length=1, max_length=200)


@app.post("/api/v1/system/backups/restore")
async def restore_system_backup_bundle(
    payload: BackupRestorePayload,
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Restaura un bundle multi-DB verificado en vivo mediante `sqlite3.Connection.backup()` (requiere permiso 'admin')."""
    ws_id = x_workspace_id.strip()
    if not ws_id:
        raise HTTPException(status_code=400, detail="X-Workspace-ID header is required")
    if ws_id in _RESERVED_WORKSPACES:
        raise HTTPException(status_code=403, detail="Access denied: reserved workspace")

    identity = _authenticate_permission_token(authorization, "admin", container)
    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    bundle_id = payload.bundle_id.strip()
    if "/" in bundle_id or "\\" in bundle_id or ".." in bundle_id or not bundle_id.startswith("jarvis_bundle_"):
        raise HTTPException(status_code=400, detail="Invalid bundle_id")

    bm = container.resolve("BackupManager")
    backups_root = os.path.realpath(bm._resolve_backup_dir())
    bundle_path = os.path.realpath(os.path.join(backups_root, bundle_id))
    if os.path.commonpath([backups_root, bundle_path]) != backups_root or not os.path.isdir(bundle_path):
        raise HTTPException(status_code=404, detail="Backup bundle not found")

    try:
        report = await anyio.to_thread.run_sync(bm.restore_bundle, bundle_path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (sqlite3.Error, OSError, RuntimeError) as exc:
        _logger.error("Backup bundle restore failed for '%s': %s", bundle_id, exc)
        raise HTTPException(status_code=503, detail="Backup restore failed due to storage error") from exc

    admin_user_id = identity.user_id if identity is not None else "anonymous_admin"
    audit_details = {
        "action": "system_backup_restore",
        "bundle_id": bundle_id,
        "restored_count": int(report.get("restored_count", 0)) if isinstance(report, Mapping) else 0,
        "integrity_ok": bool(report.get("integrity_ok", False)) if isinstance(report, Mapping) else False,
        "admin_user_id": admin_user_id,
    }
    signed_audit = EventSigner.sign_event(
        event_type="SystemBackupRestored",
        user_id=admin_user_id,
        workspace_id=ws_id,
        details=audit_details,
    )
    audit_evt = SystemEvent(
        event_id=signed_audit.event_id,
        timestamp=signed_audit.timestamp,
        correlation_id=f"restore_{bundle_id}",
        causation_id=signed_audit.event_id,
        aggregate_id="backup_manager",
        aggregate_type="BackupManager",
        event_type=signed_audit.event_type,
        payload={
            **audit_details,
            "user_id": signed_audit.user_id,
            "integrity_hash": signed_audit.integrity_hash,
        },
        metadata={
            "source": "api",
            "user_id": admin_user_id,
            "integrity_hash": signed_audit.integrity_hash,
            "signature_alg": "HMAC-SHA256",
        },
        workspace_id=ws_id,
    )
    published_audit = False
    try:
        bus = container.resolve("SystemEventBus")
        bus.publish(audit_evt)
        published_audit = True
    except Exception as audit_exc:  # noqa: BLE001
        _logger.warning("Failed to publish signed backup restore audit event via EventBus: %s", audit_exc)

    if not published_audit:
        try:
            ev_store = container.resolve("EventStore")
            ev_store.append(audit_evt)
        except Exception as store_exc:  # noqa: BLE001
            _logger.warning("Failed to append signed backup restore audit event to EventStore: %s", store_exc)

    return {
        "workspace_id": ws_id,
        **_to_json_safe(report),
        "audit_event": {
            "event_id": signed_audit.event_id,
            "event_type": signed_audit.event_type,
            "user_id": signed_audit.user_id,
            "workspace_id": signed_audit.workspace_id,
            "details": audit_details,
            "integrity_hash": signed_audit.integrity_hash,
            "timestamp": signed_audit.timestamp,
        },
    }


def _run_deep_io_probe(component: str, probe_fn: Callable[[], dict]) -> dict:
    t0 = time.perf_counter()
    try:
        raw = probe_fn()
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        details = dict(raw) if isinstance(raw, dict) else {"result": str(raw)}
        probe_status = str(details.pop("status", "healthy")).strip().lower()
        if probe_status not in ("healthy", "degraded", "unhealthy"):
            probe_status = "healthy"
        return {
            "component": component,
            "status": probe_status,
            "latency_ms": latency_ms,
            "details": _to_json_safe(details),
        }
    except Exception as exc:  # noqa: BLE001
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "component": component,
            "status": "unhealthy",
            "latency_ms": latency_ms,
            "details": {"error": str(exc)},
        }


@app.get("/api/v1/system/health/deep")
async def get_deep_system_health(
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Ejecuta sondas reales no bloqueantes I/O sobre todos los subsistemas críticos 24/7."""
    ws_id = x_workspace_id.strip()
    _authenticate_http_request(authorization, ws_id, "read", container)
    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    def _probe_event_store() -> dict:
        store = container.resolve("EventStore")
        hit = store.check_correlation_exists("__health_probe__")
        return {"status": "healthy", "backend": type(store).__name__, "probe_hit": bool(hit)}

    def _probe_memory_engine() -> dict:
        mem = container.resolve("MemoryEngine")
        provider = getattr(mem, "_provider", None)
        if provider is None:
            return {"status": "degraded", "reason": "provider missing"}
        get_conn = getattr(provider, "_get_conn", None)
        if callable(get_conn):
            conn = get_conn()
            row = conn.execute("SELECT COUNT(*) FROM vector_memory").fetchone()
            return {"status": "healthy", "backend": type(provider).__name__, "vector_count": int(row[0]) if row else 0}
        retriever = getattr(mem, "_retriever", None)
        if retriever is not None and callable(getattr(retriever, "retrieve", None)):
            res = retriever.retrieve(MemoryQuery(workspace_id=ws_id, query_text="__health_probe__", limit=1))
            return {"status": "healthy", "backend": type(provider).__name__, "probe_hits": len(getattr(res, "items", ()) or ())}
        return {"status": "healthy", "backend": type(provider).__name__}

    def _probe_core_engine() -> dict:
        core = container.resolve("CoreEngine")
        state = getattr(core, "state", None)
        state_name = getattr(state, "name", "UNKNOWN")
        if state == CoreState.READY:
            st = "healthy"
        elif state == CoreState.SHUTDOWN:
            st = "unhealthy"
        else:
            st = "degraded"
        return {"status": st, "core_state": state_name}

    def _probe_event_bus() -> dict:
        bus = container.resolve("SystemEventBus")
        running = bool(getattr(bus, "is_running", False))
        return {"status": "healthy" if running else "degraded", "is_running": running}

    def _probe_model_router() -> dict:
        router = container.resolve("ModelRouter")
        raw_adapters = getattr(router, "adapters", None)
        if isinstance(raw_adapters, (list, tuple)):
            names = [str(getattr(a, "provider_name", type(a).__name__)) for a in raw_adapters]
        elif hasattr(router, "provider_name"):
            names = [str(getattr(router, "provider_name"))]
        else:
            names = []
        return {"status": "healthy" if names else "degraded", "adapters": names, "adapter_count": len(names)}

    def _probe_mcp_registry() -> dict:
        reg = container.resolve("MCPRegistry")
        list_srv = getattr(reg, "list_servers", None)
        list_tools = getattr(reg, "list_tools", None)
        servers = [str(s) for s in list_srv()] if callable(list_srv) else []
        tools = list(list_tools()) if callable(list_tools) else []
        return {"status": "healthy", "servers": servers, "server_count": len(servers), "tool_count": len(tools)}

    def _probe_backup_manager() -> dict:
        bm = container.resolve("BackupManager")
        sched = bm.get_scheduler_status()
        return {"status": "healthy", **sched}

    def _probe_proactive_monitor() -> dict:
        mon = container.resolve("ProactiveOmnichannelMonitor")
        st = mon.get_status()
        return {"status": "healthy", **st}

    def _run_all_probes() -> list:
        specs = (
            ("EventStore", _probe_event_store),
            ("MemoryEngine", _probe_memory_engine),
            ("CoreEngine", _probe_core_engine),
            ("SystemEventBus", _probe_event_bus),
            ("ModelRouter", _probe_model_router),
            ("MCPRegistry", _probe_mcp_registry),
            ("BackupManager", _probe_backup_manager),
            ("ProactiveOmnichannelMonitor", _probe_proactive_monitor),
        )
        return [_run_deep_io_probe(name, fn) for name, fn in specs]

    probes = await anyio.to_thread.run_sync(_run_all_probes)
    overall = "healthy" if all(p["status"] == "healthy" for p in probes) else "degraded"
    return {
        "workspace_id": ws_id,
        "status": overall,
        "checked_at": time.time(),
        "probes": probes,
    }


class IntelligenceChatMessagePayload(BaseModel):
    role: str = Field(..., min_length=1, max_length=32)
    content: str = Field(..., min_length=1, max_length=32768)


class IntelligenceChatPayload(BaseModel):
    messages: list[IntelligenceChatMessagePayload] = Field(..., min_length=1, max_length=64)
    user_id: Optional[str] = Field(default=None, max_length=128)
    privacy_scope: str = Field(default="PRIVATE", max_length=32)
    model: Optional[str] = Field(default=None, max_length=128)
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    max_tokens: Optional[int] = Field(default=None, ge=1, le=32768)
    offline_mode: bool = Field(default=False)
    prefer_local: bool = Field(default=True)
    route_name: Optional[str] = Field(default=None, max_length=64)
    use_rag: bool = Field(default=False)
    rag_top_k: int = Field(default=4, ge=1, le=20)
    rag_query: Optional[str] = Field(default=None, max_length=2000)


def _resolve_intelligence_gateway_request(
    payload: IntelligenceChatPayload,
    x_workspace_id: str,
    x_user_id: Optional[str],
    authorization: Optional[str],
    container: Any,
) -> IntelligenceGatewayRequest:
    ws_id = x_workspace_id.strip()
    identity = _authenticate_http_request(authorization, ws_id, "execute", container)

    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    # Resolución fail-closed de user_id evitando suplantación entre sesiones
    header_uid = x_user_id.strip() if isinstance(x_user_id, str) and x_user_id.strip() else None
    body_uid = payload.user_id.strip() if isinstance(payload.user_id, str) and payload.user_id.strip() else None

    if header_uid and body_uid and header_uid != body_uid:
        raise HTTPException(status_code=403, detail="Cross-user mismatch between X-User-ID and payload user_id")

    resolved_uid = header_uid or body_uid or (identity.user_id if identity is not None else "")
    if identity is not None and resolved_uid != identity.user_id:
        raise HTTPException(status_code=403, detail="Cross-user access denied for authenticated token")

    return IntelligenceGatewayRequest(
        workspace_id=ws_id,
        user_id=resolved_uid,
        messages=tuple(ChatCompletionMessage(role=m.role, content=m.content) for m in payload.messages),
        privacy_scope=payload.privacy_scope,
        model=payload.model,
        temperature=payload.temperature,
        max_tokens=payload.max_tokens,
        offline_mode=payload.offline_mode,
        prefer_local=payload.prefer_local,
        route_name=payload.route_name,
        use_rag=payload.use_rag,
        rag_top_k=payload.rag_top_k,
        rag_query=payload.rag_query,
    )


@app.get("/v1/intelligence/health")
def intelligence_health(
    gateway: IntelligenceGateway = Depends(get_intelligence_gateway),
):
    st = gateway.health()
    return {
        "status": st.status,
        "local_provider_configured": st.local_provider_configured,
        "local_provider_loopback_valid": st.local_provider_loopback_valid,
        "remote_provider_configured": st.remote_provider_configured,
        "offline_mode": st.offline_mode,
        "local_only_guard_active": st.local_only_guard_active,
        "checked_at": st.checked_at,
    }


@app.post("/v1/intelligence/chat")
def intelligence_chat(
    payload: IntelligenceChatPayload,
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    x_user_id: Optional[str] = Header(None, alias="X-User-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
    gateway: IntelligenceGateway = Depends(get_intelligence_gateway),
):
    req = _resolve_intelligence_gateway_request(
        payload=payload,
        x_workspace_id=x_workspace_id,
        x_user_id=x_user_id,
        authorization=authorization,
        container=container,
    )
    try:
        resp = gateway.chat(req)
    except GatewayRoutingViolationError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LocalModelUnavailableError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "state": "BLOCKED",
                "reason_code": exc.reason_code,
                "detail": str(exc),
            },
        ) from exc
    except LocalRuntimeContractError as exc:
        raise HTTPException(
            status_code=502,
            detail={
                "state": "FAIL",
                "reason_code": exc.reason_code,
                "detail": str(exc),
            },
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        _logger.error("Intelligence chat failed: %s", exc)
        raise HTTPException(status_code=502, detail="Intelligence provider error") from exc

    return {
        "request_id": resp.request_id,
        "workspace_id": resp.workspace_id,
        "user_id": resp.user_id,
        "provider_used": resp.provider_used,
        "model": resp.model,
        "content": resp.content,
        "privacy_scope": resp.privacy_scope,
        "usage": {
            "prompt_tokens": resp.prompt_tokens,
            "completion_tokens": resp.completion_tokens,
            "total_tokens": resp.total_tokens,
        },
        "latency_ms": resp.latency_ms,
        "ttft_ms": resp.ttft_ms,
        "tokens_per_s": resp.tokens_per_s,
        "routed_local": resp.routed_local,
        "degraded_model": resp.degraded_model,
        "availability_state": resp.availability_state,
        "route_name": resp.route_name,
        "rag_source_ids": list(resp.rag_source_ids),
        "rag_injection_alerts": list(resp.rag_injection_alerts),
        "verified_fact_sources": list(resp.verified_fact_sources),
        "rejected_fact_sources": list(resp.rejected_fact_sources),
    }


@app.post("/v1/intelligence/chat/stream")
async def intelligence_chat_stream(
    http_request: Request,
    payload: IntelligenceChatPayload,
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    x_user_id: Optional[str] = Header(None, alias="X-User-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
    gateway: IntelligenceGateway = Depends(get_intelligence_gateway),
):
    """Streaming SSE extremo a extremo (ADR-024 / G12) con cancelación y backpressure acotado."""
    req = _resolve_intelligence_gateway_request(
        payload=payload,
        x_workspace_id=x_workspace_id,
        x_user_id=x_user_id,
        authorization=authorization,
        container=container,
    )

    cancel_event = threading.Event()
    try:
        event_iter = gateway.stream_chat(req, cancel_event=cancel_event)
    except GatewayRoutingViolationError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LocalModelUnavailableError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "state": "BLOCKED",
                "reason_code": exc.reason_code,
                "detail": str(exc),
            },
        ) from exc
    except LocalRuntimeContractError as exc:
        raise HTTPException(
            status_code=502,
            detail={
                "state": "FAIL",
                "reason_code": exc.reason_code,
                "detail": str(exc),
            },
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        _logger.error("Intelligence chat failed: %s", exc)
        raise HTTPException(status_code=502, detail="Intelligence provider error") from exc

    _sentinel = object()

    def _pull_next() -> Any:
        try:
            return next(event_iter)
        except StopIteration:
            return _sentinel

    def _close_stream() -> None:
        cancel_event.set()
        close_fn = getattr(event_iter, "close", None)
        if callable(close_fn):
            try:
                close_fn()
            except Exception as _exc:  # noqa: BLE001
                _logger.debug("Suppressed non-fatal exception: %s", _exc)

    async def _sse_generator():
        try:
            while True:
                if await http_request.is_disconnected():
                    cancel_event.set()
                    break
                item = await anyio.to_thread.run_sync(_pull_next)
                if item is _sentinel:
                    break
                if await http_request.is_disconnected():
                    cancel_event.set()
                    break
                yield item.to_sse()
        except Exception as exc:  # noqa: BLE001
            _logger.error("Unexpected SSE stream error in /v1/intelligence/chat/stream: %s", exc)
            cancel_event.set()
            try:
                disconnected = await http_request.is_disconnected()
            except Exception as _disc_exc:  # noqa: BLE001
                _logger.debug("Disconnect check failed during SSE error emit: %s", _disc_exc)
                disconnected = False
            if not disconnected:
                err_payload = json.dumps(
                    {
                        "reason_code": "SSE_STREAM_INTERNAL_ERROR",
                        "detail": "Intelligence stream interrupted due to provider error",
                    },
                    ensure_ascii=False,
                )
                yield f"event: error\ndata: {err_payload}\n\n"
        finally:
            await anyio.to_thread.run_sync(_close_stream)

    return StreamingResponse(
        _sse_generator(),
        media_type="text/event-stream",
        headers={"X-Accel-Buffering": "no"},
    )


class SyncPairChallengePayload(BaseModel):
    ttl_seconds: float = Field(default=300.0, gt=0.0, le=900.0)


class SyncPairConfirmPayload(BaseModel):
    token_id: str = Field(..., min_length=1, max_length=128)
    peer_device_id: str = Field(..., min_length=1, max_length=128)
    peer_user_id: Optional[str] = Field(default=None, max_length=128)
    peer_ed25519_public_key_b64: str = Field(..., min_length=1, max_length=512)
    peer_x25519_public_key_b64: str = Field(..., min_length=1, max_length=512)
    human_confirmed_sas: str = Field(..., min_length=1, max_length=64)


class SyncPushPayload(BaseModel):
    envelope: dict[str, Any]
    crl: Optional[dict[str, Any]] = None


class SyncCrlPayload(BaseModel):
    crl: dict[str, Any]


def _authorize_sync_scope(
    *,
    x_workspace_id: str,
    x_user_id: Optional[str],
    authorization: Optional[str],
    permission: str,
    container: Any,
    body_user_id: Optional[str] = None,
) -> tuple[str, str, SyncNodeEndpoint]:
    ws_id = x_workspace_id.strip()
    identity = _authenticate_http_request(authorization, ws_id, permission, container)

    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    header_uid = x_user_id.strip() if isinstance(x_user_id, str) and x_user_id.strip() else None
    payload_uid = body_user_id.strip() if isinstance(body_user_id, str) and body_user_id.strip() else None

    if header_uid and payload_uid and header_uid != payload_uid:
        raise HTTPException(status_code=403, detail="Cross-user mismatch between X-User-ID and payload user_id")

    resolved_uid = header_uid or payload_uid or (identity.user_id if identity is not None else "")
    if not resolved_uid:
        raise HTTPException(status_code=403, detail="X-User-ID or authenticated user identity is required")
    if identity is not None and resolved_uid != identity.user_id:
        raise HTTPException(status_code=403, detail="Cross-user access denied for authenticated token")

    endpoint = get_sync_endpoint(ws_id)
    if endpoint.workspace_id != ws_id:
        raise HTTPException(status_code=403, detail="Cross-workspace sync access denied")
    return ws_id, resolved_uid, endpoint


@app.get("/v1/sync/status")
def sync_status(
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    x_user_id: Optional[str] = Header(None, alias="X-User-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Consulta el estado operativo del endpoint E2EE Sync sin exponer claves privadas (ADR-025)."""
    ws_id, uid, endpoint = _authorize_sync_scope(
        x_workspace_id=x_workspace_id,
        x_user_id=x_user_id,
        authorization=authorization,
        permission="read",
        container=container,
    )
    km = endpoint.key_manager
    trusted_count = len(getattr(km, "_trusted_peers", {}) or {})
    revoked_count = len(getattr(km, "_revoked_devices", set()) or set())
    pending_outbox = 0
    if hasattr(endpoint, "outbox_store") and endpoint.outbox_store is not None:
        try:
            pending_outbox = len(endpoint.outbox_store.list_pending())
        except Exception as _exc:  # noqa: BLE001
            _logger.debug("Unable to read sync outbox count: %s", _exc)
    return {
        "status": "READY",
        "workspace_id": ws_id,
        "user_id": uid,
        "device_id": getattr(km, "device_id", ""),
        "trusted_peers_count": trusted_count,
        "revoked_devices_count": revoked_count,
        "pending_outbox_count": pending_outbox,
    }


@app.post("/v1/sync/pair/challenge")
def sync_pair_challenge(
    payload: SyncPairChallengePayload,
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    x_user_id: Optional[str] = Header(None, alias="X-User-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Emite un EnrollmentToken efímero (TTL <= 300s, single-use) para vinculación SAS (ADR-025)."""
    ws_id, _uid, endpoint = _authorize_sync_scope(
        x_workspace_id=x_workspace_id,
        x_user_id=x_user_id,
        authorization=authorization,
        permission="execute",
        container=container,
    )
    try:
        challenge = endpoint.pairing.create_challenge(ttl_seconds=payload.ttl_seconds)
    except (DeviceKeySecurityError, SyncSecurityError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return {
        "workspace_id": ws_id,
        "coordinator_device_id": challenge.coordinator_device_id,
        "created_at_utc": challenge.created_at_utc,
        "token": serialize_enrollment_token(challenge.token),
    }


@app.post("/v1/sync/pair/confirm")
def sync_pair_confirm(
    payload: SyncPairConfirmPayload,
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    x_user_id: Optional[str] = Header(None, alias="X-User-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Confirma SAS verificado por humano, inscribe dispositivo y retorna WrappedEpochKey (ADR-025)."""
    import base64 as _b64

    _ws_id, uid, endpoint = _authorize_sync_scope(
        x_workspace_id=x_workspace_id,
        x_user_id=x_user_id,
        authorization=authorization,
        permission="execute",
        container=container,
        body_user_id=payload.peer_user_id,
    )
    try:
        ed_pub = _b64.b64decode(payload.peer_ed25519_public_key_b64.encode("ascii"))
        x_pub = _b64.b64decode(payload.peer_x25519_public_key_b64.encode("ascii"))
        receipt = endpoint.pairing.confirm_pairing(
            token_id=payload.token_id,
            peer_device_id=payload.peer_device_id,
            peer_user_id=uid,
            peer_ed25519_public_key=ed_pub,
            peer_x25519_public_key=x_pub,
            human_confirmed_sas=payload.human_confirmed_sas,
        )
    except (DeviceKeySecurityError, SyncSecurityError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "workspace_id": receipt.registration.workspace_id,
        "device_id": receipt.registration.device_id,
        "user_id": receipt.registration.user_id,
        "sas_code": receipt.sas_code,
        "sas_verified": receipt.sas_verified,
        "epoch": receipt.epoch,
        "wrapped_epoch_key": serialize_wrapped_epoch_key(receipt.wrapped_epoch_key),
    }


@app.post("/v1/sync/push")
def sync_push(
    payload: SyncPushPayload,
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    x_user_id: Optional[str] = Header(None, alias="X-User-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Recibe y verifica un SyncEnvelopeBatch cifrado E2EE (fail-closed 403 ante tampering/replay/CRL)."""
    ws_id, _uid, endpoint = _authorize_sync_scope(
        x_workspace_id=x_workspace_id,
        x_user_id=x_user_id,
        authorization=authorization,
        permission="execute",
        container=container,
    )
    try:
        envelope = deserialize_envelope(payload.envelope)
        if envelope.workspace_id != ws_id:
            raise SyncSecurityError("Cross-workspace SyncEnvelopeBatch rechazado.")
        crl = deserialize_crl(payload.crl) if payload.crl is not None else None
        res, _ = endpoint.accept_envelope(
            envelope,
            channel=SyncChannelKind.PRIVATE_HTTP,
            crl=crl,
        )
    except (DeviceKeySecurityError, SyncSecurityError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "accepted": res.accepted,
        "batch_id": res.batch_id,
        "workspace_id": res.workspace_id,
        "sender_device_id": res.sender_device_id,
        "epoch": res.epoch,
        "seq_end": res.seq_end,
        "records_applied": res.records_applied,
        "tombstones_applied": res.tombstones_applied,
        "channel": res.channel.value,
        "detail": res.detail,
    }


@app.get("/v1/sync/pull")
def sync_pull(
    peer_device_id: str = Query(..., min_length=1, max_length=128),
    after_seq: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=500),
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    x_user_id: Optional[str] = Header(None, alias="X-User-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Entrega sobres E2EE paginados por cursor `(peer_device_id, after_seq)` junto con `SignedCRL`."""
    _ws_id, uid, endpoint = _authorize_sync_scope(
        x_workspace_id=x_workspace_id,
        x_user_id=x_user_id,
        authorization=authorization,
        permission="read",
        container=container,
    )
    try:
        page = endpoint.get_pull_page(
            peer_device_id=peer_device_id,
            after_seq=after_seq,
            limit=limit,
            requester_user_id=uid,
        )
    except (DeviceKeySecurityError, SyncSecurityError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    return {
        "workspace_id": page.workspace_id,
        "peer_device_id": page.peer_device_id,
        "after_seq": page.after_seq,
        "next_seq": page.next_seq,
        "has_more": page.has_more,
        "envelopes": [serialize_envelope(env) for env in page.envelopes],
        "latest_crl": serialize_crl(page.latest_crl) if page.latest_crl is not None else None,
    }


@app.post("/v1/sync/crl")
def sync_crl(
    payload: SyncCrlPayload,
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    x_user_id: Optional[str] = Header(None, alias="X-User-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Recibe, verifica firma Ed25519 y aplica una `SignedCRL` de revocación de dispositivos."""
    ws_id, _uid, endpoint = _authorize_sync_scope(
        x_workspace_id=x_workspace_id,
        x_user_id=x_user_id,
        authorization=authorization,
        permission="execute",
        container=container,
    )
    try:
        crl = deserialize_crl(payload.crl)
        if crl.workspace_id != ws_id:
            raise DeviceKeySecurityError("Cross-workspace SignedCRL rechazada.")
        endpoint.accept_crl(crl)
    except (DeviceKeySecurityError, SyncSecurityError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    return {
        "accepted": True,
        "workspace_id": crl.workspace_id,
        "epoch": crl.epoch,
        "revoked_device_ids": list(crl.revoked_device_ids),
    }


class CockpitApprovalResolvePayload(BaseModel):
    approved: bool
    reason: Optional[str] = Field(default="", max_length=1000)
    user_id: Optional[str] = Field(default=None, max_length=128)


def _authorize_cockpit_request(
    *,
    x_workspace_id: str,
    x_user_id: Optional[str],
    authorization: Optional[str],
    required_permission: str,
    container: Any,
    rate_bucket: str,
    body_user_id: Optional[str] = None,
) -> tuple[str, str, str]:
    """Valida fail-closed ADR-012 (Bearer + RBAC + workspace + anti-suplantación user_id + RateLimiter)."""
    ws_id = x_workspace_id.strip()
    identity = _authenticate_http_request(authorization, ws_id, required_permission, container)

    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    # RateLimiter fail-closed por workspace y grupo de endpoint
    rate_limiter = get_rate_limiter()
    try:
        rate_limiter.acquire(f"cockpit:{rate_bucket}:{ws_id}")
    except Exception as exc:
        if isinstance(exc, RateLimiterExceededException) or type(exc).__name__ == "RateLimiterExceededException":
            raise HTTPException(status_code=429, detail=f"Rate limit exceeded for workspace '{ws_id}'") from exc
        raise

    header_uid = x_user_id.strip() if isinstance(x_user_id, str) and x_user_id.strip() else None
    payload_uid = body_user_id.strip() if isinstance(body_user_id, str) and body_user_id.strip() else None

    if header_uid and payload_uid and header_uid != payload_uid:
        raise HTTPException(status_code=403, detail="Cross-user mismatch between X-User-ID and payload user_id")

    resolved_uid = header_uid or payload_uid or (identity.user_id if identity is not None else "")
    if not resolved_uid:
        raise HTTPException(status_code=403, detail="X-User-ID or authenticated user identity is required")
    if identity is not None and resolved_uid != identity.user_id:
        raise HTTPException(status_code=403, detail="Cross-user access denied for authenticated token")

    actor_label = identity.username if identity is not None else resolved_uid
    return ws_id, resolved_uid, actor_label


@app.get("/v1/intelligence/budget")
def intelligence_budget(
    mission_id: Optional[str] = Query(default=None, max_length=128),
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    x_user_id: Optional[str] = Header(None, alias="X-User-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
    cockpit: CockpitTelemetryService = Depends(get_cockpit_service),
):
    """Consulta `BudgetSnapshot` por misión activa aislada por `(workspace_id, user_id)` (ADR-026)."""
    ws_id, uid, _actor = _authorize_cockpit_request(
        x_workspace_id=x_workspace_id,
        x_user_id=x_user_id,
        authorization=authorization,
        required_permission="read",
        container=container,
        rate_bucket="budget",
    )
    items = cockpit.list_budgets(workspace_id=ws_id, user_id=uid, mission_id=mission_id)
    return {
        "workspace_id": ws_id,
        "user_id": uid,
        "budgets": [
            {
                "mission_id": b.mission_id,
                "tokens": {
                    "max": b.max_tokens,
                    "committed": b.committed_tokens,
                    "reserved": b.reserved_tokens,
                    "remaining": b.remaining_tokens,
                },
                "cost_usd": {
                    "max": b.max_cost_usd,
                    "committed": b.committed_cost_usd,
                    "reserved": b.reserved_cost_usd,
                    "remaining": b.remaining_cost_usd,
                },
                "steps": {
                    "max": b.max_steps,
                    "committed": b.committed_steps,
                    "reserved": b.reserved_steps,
                    "remaining": b.remaining_steps,
                },
                "wall_time_s": {
                    "max": b.max_wall_time_s,
                    "elapsed": b.elapsed_wall_time_s,
                    "remaining": b.remaining_wall_time_s,
                },
                "active_reservations": b.active_reservations,
                "aborted_branches": list(b.aborted_branches),
                "exhausted": b.exhausted,
                "captured_at": b.captured_at,
            }
            for b in items
        ],
    }


@app.get("/v1/intelligence/approvals")
def intelligence_list_approvals(
    include_resolved: bool = Query(default=True),
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    x_user_id: Optional[str] = Header(None, alias="X-User-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
    cockpit: CockpitTelemetryService = Depends(get_cockpit_service),
):
    """Lista aprobaciones humanas ADR-002 y su historial de auditoría para `(workspace_id, user_id)`."""
    ws_id, uid, _actor = _authorize_cockpit_request(
        x_workspace_id=x_workspace_id,
        x_user_id=x_user_id,
        authorization=authorization,
        required_permission="read",
        container=container,
        rate_bucket="approvals_read",
    )
    entries, audits = cockpit.list_approvals(
        workspace_id=ws_id,
        user_id=uid,
        include_resolved=include_resolved,
    )
    return {
        "workspace_id": ws_id,
        "user_id": uid,
        "approvals": [
            {
                "action_id": e.action_id,
                "workspace_id": e.workspace_id,
                "user_id": e.user_id,
                "action_type": e.action_type,
                "description": e.description,
                "step_idempotency_key": e.step_idempotency_key,
                "created_at": e.created_at,
                "expires_at": e.expires_at,
                "status": e.status.value,
            }
            for e in entries
        ],
        "audit_log": [
            {
                "audit_id": a.audit_id,
                "action_id": a.action_id,
                "workspace_id": a.workspace_id,
                "user_id": a.user_id,
                "approved_by": a.approved_by,
                "decision": a.decision.value,
                "reason": a.reason,
                "idempotency_key": a.idempotency_key,
                "execution_outcome": a.execution_outcome,
                "decided_at": a.decided_at,
            }
            for a in audits
        ],
    }


@app.post("/v1/intelligence/approvals/{action_id}/resolve")
def intelligence_resolve_approval(
    action_id: str,
    payload: CockpitApprovalResolvePayload,
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    x_user_id: Optional[str] = Header(None, alias="X-User-ID"),
    x_idempotency_key: Optional[str] = Header(None, alias="X-Idempotency-Key"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
    cockpit: CockpitTelemetryService = Depends(get_cockpit_service),
):
    """Resuelve aprobación humana ADR-002 exigiendo RBAC `approve`, `X-Idempotency-Key` y alcance exacto."""
    ws_id, uid, actor_label = _authorize_cockpit_request(
        x_workspace_id=x_workspace_id,
        x_user_id=x_user_id,
        authorization=authorization,
        required_permission="approve",
        container=container,
        rate_bucket="approvals_resolve",
        body_user_id=payload.user_id,
    )
    if not x_idempotency_key or not x_idempotency_key.strip():
        raise HTTPException(
            status_code=400,
            detail="X-Idempotency-Key header is required for ADR-002 approval resolution",
        )

    try:
        audit = cockpit.resolve_approval(
            action_id=action_id,
            workspace_id=ws_id,
            user_id=uid,
            approved_by=actor_label,
            approved=payload.approved,
            idempotency_key=x_idempotency_key.strip(),
            reason=payload.reason or "",
        )
    except CockpitSecurityError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ApprovalNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ApprovalConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "audit_id": audit.audit_id,
        "action_id": audit.action_id,
        "workspace_id": audit.workspace_id,
        "user_id": audit.user_id,
        "approved_by": audit.approved_by,
        "decision": audit.decision.value,
        "reason": audit.reason,
        "idempotency_key": audit.idempotency_key,
        "execution_outcome": audit.execution_outcome,
        "decided_at": audit.decided_at,
        "deduplicated": audit.deduplicated,
    }


@app.get("/v1/intelligence/deletions")
def intelligence_list_deletions(
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    x_user_id: Optional[str] = Header(None, alias="X-User-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
    cockpit: CockpitTelemetryService = Depends(get_cockpit_service),
):
    """Lista auditoría de borrado físico (`DeletionVerificationReport`) con RBAC `audit` y 0 contenido/PII."""
    ws_id, uid, _actor = _authorize_cockpit_request(
        x_workspace_id=x_workspace_id,
        x_user_id=x_user_id,
        authorization=authorization,
        required_permission="audit",
        container=container,
        rate_bucket="deletions_audit",
    )
    entries = cockpit.list_deletion_reports(workspace_id=ws_id, user_id=uid)
    return {
        "workspace_id": ws_id,
        "user_id": uid,
        "deletions": [
            {
                "audit_id": d.audit_id,
                "memory_id": d.memory_id,
                "workspace_id": d.workspace_id,
                "dek_rotated_or_destroyed": d.dek_rotated_or_destroyed,
                "secure_delete_enabled": d.secure_delete_enabled,
                "fts5_purged": d.fts5_purged,
                "wal_checkpoint_truncated": d.wal_checkpoint_truncated,
                "tombstone_emitted": d.tombstone_emitted,
                "tombstone_epoch": d.tombstone_epoch,
                "deleted_at": d.deleted_at,
                "verified_clean": d.verified_clean,
                "recorded_at": d.recorded_at,
            }
            for d in entries
        ],
    }


class RAGDocumentIngestPayload(BaseModel):
    relative_path: str = Field(..., min_length=1, max_length=512)
    doc_format: str = Field(default="markdown", max_length=32)
    content: Optional[str] = Field(default=None)
    content_base64: Optional[str] = Field(default=None)
    privacy_classification: str = Field(default="PRIVATE", max_length=32)
    dek_epoch: int = Field(default=1, ge=1)
    user_id: Optional[str] = Field(default=None, max_length=128)


@app.post("/v1/intelligence/documents", status_code=201)
def intelligence_ingest_document(
    payload: RAGDocumentIngestPayload,
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    x_user_id: Optional[str] = Header(None, alias="X-User-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
    rag_store: LocalRAGStore = Depends(get_rag_store),
):
    """Ingesta determinista de Markdown, código o PDF aislada por `(workspace_id, user_id)` (ADR-029)."""
    import base64 as _b64

    ws_id, uid, _actor = _authorize_cockpit_request(
        x_workspace_id=x_workspace_id,
        x_user_id=x_user_id,
        authorization=authorization,
        required_permission="execute",
        container=container,
        rate_bucket="rag_ingest",
        body_user_id=payload.user_id,
    )

    try:
        doc_fmt = DocumentFormat(payload.doc_format.strip().lower())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Unsupported doc_format: {payload.doc_format}") from exc

    try:
        privacy = PrivacyClassification(payload.privacy_classification.strip().upper())
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported privacy_classification: {payload.privacy_classification}",
        ) from exc

    raw_payload: Any
    if payload.content_base64 is not None:
        try:
            raw_payload = _b64.b64decode(payload.content_base64.encode("ascii"))
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=400, detail="Invalid base64 in content_base64") from exc
    elif payload.content is not None:
        if doc_fmt == DocumentFormat.PDF:
            try:
                raw_payload = payload.content.encode("latin-1")
            except UnicodeEncodeError as exc:
                raise HTTPException(
                    status_code=400,
                    detail="PDF content must be latin-1 encodable or sent via content_base64",
                ) from exc
        else:
            raw_payload = payload.content
    else:
        raise HTTPException(status_code=400, detail="Either content or content_base64 is required")

    try:
        ingested = rag_store.ingest_document(
            workspace_id=ws_id,
            user_id=uid,
            relative_path=payload.relative_path,
            content=raw_payload,
            doc_format=doc_fmt,
            privacy_classification=privacy,
            dek_epoch=payload.dek_epoch,
        )
    except UnextractableDocumentError as exc:
        raise HTTPException(
            status_code=422,
            detail={"reason_code": exc.reason_code, "detail": str(exc)},
        ) from exc
    except RAGScopeViolationError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except sqlite3.IntegrityError as exc:
        _logger.warning("RAG document integrity conflict in workspace '%s': %s", ws_id, exc)
        raise HTTPException(status_code=409, detail="Document storage conflict") from exc
    except (RuntimeError, httpx.HTTPError, sqlite3.OperationalError) as exc:
        _logger.error("RAG document ingestion failed in workspace '%s': %s", ws_id, exc)
        raise HTTPException(
            status_code=503,
            detail={
                "state": "BLOCKED",
                "reason_code": "EMBEDDING_OR_STORAGE_UNAVAILABLE",
                "detail": "Embedding or RAG storage provider unavailable",
            },
        ) from exc

    return {
        "document_id": ingested.document_id,
        "workspace_id": ingested.workspace_id,
        "user_id": ingested.user_id,
        "relative_path": ingested.relative_path,
        "doc_format": ingested.doc_format.value,
        "doc_sha256": ingested.doc_sha256,
        "chunker_version": ingested.chunker_version,
        "privacy_classification": ingested.privacy_classification.value,
        "chunk_count": ingested.chunk_count,
        "source_ids": list(ingested.source_ids),
        "injection_alerts": list(ingested.injection_alerts),
        "created_at": ingested.created_at,
    }


@app.get("/v1/intelligence/sources/{source_id:path}")
def intelligence_resolve_source(
    source_id: str,
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    x_user_id: Optional[str] = Header(None, alias="X-User-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
    rag_store: LocalRAGStore = Depends(get_rag_store),
):
    """Resolución verificable de `source_id` para `EpistemicInspector` (retorna 404 si no existe/borrado/otro alcance)."""
    ws_id, uid, _actor = _authorize_cockpit_request(
        x_workspace_id=x_workspace_id,
        x_user_id=x_user_id,
        authorization=authorization,
        required_permission="read",
        container=container,
        rate_bucket="rag_sources",
    )

    ver = rag_store.verify_source_citation(source_id, ws_id, uid)
    if not ver.valid:
        raise HTTPException(
            status_code=404,
            detail={
                "valid": False,
                "source_id": ver.source_id,
                "reason": ver.reason,
            },
        )

    return {
        "valid": True,
        "source_id": ver.source_id,
        "workspace_id": ver.workspace_id,
        "user_id": ver.user_id,
        "document_id": ver.document_id,
        "relative_path": ver.relative_path,
        "chunk_sha256": ver.chunk_sha256,
        "line_start": ver.line_start,
        "line_end": ver.line_end,
        "page_start": ver.page_start,
        "page_end": ver.page_end,
        "excerpt": ver.excerpt,
        "reason": ver.reason,
    }


@app.delete("/v1/intelligence/documents/{document_id}")
def intelligence_delete_document(
    document_id: str,
    epoch: Optional[int] = Query(default=None, ge=1),
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    x_user_id: Optional[str] = Header(None, alias="X-User-ID"),
    x_idempotency_key: Optional[str] = Header(None, alias="X-Idempotency-Key"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
    rag_store: LocalRAGStore = Depends(get_rag_store),
    cockpit: CockpitTelemetryService = Depends(get_cockpit_service),
):
    """Borrado físico verificable ADR-016 exigiendo RBAC `approve`, `X-Idempotency-Key` y auditoría Cockpit."""
    ws_id, uid, _actor = _authorize_cockpit_request(
        x_workspace_id=x_workspace_id,
        x_user_id=x_user_id,
        authorization=authorization,
        required_permission="approve",
        container=container,
        rate_bucket="rag_delete",
    )

    if not x_idempotency_key or not x_idempotency_key.strip():
        raise HTTPException(
            status_code=400,
            detail="X-Idempotency-Key header is required for ADR-016 document deletion",
        )
    idem_key = x_idempotency_key.strip()
    idem_scope = (ws_id, uid, idem_key)

    with _rag_delete_lock:
        existing = _rag_delete_idempotency.get(idem_scope)
        if existing is not None:
            prev_doc_id, prev_response = existing
            if prev_doc_id != document_id:
                raise HTTPException(
                    status_code=409,
                    detail="X-Idempotency-Key already used for a different document_id",
                )
            return {**prev_response, "deduplicated": True}

    try:
        report = rag_store.hard_delete_document(
            workspace_id=ws_id,
            user_id=uid,
            document_id=document_id,
            epoch=epoch,
        )
    except RAGScopeViolationError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    audit = cockpit.record_deletion_report(report=report, user_id=uid)
    response_body = {
        "audit_id": audit.audit_id,
        "document_id": report.memory_id,
        "workspace_id": report.workspace_id,
        "dek_rotated_or_destroyed": report.dek_rotated_or_destroyed,
        "secure_delete_enabled": report.secure_delete_enabled,
        "fts5_purged": report.fts5_purged,
        "wal_checkpoint_truncated": report.wal_checkpoint_truncated,
        "tombstone_emitted": report.tombstone_emitted,
        "tombstone_epoch": report.tombstone_epoch,
        "deleted_at": report.deleted_at,
        "verified_clean": report.verified_clean,
        "deduplicated": False,
    }
    with _rag_delete_lock:
        _rag_delete_idempotency[idem_scope] = (document_id, response_body)
        _rag_delete_idempotency.move_to_end(idem_scope)
        while len(_rag_delete_idempotency) > _RAG_DELETE_IDEMPOTENCY_MAX:
            _rag_delete_idempotency.popitem(last=False)
    return response_body


@app.get("/v1/intelligence/tools/traces")
def intelligence_list_tool_traces(
    mission_id: Optional[str] = Query(default=None, max_length=128),
    limit: int = Query(default=100, ge=1, le=500),
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    x_user_id: Optional[str] = Header(None, alias="X-User-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
    cockpit: CockpitTelemetryService = Depends(get_cockpit_service),
):
    """Lista trazas `ToolExecutionTrace` sanitizadas aisladas por `(workspace_id, user_id)` (ADR-031 / ADR-012)."""
    ws_id, uid, _actor = _authorize_cockpit_request(
        x_workspace_id=x_workspace_id,
        x_user_id=x_user_id,
        authorization=authorization,
        required_permission="read",
        container=container,
        rate_bucket="tools_traces",
    )
    traces = cockpit.list_tool_traces(
        workspace_id=ws_id,
        user_id=uid,
        mission_id=mission_id,
        limit=limit,
    )
    return {
        "workspace_id": ws_id,
        "user_id": uid,
        "traces": [
            {
                "tool_call_id": t.tool_call_id,
                "mission_id": t.mission_id,
                "worker_id": t.worker_id,
                "tool_name": t.tool_name,
                "effect_class": t.effect_class.value,
                "workspace_id": t.workspace_id,
                "user_id": t.user_id,
                "sanitized_args": dict(t.sanitized_args),
                "args_digest": t.args_digest,
                "sandbox_verdict": t.sandbox_verdict,
                "approval_request_id": t.approval_request_id,
                "exit_status": t.exit_status,
                "duration_ms": t.duration_ms,
                "budget_delta_tool_calls": t.budget_delta_tool_calls,
                "source_ids": list(t.source_ids),
                "recorded_at": t.recorded_at,
            }
            for t in traces
        ],
    }


class VoiceTurnPayload(BaseModel):
    pcm_base64: str = Field(..., min_length=1)
    sample_rate_hz: int = Field(default=16_000, ge=8_000, le=48_000)
    wake_hint: Optional[str] = Field(default=None, max_length=64)
    transcript_hint: Optional[str] = Field(default=None, max_length=2000)
    privacy_scope: str = Field(default="LOCAL_ONLY", max_length=32)
    route_name: str = Field(default="FAST_DIRECT", max_length=64)
    offline_mode: bool = Field(default=True)
    require_wake_word: bool = Field(default=True)
    push_to_talk: bool = Field(default=False)
    language: str = Field(default="es", max_length=16)
    user_id: Optional[str] = Field(default=None, max_length=128)


class VoiceBargeInPayload(BaseModel):
    turn_id: Optional[str] = Field(default=None, max_length=128)
    user_id: Optional[str] = Field(default=None, max_length=128)


@app.get("/v1/intelligence/voice/status")
def intelligence_voice_status(
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    x_user_id: Optional[str] = Header(None, alias="X-User-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
    voice_pipeline: LocalVoicePipeline = Depends(get_voice_pipeline),
):
    """Consulta disponibilidad real (PASS/FAIL/BLOCKED) y estado del pipeline local de voz (ADR-028)."""
    ws_id, uid, _actor = _authorize_cockpit_request(
        x_workspace_id=x_workspace_id,
        x_user_id=x_user_id,
        authorization=authorization,
        required_permission="read",
        container=container,
        rate_bucket="voice_status",
    )
    snap = voice_pipeline.status(workspace_id=ws_id, user_id=uid)
    return {
        "workspace_id": ws_id,
        "user_id": uid,
        "state": snap.state.value,
        "availability": snap.availability.value,
        "stt": {
            "status": snap.stt_report.status.value,
            "provider_name": snap.stt_report.provider_name,
            "reason_code": snap.stt_report.reason_code,
            "detail": snap.stt_report.detail,
            "binary_found": snap.stt_report.binary_found,
            "model_found": snap.stt_report.model_found,
        },
        "tts": {
            "status": snap.tts_report.status.value,
            "provider_name": snap.tts_report.provider_name,
            "reason_code": snap.tts_report.reason_code,
            "detail": snap.tts_report.detail,
            "binary_found": snap.tts_report.binary_found,
            "model_found": snap.tts_report.model_found,
        },
        "active_turn_id": snap.active_turn_id,
        "active_turns_count": snap.active_turns_count,
        "local_only_guard_active": snap.local_only_guard_active,
        "volatile_ram_buffer_bytes": snap.volatile_ram_buffer_bytes,
        "captured_at": snap.captured_at,
    }


@app.post("/v1/intelligence/voice/turn")
def intelligence_voice_turn(
    payload: VoiceTurnPayload,
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    x_user_id: Optional[str] = Header(None, alias="X-User-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
    gateway: IntelligenceGateway = Depends(get_intelligence_gateway),
    voice_pipeline: LocalVoicePipeline = Depends(get_voice_pipeline),
):
    """Ejecuta un turno de voz offline (ADR-028): mapea BLOCKED->503 y violaciones LOCAL_ONLY->403."""
    import base64 as _b64

    ws_id, uid, _actor = _authorize_cockpit_request(
        x_workspace_id=x_workspace_id,
        x_user_id=x_user_id,
        authorization=authorization,
        required_permission="execute",
        container=container,
        rate_bucket="voice_turn",
        body_user_id=payload.user_id,
    )
    try:
        pcm_bytes = _b64.b64decode(payload.pcm_base64.encode("ascii"))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="Invalid base64 in pcm_base64") from exc

    frame = PCMFrame(
        samples_bytes=pcm_bytes,
        sample_rate_hz=payload.sample_rate_hz,
        wake_hint=payload.wake_hint,
        transcript_hint=payload.transcript_hint,
    )
    try:
        telemetry = voice_pipeline.run_turn(
            workspace_id=ws_id,
            user_id=uid,
            pcm_frames=(frame,),
            gateway=gateway,
            privacy_scope=payload.privacy_scope,
            route_name=payload.route_name,
            offline_mode=payload.offline_mode,
            require_wake_word=payload.require_wake_word,
            push_to_talk=payload.push_to_talk,
            language=payload.language,
        )
    except VoiceUnavailableError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "state": "BLOCKED",
                "reason_code": exc.reason_code,
                "detail": str(exc),
            },
        ) from exc
    except LocalModelUnavailableError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "state": "BLOCKED",
                "reason_code": exc.reason_code,
                "detail": str(exc),
            },
        ) from exc
    except (VoicePrivacyViolationError, GatewayRoutingViolationError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LocalRuntimeContractError as exc:
        raise HTTPException(
            status_code=502,
            detail={
                "state": "FAIL",
                "reason_code": exc.reason_code,
                "detail": str(exc),
            },
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (RuntimeError, httpx.HTTPError) as exc:
        _logger.error("Intelligence voice turn failed due to provider error: %s", exc)
        raise HTTPException(status_code=502, detail="Intelligence provider error") from exc
    except Exception as exc:  # noqa: BLE001
        _logger.error("Intelligence voice turn failed unexpectedly: %s", exc)
        raise HTTPException(status_code=502, detail="Intelligence provider error") from exc

    return {
        "turn_id": telemetry.turn_id,
        "workspace_id": telemetry.workspace_id,
        "user_id": telemetry.user_id,
        "final_state": telemetry.final_state.value,
        "availability_status": telemetry.availability_status.value,
        "wake_word_detected": telemetry.wake_word_detected,
        "interrupted_by_barge_in": telemetry.interrupted_by_barge_in,
        "routed_local": telemetry.routed_local,
        "privacy_scope": telemetry.privacy_scope,
        "route_name": telemetry.route_name,
        "transcript": telemetry.transcript,
        "response_text": telemetry.response_text,
        "clauses_synthesized": telemetry.clauses_synthesized,
        "pcm_bytes_emitted": telemetry.pcm_bytes_emitted,
        "metrics": {
            "wake_to_listen_ms": telemetry.wake_to_listen_ms,
            "vad_endpoint_ms": telemetry.vad_endpoint_ms,
            "stt_latency_ms": telemetry.stt_latency_ms,
            "llm_ttft_ms": telemetry.llm_ttft_ms,
            "tts_first_audio_ms": telemetry.tts_first_audio_ms,
            "voice_e2e_first_audio_ms": telemetry.voice_e2e_first_audio_ms,
            "barge_in_stop_ms": telemetry.barge_in_stop_ms,
        },
        "reason_code": telemetry.reason_code,
    }


@app.post("/v1/intelligence/voice/barge-in")
def intelligence_voice_barge_in(
    payload: VoiceBargeInPayload,
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    x_user_id: Optional[str] = Header(None, alias="X-User-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
    voice_pipeline: LocalVoicePipeline = Depends(get_voice_pipeline),
):
    """Dispara cancelación inmediata por barge-in propagada al stream SSE activo (ADR-028)."""
    ws_id, uid, _actor = _authorize_cockpit_request(
        x_workspace_id=x_workspace_id,
        x_user_id=x_user_id,
        authorization=authorization,
        required_permission="execute",
        container=container,
        rate_bucket="voice_barge_in",
        body_user_id=payload.user_id,
    )
    cancelled, stop_ms = voice_pipeline.trigger_barge_in(
        turn_id=payload.turn_id,
        workspace_id=ws_id,
        user_id=uid,
    )
    return {
        "workspace_id": ws_id,
        "user_id": uid,
        "cancelled_turns": cancelled,
        "barge_in_stop_ms": stop_ms,
        "state": voice_pipeline.state.value,
    }
