"""
Motor Principal (CoreEngine) del Core Oficial de JARVIS AI.
Facade central que coordina el flujo completo según el Diseño Técnico (Misión 003).
"""

from collections.abc import Mapping
import logging
import time
import uuid
from typing import Callable, Optional, Dict, Any, List

from jarvis.events import SystemEvent
from jarvis.events.exceptions import (
    EventStorageException,
    InvalidEventPayloadException,
    WorkspaceAccessDeniedException,
    SecurityPolicyException,
)

from .contracts import (
    CoreErrorDetails,
    CoreRequest,
    CoreResponse,
    CoreStatus,
    IntentType,
    ParsedIntent,
)
from .confirmation_store import (
    PendingConfirmationStore,
    sign_server_confirmation_proof,
    strip_untrusted_confirmation_keys,
)
from .exceptions import (
    CoreException,
    UserConfirmationRequiredException,
)
from .lifecycle import CoreState
from .services import CoreServices
from jarvis.events.subscribers import EventSubscriber, SubscriberPool
from jarvis.observability.tracing import DistributedTracing
from jarvis.resilience.circuit_breaker import CircuitBreaker, CircuitBreakerOpenException
from jarvis.resilience.contracts import CircuitState

_core_logger = logging.getLogger(__name__)


class CoreEngine(EventSubscriber):
    """Director de Orquesta de JARVIS AI (ADR-001, PLANO-001, PLANO-002)."""

    @property
    def pool_type(self) -> SubscriberPool:
        return SubscriberPool.CPU_BOUND

    def handle_event(self, event) -> None:
        if event.event_type == "MissionReceived":
            payload = event.payload or {}
            intent = payload.get("intent", "")
            req = CoreRequest(
                request_id=event.correlation_id,
                channel_id="api",
                user_id=(event.metadata or {}).get("user_id") or "api_user",
                workspace_id=event.workspace_id,
                message=intent,
                metadata=payload.get("metadata", {}),
                timestamp=event.timestamp
            )
            # Execute synchronously in this worker thread (which is safe because it's in the background)
            self.process(req)


    def __init__(self, services: Optional[CoreServices] = None):
        if services is None:
            services = CoreServices.create_default()
        self._lifecycle = services.lifecycle
        self._intent_analyzer = services.intent_analyzer
        self._context_manager = services.context_manager
        self._task_router = services.task_router
        self._orchestrator = services.orchestrator
        self._gatekeeper = services.gatekeeper
        self._event_bus = services.event_bus
        self._snapshot_engine = getattr(services, "snapshot_engine", None)
        self._conversation_store = getattr(services, "conversation_store", None)
        self._confirmation_store = getattr(services, "confirmation_store", None) or PendingConfirmationStore()
        self._trace_sink: Optional[Callable[[Any], None]] = None
        self._storage_breaker = CircuitBreaker(failure_threshold=3, reset_timeout_seconds=10.0)

    @property
    def storage_circuit_breaker(self) -> CircuitBreaker:
        return self._storage_breaker

    def set_trace_sink(self, trace_sink: Optional[Callable[[Any], None]]) -> None:
        self._trace_sink = trace_sink

    def _emit_mission_trace(
        self,
        *,
        mission_id: str,
        workspace_id: str,
        user_id: str,
        target: str,
        verdict: str,
        exit_status: int,
        duration_ms: float,
        is_mutating: bool = False,
        approval_request_id: Optional[str] = None,
    ) -> None:
        if self._trace_sink is None:
            return
        try:
            import hashlib
            from jarvis.agents.contracts import ToolEffectClass, ToolExecutionTrace

            ws = (workspace_id or "default_workspace").strip() or "default_workspace"
            uid = (user_id or "system").strip() or "system"
            tgt = (target or "core_mission").strip() or "core_mission"
            digest = hashlib.sha256(f"{mission_id}:{ws}:{tgt}:{verdict}".encode("utf-8")).hexdigest()
            self._trace_sink(
                ToolExecutionTrace(
                    tool_call_id=f"core_{uuid.uuid4().hex[:12]}",
                    mission_id=str(mission_id),
                    worker_id="CoreEngine",
                    tool_name=tgt,
                    effect_class=ToolEffectClass.IS_MUTATING if is_mutating else ToolEffectClass.READ_ONLY,
                    workspace_id=ws,
                    user_id=uid,
                    sanitized_args={"target": tgt, "verdict": verdict},
                    args_digest=digest,
                    sandbox_verdict=verdict,
                    approval_request_id=approval_request_id,
                    exit_status=int(exit_status),
                    duration_ms=round(max(0.0, float(duration_ms)), 3),
                    budget_delta_tool_calls=1,
                    recorded_at=time.time(),
                )
            )
        except Exception as _exc:
            _core_logger.debug("Suppressed non-fatal exception: %s", _exc)

    def _publish_event(self, event_type: str, correlation_id: str, payload: Dict[str, Any] = None, causation_id: Optional[str] = None, workspace_id: str = None, event_id: str = None) -> SystemEvent:
        if not workspace_id:
            raise ValueError("workspace_id must be provided explicitly")
        if self._event_bus:
            from jarvis.events.contracts import SystemEvent
            event = SystemEvent(
                event_id=event_id or f"evt_{uuid.uuid4().hex}",
                timestamp=time.time(),
                correlation_id=correlation_id,
                causation_id=causation_id,
                aggregate_id="core",
                aggregate_type="CoreEngine",
                event_type=event_type,
                payload=payload or {},
                metadata={},
                workspace_id=workspace_id
            )
            try:
                self._storage_breaker.execute(
                    lambda: self._event_bus.publish(event),
                    ignored_exceptions=(
                        InvalidEventPayloadException,
                        WorkspaceAccessDeniedException,
                        SecurityPolicyException,
                    ),
                )
            except CircuitBreakerOpenException as cb_exc:
                raise EventStorageException(f"Storage CircuitBreaker OPEN: {cb_exc}") from cb_exc
            return event
        return None

    @property
    def state(self) -> CoreState:
        return self._lifecycle.state

    @property
    def active_mission_count(self) -> int:
        return self._lifecycle.active_mission_count

    @property
    def active_missions(self):
        return self._lifecycle.active_missions

    def start(self) -> None:
        """Inicia el ciclo de vida del Core."""
        self._lifecycle.start()
        self._publish_event("CoreStarted", correlation_id="system_boot", workspace_id="system")

    def shutdown(self) -> None:
        """Detiene de forma ordenada el Core."""
        self._lifecycle.shutdown()
        self._publish_event("CoreStopped", correlation_id="system_shutdown", workspace_id="system")

    def register_shutdown_hook(self, hook: Callable[[], None]) -> None:
        """Registra un hook de apagado ordenado en el LifecycleManager."""
        self._lifecycle.register_shutdown_hook(hook)

    def process(self, request: CoreRequest) -> CoreResponse:
        """Procesa una solicitud estructurada proveniente del Gateway (ADR-007)."""
        timestamp_now = time.time()
        req_id = (request.request_id.strip() if request and request.request_id and request.request_id.strip() 
                  else f"req_{uuid.uuid4().hex}")
        exec_id = f"exec_{uuid.uuid4().hex}"

        trace_ctx = DistributedTracing.create_trace_context(correlation_id=req_id)
        if getattr(self, "_logger_ext", None):
            self._logger_ext.info(f"Processing mission {req_id}", trace_ctx=trace_ctx)

        if not self._lifecycle.begin_mission(req_id):
            try:
                self._publish_event("MissionRejected", correlation_id=req_id, causation_id=req_id, payload={"reason": "CORE_NOT_READY"}, workspace_id=request.workspace_id)
            except (EventStorageException, InvalidEventPayloadException):
                pass
            return CoreResponse(
                request_id=req_id,
                status=CoreStatus.ERROR,
                execution_id=exec_id,
                text_output="El Core no se encuentra disponible (estado no READY).",
                error=CoreErrorDetails(
                    code="CORE_NOT_READY",
                    message=f"Estado actual: {self._lifecycle.state.name}"
                ),
                timestamp=timestamp_now
            )

        # ADR-002 fail-closed: purgar cualquier clave de confirmación inyectada en request.metadata
        sanitized_meta = strip_untrusted_confirmation_keys(request.metadata)
        sanitized_request = CoreRequest(
            request_id=request.request_id,
            channel_id=request.channel_id,
            user_id=request.user_id,
            workspace_id=request.workspace_id,
            message=request.message,
            metadata=sanitized_meta,
            timestamp=request.timestamp,
        )

        current_causation = req_id
        resolved_intent: Optional[ParsedIntent] = None
        resolved_plan: Optional[Any] = None
        try:
            
            try:
                evt = self._publish_event(
                    "MissionAccepted",
                    correlation_id=req_id,
                    causation_id=current_causation,
                    payload={"intent": sanitized_request.message},
                    workspace_id=sanitized_request.workspace_id,
                    event_id=f"MA_{sanitized_request.workspace_id}_{req_id}",
                )
            except EventStorageException as e:
                cause = e.__cause__
                if cause and ("EventAlreadyExistsException" in str(type(cause)) or "EventAlreadyExistsException" in str(cause)):
                    # Idempotency hit!
                    return CoreResponse(
                        request_id=req_id,
                        status=CoreStatus.SUCCESS,
                        execution_id="idempotent_cached",
                        text_output="Mission already accepted and is processing or completed.",
                        timestamp=time.time()
                    )
                raise e
            
            if evt:
                current_causation = evt.event_id
            
            # 1. Análisis de intención
            intent = self._intent_analyzer.analyze(sanitized_request)
            resolved_intent = intent

            # 2. Resolución de contexto inmutable (+ historial multi-turno si aplica)
            session_id = sanitized_meta.get("session_id")
            conv_history = ()
            if session_id and self._conversation_store is not None:
                try:
                    conv_history = tuple(
                        self._conversation_store.get_history(sanitized_request.workspace_id, str(session_id))
                    )
                except Exception as conv_exc:  # noqa: BLE001
                    _core_logger.debug("No se pudo cargar historial de sesión '%s': %s", session_id, conv_exc)

            context = self._context_manager.resolve_context(sanitized_request, intent).with_metadata(
                correlation_id=req_id,
                causation_id=current_causation,
                trace_context=trace_ctx,
                conversation_history=conv_history,
            )

            # 3. Enrutamiento a plan de ejecución
            plan = self._task_router.resolve_route(intent, context)
            resolved_plan = plan

            # 4. Verificación ADR-002 (Gatekeeper)
            self._gatekeeper.verify_authorization(plan)

            # 5. Ejecución coordinada
            result = self._orchestrator.execute_plan(plan, context)

            if result.success and session_id and self._conversation_store is not None:
                try:
                    self._conversation_store.append_turn(request.workspace_id, str(session_id), "user", request.message)
                    self._conversation_store.append_turn(
                        request.workspace_id, str(session_id), "assistant", result.output_text or ""
                    )
                except Exception as conv_exc:  # noqa: BLE001
                    _core_logger.debug("No se pudo guardar turno de sesión '%s': %s", session_id, conv_exc)

            if not result.success:
                error_msg = (
                    (result.data.get("error") if isinstance(result.data, dict) else None)
                    or result.output_text
                    or "La capacidad falló durante la ejecución."
                )
                try:
                    self._publish_event(
                        "MissionFailed",
                        correlation_id=req_id,
                        causation_id=current_causation,
                        payload={
                            "execution_id": result.execution_id,
                            "code": "CAPABILITY_EXECUTION_FAILED",
                            "message": error_msg,
                        },
                        workspace_id=request.workspace_id,
                    )
                except (EventStorageException, InvalidEventPayloadException, WorkspaceAccessDeniedException, SecurityPolicyException):
                    pass
                self._emit_mission_trace(
                    mission_id=req_id,
                    workspace_id=request.workspace_id,
                    user_id=request.user_id,
                    target=str(result.data.get("target") if isinstance(result.data, dict) else plan.assigned_target),
                    verdict="EXECUTION_ERROR",
                    exit_status=1,
                    duration_ms=(time.time() - request.timestamp) * 1000.0,
                )
                return CoreResponse(
                    request_id=req_id,
                    status=CoreStatus.ERROR,
                    execution_id=result.execution_id,
                    text_output=result.output_text,
                    data=result.data,
                    error=CoreErrorDetails(
                        code="CAPABILITY_EXECUTION_FAILED",
                        message=error_msg,
                        details={
                            "plan_id": plan.plan_id,
                            "target": result.data.get("target") if isinstance(result.data, dict) else plan.assigned_target,
                        },
                    ),
                    timestamp=timestamp_now,
                )

            self._publish_event("MissionCompleted", correlation_id=req_id, causation_id=current_causation, payload={"execution_id": result.execution_id, "text_output": result.output_text}, workspace_id=request.workspace_id)
            self._emit_mission_trace(
                mission_id=req_id,
                workspace_id=request.workspace_id,
                user_id=request.user_id,
                target=str(plan.assigned_target),
                verdict="ALLOWED_OK",
                exit_status=0,
                duration_ms=(time.time() - request.timestamp) * 1000.0,
            )
            return CoreResponse(
                request_id=req_id,
                status=CoreStatus.SUCCESS,
                execution_id=result.execution_id,
                text_output=result.output_text,
                data=result.data,
                timestamp=timestamp_now
            )

        except UserConfirmationRequiredException as e:
            frozen_target = (
                (resolved_plan.assigned_target if resolved_plan is not None else None)
                or (resolved_intent.target_capability if resolved_intent is not None else None)
                or str((e.details or {}).get("capability_name") or "system_action")
            )
            frozen_intent_type = (
                resolved_intent.intent_type.name
                if resolved_intent is not None
                else IntentType.ACTION_EXECUTION.name
            )
            frozen_params = {
                k: v
                for k, v in sanitized_meta.items()
                if k not in ("target", "session_id", "correlation_id", "causation_id", "trace_context")
            }
            if self._confirmation_store is not None:
                try:
                    self._confirmation_store.save_pending_plan(
                        mission_id=req_id,
                        workspace_id=sanitized_request.workspace_id,
                        user_id=sanitized_request.user_id,
                        channel_id=sanitized_request.channel_id,
                        message=sanitized_request.message,
                        target_capability=frozen_target,
                        intent_type=frozen_intent_type,
                        parameters=frozen_params,
                        metadata=sanitized_meta,
                        reason=e.confirmation_reason or e.message,
                    )
                except Exception as conf_exc:  # noqa: BLE001
                    _core_logger.warning("No se pudo guardar plan congelado ADR-002 para '%s': %s", req_id, conf_exc)

            if self._snapshot_engine is not None:
                try:
                    self._snapshot_engine.create_snapshot(
                        runtime_id=req_id,
                        state_name="AWAITING_CONFIRMATION",
                        payload={
                            "mission_id": req_id,
                            "workspace_id": sanitized_request.workspace_id,
                            "user_id": sanitized_request.user_id,
                            "channel_id": sanitized_request.channel_id,
                            "message": sanitized_request.message,
                            "target_capability": frozen_target,
                            "intent_type": frozen_intent_type,
                            "metadata": sanitized_meta,
                            "reason": e.confirmation_reason or e.message,
                            "details": dict(e.details or {}),
                        },
                    )
                except Exception as snap_exc:  # noqa: BLE001
                    _core_logger.warning("No se pudo guardar snapshot ADR-002 para '%s': %s", req_id, snap_exc)
            try:
                self._publish_event(
                    "ConfirmationRequested",
                    correlation_id=req_id,
                    causation_id=current_causation,
                    payload={
                        "mission_id": req_id,
                        "reason": e.confirmation_reason or e.message,
                        "details": dict(e.details or {}),
                    },
                    workspace_id=request.workspace_id,
                )
            except (EventStorageException, InvalidEventPayloadException, WorkspaceAccessDeniedException, SecurityPolicyException):
                pass
            self._emit_mission_trace(
                mission_id=req_id,
                workspace_id=sanitized_request.workspace_id,
                user_id=sanitized_request.user_id,
                target=frozen_target,
                verdict="BLOCKED_ADR002",
                exit_status=1,
                duration_ms=(time.time() - request.timestamp) * 1000.0,
                is_mutating=True,
                approval_request_id=req_id,
            )
            return CoreResponse(
                request_id=req_id,
                status=CoreStatus.REQUIRES_USER_CONFIRMATION,
                execution_id=exec_id,
                text_output=e.message,
                confirmation_reason=e.confirmation_reason,
                error=CoreErrorDetails(code=e.code, message=e.message, details=e.details),
                timestamp=timestamp_now
            )

        except CoreException as e:
            try:
                self._publish_event("MissionFailed", correlation_id=req_id, causation_id=current_causation if current_causation else req_id, payload={"code": e.code, "message": e.message}, workspace_id=request.workspace_id)
            except (EventStorageException, InvalidEventPayloadException, WorkspaceAccessDeniedException, SecurityPolicyException):
                pass
            self._emit_mission_trace(
                mission_id=req_id,
                workspace_id=request.workspace_id,
                user_id=request.user_id,
                target=str(
                    (resolved_plan.assigned_target if resolved_plan is not None else None)
                    or (resolved_intent.target_capability if resolved_intent is not None else None)
                    or "core_mission"
                ),
                verdict=str(e.code or "CORE_ERROR"),
                exit_status=1,
                duration_ms=(time.time() - request.timestamp) * 1000.0,
            )
            return CoreResponse(
                request_id=req_id,
                status=CoreStatus.ERROR,
                execution_id=exec_id,
                text_output=f"Error durante el procesamiento del Core: {e.message}",
                error=CoreErrorDetails(code=e.code, message=e.message, details=e.details),
                timestamp=timestamp_now
            )

        except WorkspaceAccessDeniedException as e:
            self._emit_mission_trace(
                mission_id=req_id,
                workspace_id=request.workspace_id,
                user_id=request.user_id,
                target=str(
                    (resolved_plan.assigned_target if resolved_plan is not None else None)
                    or (resolved_intent.target_capability if resolved_intent is not None else None)
                    or "core_mission"
                ),
                verdict="WORKSPACE_ACCESS_DENIED",
                exit_status=1,
                duration_ms=(time.time() - request.timestamp) * 1000.0,
            )
            return CoreResponse(
                request_id=req_id,
                status=CoreStatus.ERROR,
                execution_id=exec_id,
                text_output="Acceso denegado al contexto de Workspace. Ejecucion bloqueada.",
                error=CoreErrorDetails(
                    code="WORKSPACE_ACCESS_DENIED",
                    message=str(e)
                ),
                timestamp=timestamp_now
            )

        except InvalidEventPayloadException as e:
            # Aislamiento por misión (Fase 4): un payload inválido falla SOLO esta misión sin congelar CoreState.FAILED
            _core_logger.warning("Payload inválido aislado en misión '%s': %s", req_id, e)
            try:
                self._publish_event(
                    "MissionFailed",
                    correlation_id=req_id,
                    causation_id=current_causation if current_causation else req_id,
                    payload={"code": "INVALID_EVENT_PAYLOAD", "message": str(e)[:300]},
                    workspace_id=request.workspace_id,
                )
            except Exception as _exc:  # noqa: BLE001
                _core_logger.debug("Suppressed non-fatal exception: %s", _exc)
            self._emit_mission_trace(
                mission_id=req_id,
                workspace_id=request.workspace_id,
                user_id=request.user_id,
                target=str(
                    (resolved_plan.assigned_target if resolved_plan is not None else None)
                    or (resolved_intent.target_capability if resolved_intent is not None else None)
                    or "core_mission"
                ),
                verdict="INVALID_EVENT_PAYLOAD",
                exit_status=1,
                duration_ms=(time.time() - request.timestamp) * 1000.0,
            )
            return CoreResponse(
                request_id=req_id,
                status=CoreStatus.ERROR,
                execution_id=exec_id,
                text_output="Payload inválido en la misión; fallo aislado sin degradar el servidor.",
                error=CoreErrorDetails(
                    code="INVALID_EVENT_PAYLOAD",
                    message=str(e),
                ),
                timestamp=timestamp_now,
            )

        except EventStorageException as e:
            # Aislamiento con CircuitBreaker auto-recuperable (CLOSED -> OPEN -> HALF_OPEN -> CLOSED);
            # jamás congela el servidor permanentemente en CoreState.FAILED.
            _core_logger.error(
                "Fallo de almacenamiento aislado en misión '%s' (breaker=%s): %s",
                req_id,
                self._storage_breaker.state.name,
                e,
            )
            self._emit_mission_trace(
                mission_id=req_id,
                workspace_id=request.workspace_id,
                user_id=request.user_id,
                target=str(
                    (resolved_plan.assigned_target if resolved_plan is not None else None)
                    or (resolved_intent.target_capability if resolved_intent is not None else None)
                    or "core_mission"
                ),
                verdict="EVENT_INFRASTRUCTURE_FAILURE",
                exit_status=1,
                duration_ms=(time.time() - request.timestamp) * 1000.0,
            )
            return CoreResponse(
                request_id=req_id,
                status=CoreStatus.ERROR,
                execution_id=exec_id,
                text_output="Fallo transitorio en la infraestructura de eventos; circuito auto-recuperable activo.",
                error=CoreErrorDetails(
                    code="EVENT_INFRASTRUCTURE_FAILURE",
                    message=str(e),
                    details={"storage_circuit_state": self._storage_breaker.state.name},
                ),
                timestamp=timestamp_now,
            )

        except Exception as e:
            try:
                self._publish_event("MissionFailed", correlation_id=req_id, causation_id=current_causation if current_causation else req_id, payload={"code": "UNHANDLED_INTERNAL_ERROR", "message": str(e)}, workspace_id=request.workspace_id)
            except (EventStorageException, InvalidEventPayloadException, WorkspaceAccessDeniedException, SecurityPolicyException) as pub_exc:
                # Nunca congelar CoreState.FAILED de forma irreversible: el CircuitBreaker ya aísla fallos de storage.
                _core_logger.warning(
                    "No se pudo publicar MissionFailed para misión '%s' (motor sigue operativo): %s",
                    req_id,
                    pub_exc,
                )
            self._emit_mission_trace(
                mission_id=req_id,
                workspace_id=request.workspace_id,
                user_id=request.user_id,
                target=str(
                    (resolved_plan.assigned_target if resolved_plan is not None else None)
                    or (resolved_intent.target_capability if resolved_intent is not None else None)
                    or "core_mission"
                ),
                verdict="UNHANDLED_INTERNAL_ERROR",
                exit_status=1,
                duration_ms=(time.time() - request.timestamp) * 1000.0,
            )
            return CoreResponse(
                request_id=req_id,
                status=CoreStatus.ERROR,
                execution_id=exec_id,
                text_output="Error interno no controlado en el Core.",
                error=CoreErrorDetails(
                    code="UNHANDLED_INTERNAL_ERROR",
                    message=str(e)
                ),
                timestamp=timestamp_now
            )

        finally:
            self._lifecycle.end_mission(req_id)
            if self._lifecycle.state != CoreState.FAILED:
                self._lifecycle.set_idle()

    def confirm_mission(
        self,
        mission_id: str,
        workspace_id: str,
        approved: bool,
        reason: Optional[str] = None,
        user_id: str = "operator",
    ) -> CoreResponse:
        """Aprueba o rechaza una misión pausada en AWAITING_CONFIRMATION (ADR-002)."""
        if not workspace_id or not workspace_id.strip():
            raise WorkspaceAccessDeniedException("WORKSPACE INVALID: workspace_id requerido.")

        ws_id = workspace_id.strip()
        t_start = time.time()
        trace_ctx = DistributedTracing.create_trace_context(correlation_id=mission_id)
        if getattr(self, "_logger_ext", None):
            self._logger_ext.info(
                f"Confirming mission {mission_id} (approved={approved})",
                trace_ctx=trace_ctx,
            )

        # Validar estado READY ANTES de consumir el plan single-use en PendingConfirmationStore
        token = f"{mission_id}_confirm_{uuid.uuid4().hex[:6]}"
        mission_acquired = False
        if approved:
            if not self._lifecycle.begin_mission(token):
                raise CoreException(
                    "Core no se encuentra READY para reanudar misión.",
                    code="CORE_NOT_READY",
                )
            mission_acquired = True

        try:
            frozen_plan = None
            if self._confirmation_store is not None:
                try:
                    frozen_plan = self._confirmation_store.consume_and_verify(
                        mission_id=mission_id,
                        workspace_id=ws_id,
                        approved=approved,
                        decided_by=user_id,
                        decided_reason=reason or ("approved" if approved else "USER_REJECTED"),
                    )
                except PermissionError as exc:
                    msg = str(exc)
                    if "Integrity violation" in msg:
                        raise CoreException(msg, code="CONFIRMATION_INTEGRITY_ERROR") from exc
                    raise WorkspaceAccessDeniedException(msg) from exc
                except ValueError as exc:
                    raise CoreException(str(exc), code="MISSION_ALREADY_TERMINATED") from exc

            snap = None
            if self._snapshot_engine is not None and hasattr(self._snapshot_engine, "get_latest_snapshot_by_runtime"):
                snap = self._snapshot_engine.get_latest_snapshot_by_runtime(mission_id)

            checkpoint_payload: Dict[str, Any] = {}
            if frozen_plan is not None:
                checkpoint_payload = {
                    "mission_id": frozen_plan.mission_id,
                    "workspace_id": frozen_plan.workspace_id,
                    "user_id": frozen_plan.user_id,
                    "channel_id": frozen_plan.channel_id,
                    "message": frozen_plan.message,
                    "target_capability": frozen_plan.target_capability,
                    "intent_type": frozen_plan.intent_type,
                    "metadata": frozen_plan.metadata_dict(),
                    "parameters": frozen_plan.parameters_dict(),
                    "reason": frozen_plan.reason,
                }
            elif snap is not None and snap.state_name == "AWAITING_CONFIRMATION":
                checkpoint_payload = dict(snap.payload or {})
                snap_ws = checkpoint_payload.get("workspace_id")
                if snap_ws and snap_ws != ws_id:
                    raise WorkspaceAccessDeniedException(
                        f"Access denied to mission '{mission_id}' from workspace '{ws_id}'."
                    )

            store = self._event_bus.get_store() if self._event_bus else None
            events: List[SystemEvent] = store.get_events_by_correlation(mission_id, ws_id) if store else []
            event_types = [e.event_type for e in events]

            if not checkpoint_payload and not events:
                if store and store.check_correlation_exists(mission_id):
                    raise WorkspaceAccessDeniedException(f"Access denied to mission '{mission_id}'.")
                raise CoreException(f"Misión '{mission_id}' no encontrada.", code="MISSION_NOT_FOUND")

            if any(t in ("MissionCompleted", "MissionFailed", "MissionRejected") for t in event_types):
                raise CoreException(f"La misión '{mission_id}' ya finalizó.", code="MISSION_ALREADY_TERMINATED")

            if "ConfirmationRequested" not in event_types and not checkpoint_payload:
                raise CoreException(f"La misión '{mission_id}' no espera confirmación.", code="NO_PENDING_CONFIRMATION")

            if not checkpoint_payload:
                for e in events:
                    if e.event_type in ("MissionReceived", "MissionAccepted"):
                        p = dict(e.payload or {})
                        if p.get("intent"):
                            checkpoint_payload["message"] = p.get("intent")
                        if isinstance(p.get("metadata"), dict):
                            checkpoint_payload["metadata"] = strip_untrusted_confirmation_keys(p["metadata"])
                checkpoint_payload.setdefault("workspace_id", ws_id)
                checkpoint_payload.setdefault("user_id", user_id)
                checkpoint_payload.setdefault("channel_id", "api")

            last_causation = events[-1].event_id if events else mission_id
            frozen_target_hint = str(checkpoint_payload.get("target_capability") or "").strip()

            if not approved:
                if self._snapshot_engine is not None:
                    try:
                        self._snapshot_engine.create_snapshot(
                            runtime_id=mission_id,
                            state_name="CONFIRMATION_REJECTED",
                            payload={**checkpoint_payload, "rejected_by": user_id, "reason": reason or "USER_REJECTED"},
                        )
                    except Exception as snap_exc:  # noqa: BLE001
                        _core_logger.warning("No se pudo guardar snapshot CONFIRMATION_REJECTED: %s", snap_exc)
                try:
                    self._publish_event(
                        "MissionRejected",
                        correlation_id=mission_id,
                        causation_id=last_causation,
                        payload={"mission_id": mission_id, "reason": reason or "USER_REJECTED", "rejected_by": user_id},
                        workspace_id=ws_id,
                    )
                except (
                    EventStorageException,
                    InvalidEventPayloadException,
                    WorkspaceAccessDeniedException,
                    SecurityPolicyException,
                ) as pub_exc:
                    _core_logger.warning("No se pudo publicar MissionRejected para '%s': %s", mission_id, pub_exc)
                self._emit_mission_trace(
                    mission_id=mission_id,
                    workspace_id=ws_id,
                    user_id=user_id,
                    target=frozen_target_hint or "core_mission",
                    verdict="REJECTED_ADR002",
                    exit_status=1,
                    duration_ms=(time.time() - t_start) * 1000.0,
                    is_mutating=True,
                    approval_request_id=mission_id,
                )
                return CoreResponse(
                    request_id=mission_id,
                    status=CoreStatus.ERROR,
                    execution_id=f"rej_{uuid.uuid4().hex}",
                    text_output=reason or "Misión rechazada por el operador.",
                    error=CoreErrorDetails(code="MISSION_REJECTED", message=reason or "Rejected by user"),
                    timestamp=time.time(),
                )

            current_causation = last_causation
            frozen_target = frozen_target_hint
            try:
                if self._snapshot_engine is not None:
                    try:
                        self._snapshot_engine.create_snapshot(
                            runtime_id=mission_id,
                            state_name="CONFIRMATION_APPROVED",
                            payload={**checkpoint_payload, "approved_by": user_id, "reason": reason or "approved"},
                        )
                    except Exception as snap_exc:  # noqa: BLE001
                        _core_logger.warning("No se pudo guardar snapshot CONFIRMATION_APPROVED: %s", snap_exc)
                app_evt = self._publish_event(
                    "ConfirmationApproved",
                    correlation_id=mission_id,
                    causation_id=last_causation,
                    payload={"mission_id": mission_id, "approved_by": user_id, "reason": reason or "approved"},
                    workspace_id=ws_id,
                )
                current_causation = app_evt.event_id if app_evt else last_causation

                orig_metadata = strip_untrusted_confirmation_keys(checkpoint_payload.get("metadata") or {})
                orig_params = strip_untrusted_confirmation_keys(checkpoint_payload.get("parameters") or {})
                merged_resume_meta = {**orig_metadata, **orig_params}
                resume_msg = str(checkpoint_payload.get("message") or "Ejecutar acción confirmada")
                resume_req = CoreRequest(
                    request_id=mission_id,
                    channel_id=str(checkpoint_payload.get("channel_id") or "api"),
                    user_id=user_id,
                    workspace_id=ws_id,
                    message=resume_msg,
                    metadata=merged_resume_meta,
                    timestamp=time.time(),
                )

                # Reanudar exactamente el plan congelado y firmado (sin re-enrutar a LLM_CAPABILITY)
                frozen_intent_name = str(checkpoint_payload.get("intent_type") or "ACTION_EXECUTION").strip()
                if frozen_target:
                    try:
                        resolved_intent_enum = IntentType[frozen_intent_name]
                    except KeyError:
                        resolved_intent_enum = IntentType.ACTION_EXECUTION
                    intent_obj = ParsedIntent(
                        intent_type=resolved_intent_enum,
                        confidence=1.0,
                        target_capability=frozen_target,
                        requires_confirmation=False,
                        entities={"raw_message": resume_msg},
                    )
                else:
                    intent_obj = self._intent_analyzer.analyze(resume_req)
                    frozen_target = intent_obj.target_capability

                proof_sig = sign_server_confirmation_proof(
                    mission_id=mission_id,
                    workspace_id=ws_id,
                    target_capability=frozen_target,
                    approved_by=user_id,
                )
                context = self._context_manager.resolve_context(resume_req, intent_obj).with_metadata(
                    correlation_id=mission_id,
                    causation_id=current_causation,
                    trace_context=trace_ctx,
                    target=frozen_target,
                    confirmed_by=user_id,
                    confirmed_target=frozen_target,
                    confirmation_proof=proof_sig,
                )
                plan = self._task_router.resolve_route(intent_obj, context)
                result = self._orchestrator.execute_plan(plan, context)

                if not result.success:
                    error_msg = (
                        (result.data.get("error") if isinstance(result.data, dict) else None)
                        or result.output_text
                        or "Fallo durante la reanudación confirmada."
                    )
                    try:
                        self._publish_event(
                            "MissionFailed",
                            correlation_id=mission_id,
                            causation_id=current_causation,
                            payload={
                                "execution_id": result.execution_id,
                                "code": "CAPABILITY_EXECUTION_FAILED",
                                "message": error_msg,
                                "trace_id": trace_ctx.trace_id,
                            },
                            workspace_id=ws_id,
                        )
                    except (
                        EventStorageException,
                        InvalidEventPayloadException,
                        WorkspaceAccessDeniedException,
                        SecurityPolicyException,
                    ) as pub_exc:
                        _core_logger.warning("No se pudo publicar MissionFailed para '%s': %s", mission_id, pub_exc)
                    self._emit_mission_trace(
                        mission_id=mission_id,
                        workspace_id=ws_id,
                        user_id=user_id,
                        target=frozen_target or "core_mission",
                        verdict="EXECUTION_ERROR",
                        exit_status=1,
                        duration_ms=(time.time() - t_start) * 1000.0,
                        is_mutating=True,
                        approval_request_id=mission_id,
                    )
                    return CoreResponse(
                        request_id=mission_id,
                        status=CoreStatus.ERROR,
                        execution_id=result.execution_id,
                        text_output=result.output_text,
                        data=result.data,
                        error=CoreErrorDetails(code="CAPABILITY_EXECUTION_FAILED", message=error_msg),
                        timestamp=time.time(),
                    )

                self._publish_event(
                    "MissionCompleted",
                    correlation_id=mission_id,
                    causation_id=current_causation,
                    payload={
                        "execution_id": result.execution_id,
                        "confirmed": True,
                        "text_output": result.output_text,
                        "trace_id": trace_ctx.trace_id,
                    },
                    workspace_id=ws_id,
                )
                self._emit_mission_trace(
                    mission_id=mission_id,
                    workspace_id=ws_id,
                    user_id=user_id,
                    target=frozen_target or "core_mission",
                    verdict="ALLOWED_OK",
                    exit_status=0,
                    duration_ms=(time.time() - t_start) * 1000.0,
                    is_mutating=True,
                    approval_request_id=mission_id,
                )
                return CoreResponse(
                    request_id=mission_id,
                    status=CoreStatus.SUCCESS,
                    execution_id=result.execution_id,
                    text_output=result.output_text,
                    data=result.data,
                    timestamp=time.time(),
                )
            except (CoreException, EventStorageException, Exception) as exc:  # noqa: BLE001
                if isinstance(exc, CoreException):
                    err_code = str(exc.code or "CORE_CONFIRM_ERROR")
                    err_msg = exc.message
                elif isinstance(exc, EventStorageException):
                    err_code = "EVENT_STORAGE_ERROR"
                    err_msg = str(exc)
                else:
                    err_code = "CONFIRMATION_EXECUTION_ERROR"
                    err_msg = str(exc)
                _core_logger.error(
                    "Fallo controlado al reanudar misión confirmada '%s' (%s): %s",
                    mission_id,
                    err_code,
                    err_msg,
                )
                exec_err_id = f"err_{uuid.uuid4().hex}"
                try:
                    self._publish_event(
                        "MissionFailed",
                        correlation_id=mission_id,
                        causation_id=current_causation,
                        payload={
                            "execution_id": exec_err_id,
                            "code": err_code,
                            "message": err_msg,
                            "trace_id": trace_ctx.trace_id,
                        },
                        workspace_id=ws_id,
                    )
                except (
                    EventStorageException,
                    InvalidEventPayloadException,
                    WorkspaceAccessDeniedException,
                    SecurityPolicyException,
                    Exception,
                ) as pub_exc:  # noqa: BLE001
                    _core_logger.warning("No se pudo publicar MissionFailed tras error en confirm_mission '%s': %s", mission_id, pub_exc)
                self._emit_mission_trace(
                    mission_id=mission_id,
                    workspace_id=ws_id,
                    user_id=user_id,
                    target=frozen_target or "core_mission",
                    verdict=err_code,
                    exit_status=1,
                    duration_ms=(time.time() - t_start) * 1000.0,
                    is_mutating=True,
                    approval_request_id=mission_id,
                )
                return CoreResponse(
                    request_id=mission_id,
                    status=CoreStatus.ERROR,
                    execution_id=exec_err_id,
                    text_output=f"Error durante la reanudación confirmada: {err_msg}",
                    error=CoreErrorDetails(code=err_code, message=err_msg),
                    timestamp=time.time(),
                )
        finally:
            if mission_acquired:
                self._lifecycle.end_mission(token)
                if self._lifecycle.state != CoreState.FAILED:
                    self._lifecycle.set_idle()

    def recover_state(self, workspace_id: str) -> Dict[str, Any]:
        """
        Recuperación Determinista de Estado tras Fallo / Reinicio (ARB-13 Fase F).
        Reconstruye misiones incompletas a partir exclusivamente del EventStore.
        Garantiza:
        - Aislamiento estricto por workspace.
        - Preservación de correlation_id, causation_id y lineage.
        - Cero reejecución de misiones completadas o fallidas.
        - Idempotencia estricta en llamadas repetidas.
        - Emisión de MissionRecoveryTriggered.
        """
        if not workspace_id or not isinstance(workspace_id, str) or not workspace_id.strip():
            raise WorkspaceAccessDeniedException("WORKSPACE INVALID: El workspace_id es obligatorio para recovery.")
        
        from jarvis.events.workspace_registry import WorkspaceRegistry
        if not WorkspaceRegistry.is_authorized(workspace_id):
            raise WorkspaceAccessDeniedException(f"WORKSPACE ACCESS DENIED: '{workspace_id}' no está autorizado.")

        if not self._event_bus or not self._event_bus.get_store():
            return {"workspace_id": workspace_id, "recovered": [], "skipped": [], "total_evaluated": 0}

        store = self._event_bus.get_store()
        events = store.list(workspace_id)

        # Agrupar eventos por correlation_id (misión)
        missions: Dict[str, List[SystemEvent]] = {}
        for evt in events:
            corr = evt.correlation_id
            if corr not in missions:
                missions[corr] = []
            missions[corr].append(evt)

        # ARB-17: Recover Swarm State
        self._orchestrator.recover_swarm(events)

        skipped_terminal = []
        awaiting_confirmation = []
        pending_missions = []

        for corr_id, evts in missions.items():
            evts_sorted = sorted(evts, key=lambda x: x.timestamp)
            event_types = set(e.event_type for e in evts_sorted)

            # Una misión terminal (Completed, Failed o Rejected) NO debe recuperarse
            if (
                "MissionCompleted" in event_types
                or "MissionFailed" in event_types
                or "MissionRejected" in event_types
            ):
                skipped_terminal.append(corr_id)
                continue

            # Misión pendiente de confirmación humana ADR-002: conservar en AWAITING_CONFIRMATION sin estrellar el lote
            if "ConfirmationRequested" in event_types and "ConfirmationApproved" not in event_types:
                awaiting_confirmation.append(corr_id)
                continue

            # Misión incompleta: iniciada pero sin evento terminal
            if "MissionAccepted" in event_types or "MissionReceived" in event_types:
                pending_missions.append((corr_id, evts_sorted))

        recovered_results = []
        for corr_id, evts_sorted in pending_missions:
            last_event = evts_sorted[-1]
            last_causation = last_event.event_id

            # Extraer intent, metadatos, user_id original y numero de pasos completados
            intent = ""
            metadata = {}
            original_user_id = ""
            start_step = 0
            for e in evts_sorted:
                if e.event_type in ("MissionAccepted", "MissionReceived"):
                    payload = dict(e.payload or {})
                    evt_meta = dict(e.metadata or {})
                    intent = payload.get("intent", intent)
                    metadata = payload.get("metadata", metadata)
                    original_user_id = str(
                        evt_meta.get("user_id")
                        or payload.get("user_id")
                        or (metadata.get("user_id") if isinstance(metadata, Mapping) else "")
                        or original_user_id
                    ).strip()
                elif e.event_type == "AgentCompleted":
                    start_step += 1

            effective_user_id = original_user_id or "system_recovery"
            raw_meta = dict(metadata) if isinstance(metadata, Mapping) else {}
            # Purgar siempre claves de bypass ADR-002 (preservando 'target' solo si proviene de evento MissionAccepted del servidor)
            clean_recovered_meta = strip_untrusted_confirmation_keys(raw_meta)
            if "target" in raw_meta and any(e.event_type == "MissionAccepted" for e in evts_sorted):
                clean_recovered_meta["target"] = raw_meta["target"]

            # Emitir MissionRecoveryTriggered preservando lineage
            rec_event_id = f"REC_{corr_id}_{uuid.uuid4().hex}"
            rec_evt = self._publish_event(
                event_type="MissionRecoveryTriggered",
                correlation_id=corr_id,
                causation_id=last_causation,
                payload={
                    "intent": intent,
                    "user_id": effective_user_id,
                    "recovered_from": last_event.event_id,
                    "previous_event_type": last_event.event_type,
                },
                workspace_id=workspace_id,
                event_id=rec_event_id,
            )
            current_causation = rec_evt.event_id if rec_evt else last_causation

            # Reanudar ejecución de forma determinista preservando user_id original y aislando fallos por misión
            recovery_req = CoreRequest(
                request_id=corr_id,
                channel_id="recovery",
                user_id=effective_user_id,
                workspace_id=workspace_id,
                message=intent,
                metadata=clean_recovered_meta,
                timestamp=time.time(),
            )

            try:
                intent_obj = self._intent_analyzer.analyze(recovery_req)
                rec_trace_ctx = DistributedTracing.create_trace_context(correlation_id=corr_id)
                context = self._context_manager.resolve_context(recovery_req, intent_obj).with_metadata(
                    correlation_id=corr_id,
                    causation_id=current_causation,
                    trace_context=rec_trace_ctx,
                    is_recovery=True,
                    start_step=start_step,
                )

                plan = self._task_router.resolve_route(intent_obj, context)
                self._gatekeeper.verify_authorization(plan)
                result = self._orchestrator.execute_plan(plan, context)
            except UserConfirmationRequiredException as conf_exc:
                awaiting_confirmation.append(corr_id)
                try:
                    self._publish_event(
                        event_type="ConfirmationRequested",
                        correlation_id=corr_id,
                        causation_id=current_causation,
                        payload={
                            "mission_id": corr_id,
                            "reason": conf_exc.confirmation_reason or conf_exc.message,
                            "recovered": True,
                        },
                        workspace_id=workspace_id,
                    )
                except Exception as _exc:  # noqa: BLE001
                    _core_logger.debug("Suppressed non-fatal exception: %s", _exc)
                continue
            except Exception as rec_exc:  # noqa: BLE001
                err_text = str(rec_exc)
                try:
                    self._publish_event(
                        event_type="MissionFailed",
                        correlation_id=corr_id,
                        causation_id=current_causation,
                        payload={
                            "recovered": True,
                            "code": "RECOVERY_EXECUTION_ERROR",
                            "message": err_text[:300],
                        },
                        workspace_id=workspace_id,
                        event_id=f"MF_{corr_id}_{uuid.uuid4().hex}",
                    )
                except Exception as _exc:  # noqa: BLE001
                    _core_logger.debug("Suppressed non-fatal exception: %s", _exc)
                recovered_results.append({
                    "mission_id": corr_id,
                    "status": "FAILED",
                    "error": err_text,
                })
                continue

            if not result.success:
                error_msg = (
                    (result.data.get("error") if isinstance(result.data, dict) else None)
                    or result.output_text
                    or "La capacidad falló durante la recuperación."
                )
                self._publish_event(
                    event_type="MissionFailed",
                    correlation_id=corr_id,
                    causation_id=current_causation,
                    payload={
                        "execution_id": result.execution_id,
                        "recovered": True,
                        "code": "CAPABILITY_EXECUTION_FAILED",
                        "message": error_msg,
                    },
                    workspace_id=workspace_id,
                    event_id=f"MF_{corr_id}"
                )
                recovered_results.append({
                    "mission_id": corr_id,
                    "status": "FAILED",
                    "execution_id": result.execution_id,
                    "error": error_msg,
                })
                continue

            # Publicar MissionCompleted enlazando la causación de recuperación
            self._publish_event(
                event_type="MissionCompleted",
                correlation_id=corr_id,
                causation_id=current_causation,
                payload={"execution_id": result.execution_id, "recovered": True},
                workspace_id=workspace_id,
                event_id=f"MC_{corr_id}"
            )

            recovered_results.append({
                "mission_id": corr_id,
                "status": "COMPLETED",
                "execution_id": result.execution_id,
                "user_id": effective_user_id,
            })

        return {
            "workspace_id": workspace_id,
            "recovered": recovered_results,
            "skipped": skipped_terminal,
            "awaiting_confirmation": awaiting_confirmation,
            "total_evaluated": len(missions),
        }

