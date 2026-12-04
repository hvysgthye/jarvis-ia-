import asyncio
from collections.abc import Mapping
from contextlib import asynccontextmanager
import logging
import os
import time
from typing import Any, Callable, Optional, Protocol, Set
import uuid
import anyio
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse
import httpx
from pydantic import BaseModel, Field, field_validator
from starlette import status

from jarvis.core.exceptions import CoreException
from jarvis.core.lifecycle import CoreState
from jarvis.events.contracts import SystemEvent
from jarvis.events.exceptions import SecurityPolicyException, WorkspaceAccessDeniedException
from jarvis.events.subscribers import EventSubscriber, SubscriberPool
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.resilience.rate_limiter import RateLimiter, RateLimiterExceededException
from jarvis.security.contracts import UserIdentity

_logger = logging.getLogger(__name__)
_RESERVED_WORKSPACES = frozenset({"system", "system_security"})


class ContainerResolver(Protocol):
    """Contrato estructural de contenedor IoC (rompe ciclo gateway <-> bootstrap)."""

    def resolve(self, token: str) -> Any: ...


_container_factory: Optional[Callable[[], Any]] = None
_runtime_factory: Optional[Callable[[Any], Any]] = None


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

    token = _extract_bearer_token(authorization)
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

# CORS restrictivo por defecto (nunca wildcard '*')
_raw_cors_origins = os.environ.get(
    "JARVIS_CORS_ORIGINS",
    "http://localhost:3000,http://127.0.0.1:3000",
)
_cors_origins = [origin.strip() for origin in _raw_cors_origins.split(",") if origin.strip() and origin.strip() != "*"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type", "X-Workspace-ID", "X-Idempotency-Key"],
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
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

    # RateLimiter Fail-Closed por workspace (ARB-13 Fase E)
    rate_limiter = get_rate_limiter()
    key = f"gateway:workspace:{ws_id}"
    try:
        rate_limiter.acquire(key)
    except Exception as e:
        if isinstance(e, RateLimiterExceededException) or type(e).__name__ == "RateLimiterExceededException":
            raise HTTPException(status_code=429, detail=f"Rate limit exceeded for workspace '{ws_id}'")
        raise e

    correlation_id = x_idempotency_key if x_idempotency_key else f"MISSION_{uuid.uuid4().hex}"
    evt_metadata = {"source": "api"}
    if identity is not None:
        evt_metadata["user_id"] = identity.user_id

    bus = container.resolve("SystemEventBus")
    evt = SystemEvent(
        event_id=f"evt_{uuid.uuid4().hex[:8]}",
        timestamp=time.time(),
        correlation_id=correlation_id,
        causation_id=correlation_id,
        aggregate_id="gateway",
        aggregate_type="GatewayAPI",
        event_type="MissionReceived",
        payload={"intent": payload.intent, "metadata": payload.metadata or {}},
        metadata=evt_metadata,
        workspace_id=ws_id,
    )

    try:
        bus.publish(evt)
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
    identity = _authenticate_http_request(authorization, ws_id, "execute", container)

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
        raise HTTPException(status_code=400, detail=exc.message)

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
        raw_auth = websocket.headers.get("authorization")
        token = _extract_bearer_token(raw_auth) or websocket.query_params.get("token")
        if not token:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Authentication required")
            return
        try:
            session_mgr = container.resolve("SessionManager")
            rbac = container.resolve("RBACManager")
        except Exception:  # noqa: BLE001
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Authentication unavailable")
            return

        identity = session_mgr.validate_session(token)
        if identity is None:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Invalid or expired token")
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
        except Exception:  # noqa: BLE001
            pass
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
    token = _extract_bearer_token(authorization)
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
        raise HTTPException(status_code=503, detail=f"Dependency unavailable: {exc}")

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
        _authenticate_read_token(authorization, container)

    sections = []
    try:
        metrics_engine = container.resolve("MetricsEngine")
        exporter = getattr(metrics_engine, "export_prometheus", None)
        if callable(exporter):
            exported = exporter().strip()
            if exported:
                sections.append(exported)
    except Exception:  # noqa: BLE001
        pass

    core_ready = 0.0
    bus_running = 0.0
    try:
        core = container.resolve("CoreEngine")
        if getattr(core, "state", None) == CoreState.READY:
            core_ready = 1.0
    except Exception:  # noqa: BLE001
        pass
    try:
        bus = container.resolve("SystemEventBus")
        if getattr(bus, "is_running", False):
            bus_running = 1.0
    except Exception:  # noqa: BLE001
        pass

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
    except Exception:  # noqa: BLE001
        pass

    return PlainTextResponse(content="\n".join(sections) + "\n", media_type="text/plain; version=0.0.4")


@app.get("/api/v1/missions")
async def list_workspace_missions(
    limit: int = Query(default=25, ge=1, le=100),
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Lista misiones recientes del workspace autenticado sin fuga multi-tenant."""
    ws_id = x_workspace_id.strip()
    _authenticate_http_request(authorization, ws_id, "read", container)
    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    store = container.resolve("EventStore")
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
    return {"workspace_id": ws_id, "missions": missions[:limit]}


@app.get("/api/v1/system/status")
def get_system_status(
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Telemetría de estado de runtime, proveedores IA, skills y servidores MCP para el panel."""
    ws_id = x_workspace_id.strip()
    _authenticate_http_request(authorization, ws_id, "read", container)
    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    core_state = "UNKNOWN"
    bus_running = False
    try:
        core = container.resolve("CoreEngine")
        core_state = getattr(getattr(core, "state", None), "name", "UNKNOWN")
    except Exception:  # noqa: BLE001
        pass
    try:
        bus = container.resolve("SystemEventBus")
        bus_running = bool(getattr(bus, "is_running", False))
    except Exception:  # noqa: BLE001
        pass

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
    except Exception:  # noqa: BLE001
        pass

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
    except Exception:  # noqa: BLE001
        pass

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
    except Exception:  # noqa: BLE001
        pass

    capabilities_list: list = []
    try:
        agent_engine = container.resolve("AgentEngine")
        cap_reg = getattr(agent_engine, "capability_registry", None)
        list_caps = getattr(cap_reg, "list_capabilities", None)
        if callable(list_caps):
            capabilities_list = sorted(str(c) for c in list_caps())
    except Exception:  # noqa: BLE001
        pass

    omnichannel_info: dict = {
        "whatsapp_configured": False,
        "pending_count": 0,
        "copilot_default": True,
    }
    try:
        wa_adapter = container.resolve("WhatsAppChannelAdapter")
        pol = wa_adapter.get_policy_state()
        pending_items = wa_adapter.list_pending()
        omnichannel_info = {
            "whatsapp_configured": bool(getattr(pol, "owner_phone", "")),
            "owner_phone": str(getattr(pol, "owner_phone", "")),
            "whitelist_count": len(getattr(pol, "whitelist_phones", ()) or ()),
            "pending_count": len(pending_items),
            "copilot_default": bool(getattr(pol, "copilot_default", True)),
        }
    except Exception:  # noqa: BLE001
        pass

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
    container: Any = Depends(get_container),
):
    """Emite un token Bearer temporal validando credenciales vía AuthenticationManager (scrypt + IdentityProvider)."""
    username = payload.username.strip()
    rate_limiter = get_rate_limiter()
    try:
        rate_limiter.acquire(f"gateway:login:{username}")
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
    return {"access_token": token, "token_type": "bearer"}


@app.post("/api/v1/auth/logout")
def logout_access_token(
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Revoca el token Bearer activo en SessionManager."""
    token = _extract_bearer_token(authorization)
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
        return {"status": "revoked"}

    if token:
        try:
            session_mgr = container.resolve("SessionManager")
            session_mgr.revoke_session(token)
        except Exception as exc:  # noqa: BLE001
            _logger.debug("SessionManager unavailable during disabled-auth logout: %s", exc)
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


@app.post("/api/v1/channels/whatsapp/webhook")
def whatsapp_webhook(
    payload: dict,
    auto_send: bool = Query(default=True),
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    container: Any = Depends(get_container),
):
    """Recibe eventos entrantes de WhatsApp (Baileys bridge o Meta Cloud API) y los enruta por tier."""
    ws_id = x_workspace_id.strip()
    _authenticate_http_request(authorization, ws_id, "execute", container)
    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    adapter = container.resolve("WhatsAppChannelAdapter")
    inbound_requests = adapter.parse_webhook_payload(payload, default_workspace_id=ws_id)
    results = [
        _serialize_wa_routing(adapter.process_inbound(req, auto_send=auto_send))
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
    """Retorna política activa, bandeja Copiloto pendiente y estado del puente Baileys / monitor proactivo."""
    ws_id = x_workspace_id.strip()
    _authenticate_http_request(authorization, ws_id, "read", container)
    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    adapter = container.resolve("WhatsAppChannelAdapter")
    policy = adapter.get_policy_state()
    pending = adapter.list_pending()

    proactive_status: dict = {}
    try:
        monitor = container.resolve("ProactiveOmnichannelMonitor")
        proactive_status = _to_json_safe(monitor.get_status() or {})
    except Exception:  # noqa: BLE001
        pass

    bridge_url = os.environ.get("JARVIS_WA_BRIDGE_URL", "http://127.0.0.1:8090").rstrip("/")
    bridge_health: Optional[dict] = None
    if probe_bridge:
        try:
            resp = httpx.get(f"{bridge_url}/health", timeout=0.6)
            bridge_health = resp.json() if resp.status_code == 200 else {"status": "error", "code": resp.status_code}
        except Exception as exc:  # noqa: BLE001
            bridge_health = {"status": "offline", "error": str(exc)}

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
    """Actualiza el número propietario, whitelist y modo copiloto de WhatsApp."""
    ws_id = x_workspace_id.strip()
    _authenticate_http_request(authorization, ws_id, "write", container)
    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    adapter = container.resolve("WhatsAppChannelAdapter")
    updated = adapter.update_policy(
        owner_phone=payload.owner_phone,
        whitelist_phones=payload.whitelist_phones,
        copilot_default=payload.copilot_default,
        knowledge_workspace_id=payload.knowledge_workspace_id,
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
    """Aprueba o rechaza un borrador Copiloto / confirmación Core pendiente desde consola."""
    ws_id = x_workspace_id.strip()
    _authenticate_http_request(authorization, ws_id, "execute", container)
    if not WorkspaceRegistry.is_authorized(ws_id):
        raise HTTPException(status_code=403, detail="Workspace not authorized")

    adapter = container.resolve("WhatsAppChannelAdapter")
    result = adapter.decide_pending(
        item_id=item_id,
        approved=payload.approved,
        reason=payload.reason or "",
        auto_send=payload.auto_send,
    )
    if result is None:
        raise HTTPException(status_code=404, detail=f"Pending item '{item_id}' not found")
    return {
        "workspace_id": ws_id,
        "decision": _serialize_wa_routing(result),
        "pending": [_serialize_wa_pending(item) for item in adapter.list_pending()],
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
