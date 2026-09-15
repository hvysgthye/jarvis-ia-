import asyncio
import time
import uuid
import sqlite3
from typing import Optional, Set
from fastapi import FastAPI, Header, HTTPException, Request, Depends, WebSocket, WebSocketDisconnect
from starlette import status
from pydantic import BaseModel

try:
    from jarvis.bootstrap.container import DependencyContainer
    from jarvis.core.contracts import CoreRequest
    from jarvis.events.contracts import SystemEvent
    from jarvis.events.subscribers import EventSubscriber, SubscriberPool
    from jarvis.resilience.rate_limiter import RateLimiter, RateLimiterExceededException
except ImportError:
    from codigo.bootstrap.container import DependencyContainer
    from codigo.core.contracts import CoreRequest
    from codigo.events.contracts import SystemEvent
    from codigo.events.subscribers import EventSubscriber, SubscriberPool
    from codigo.resilience.rate_limiter import RateLimiter, RateLimiterExceededException


import logging

_logger = logging.getLogger(__name__)

app = FastAPI(title="JARVIS API Gateway", version="1.0.0")



def get_container():
    # Respetar dependency_overrides de FastAPI para que el middleware y los tests
    # usen el mismo contenedor que los route handlers.
    override = app.dependency_overrides.get(get_container)
    if override is not None:
        return override()
    if not hasattr(app.state, "container"):
        app.state.container = DependencyContainer.build_default()
    return app.state.container

def get_rate_limiter() -> RateLimiter:
    if not hasattr(app.state, "rate_limiter"):
        app.state.rate_limiter = RateLimiter(max_calls_per_window=10, window_seconds=1.0)
    return app.state.rate_limiter

class MissionPayload(BaseModel):
    intent: str
    metadata: Optional[dict] = None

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
        "payload": dict(event.payload) if event.payload else {},
        "version": event.version
    }

@app.on_event("startup")
def startup_event():
    c = get_container()
    bus = c.resolve("SystemEventBus")
    if not bus.is_running:
        bus.start()

@app.on_event("shutdown")
def shutdown_event():
    if hasattr(app.state, "container"):
        bus = app.state.container.resolve("SystemEventBus")
        bus.stop()

@app.post("/api/v1/missions", status_code=202)
def create_mission(
    payload: MissionPayload,
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    x_idempotency_key: Optional[str] = Header(None, alias="X-Idempotency-Key"),
    container: DependencyContainer = Depends(get_container)
):
    ws_id = x_workspace_id.strip()
    if not ws_id:
        raise HTTPException(status_code=400, detail="X-Workspace-ID header is required")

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
        metadata={"source": "api"},
        workspace_id=ws_id
    )

    try:
        bus.publish(evt)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    return {"status": "ACCEPTED", "correlation_id": correlation_id}

@app.get("/api/v1/missions/{mission_id}")
def get_mission_status(
    mission_id: str,
    x_workspace_id: str = Header(..., alias="X-Workspace-ID"),
    container: DependencyContainer = Depends(get_container)
):
    ws_id = x_workspace_id.strip()
    store = container.resolve("EventStore")

    workspace_events = store.get_events_by_correlation(mission_id, ws_id)
    if not workspace_events:
        if store.check_correlation_exists(mission_id):
            raise HTTPException(status_code=403, detail="Access denied")
        raise HTTPException(status_code=404, detail="Mission not found")
    event_types = [e.event_type for e in workspace_events]

    if "MissionCompleted" in event_types:
        return {"status": "COMPLETED", "mission_id": mission_id}
    elif "MissionFailed" in event_types:
        return {"status": "FAILED", "mission_id": mission_id}
    elif "MissionAccepted" in event_types:
        return {"status": "IN_PROGRESS", "mission_id": mission_id}
    else:
        return {"status": "PENDING", "mission_id": mission_id}

@app.websocket("/api/v1/ws/missions/{mission_id}")
async def websocket_mission_stream(
    websocket: WebSocket,
    mission_id: str
):
    """
    Endpoint WebSocket para streaming reactivo de misiones (ARB-13 Fase D).
    Valida workspace_id del contexto autorizado, aísla multi-tenant y resuelve carreras replay/vivo.
    """
    # 1. Validación de contexto de autorización: header o query param
    raw_ws = websocket.headers.get("x-workspace-id") or websocket.query_params.get("workspace_id")
    if not raw_ws or not raw_ws.strip():
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="X-Workspace-ID header is required")
        return

    workspace_id = raw_ws.strip()

    container = get_container()
    store = container.resolve("EventStore")
    bus = container.resolve("SystemEventBus")

    # 2. Aislamiento multi-tenant: si la misión existe en otro workspace, rechazar con 1008
    workspace_events = store.get_events_by_correlation(mission_id, workspace_id)
    if not workspace_events and store.check_correlation_exists(mission_id):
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
        historical_events = store.get_events_by_correlation(mission_id, workspace_id)

        terminal_reached = False
        for h_evt in historical_events:
            seen_event_ids.add(h_evt.event_id)
            await websocket.send_json(serialize_event(h_evt))
            if h_evt.event_type in ("MissionCompleted", "MissionFailed"):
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

            if evt.event_type in ("MissionCompleted", "MissionFailed"):
                await websocket.close()
                break

    except WebSocketDisconnect:
        pass
    except Exception as _exc:  # noqa: BLE001
        _logger.warning("WebSocket stream error for mission %s: %s", mission_id, _exc)
    finally:
        # 6. Desuscripción limpia garantizada en todo camino de terminación
        bus.unsubscribe("*", subscriber)



