"""
SystemEventBus: El sistema circulatorio oficial de eventos en JARVIS AI.

Implementa un patron Pub/Sub con aislamiento ante fallos y persistencia en EventStore.
Incluye concurrencia asincrona (ARB-6) con orden estricto por workspace y backpressure.
Aplica ARB-12-B (Async Reactor) con pools acotados para FAST, IO_BOUND y CPU_BOUND.
"""

from collections import OrderedDict
from collections.abc import Mapping
import queue
import threading
import logging
from typing import Dict, List, Optional, Any
from jarvis.security.signature import EventSigner
from .contracts import SystemEvent
from .publishers import EventPublisher
from .subscribers import EventSubscriber, SubscriberPool
from .event_store import EventStore
from .exceptions import (
    EventStorageException,
    InvalidEventPayloadException,
    EventBusBackpressureException,
)

# Logger dedicado a fallos de bus
logger = logging.getLogger("SystemEventBus")

CRITICAL_EVENTS = {
    "MissionReceived",
    "MissionAccepted",
    "ConfirmationRequested",
    "ConfirmationApproved",
    "MissionRejected",
    "MissionCompleted",
    "MissionFailed",
    "AgentExecutionStarted",
    "AgentCompleted",
    "AgentFailed",
    "MemoryWritten",
    "RuntimeBootstrapping",
    "RuntimeStopped",
    "CoreStarted",
    "CoreStopped",
    "SystemBackupRestored",
}

SIGNED_AUDIT_EVENTS = frozenset(
    {
        "SecurityAlert",
        "ConfirmationRequested",
        "ConfirmationApproved",
        "MissionRejected",
        "MissionCompleted",
        "MissionFailed",
        "SystemBackupRestored",
    }
)


class SystemEventBus(EventPublisher):
    """
    Mediador principal de eventos del sistema.
    Garantiza:
    - Aislamiento de fallos en subscribers.
    - Persistencia si existe un EventStore acoplado.
    - Firma HMAC-SHA256 activa de alertas de seguridad y eventos críticos vía EventSigner.
    - Orden determinista de ejecucion (FIFO por workspace_id) por tipo de pool.
    - Backpressure jerarquico por pool.
    """

    def __init__(
        self,
        store: Optional[EventStore] = None,
        num_partitions: int = 4,
        max_queue_size: int = 1000,
        event_signer: Optional[Any] = None,
    ):
        self._subscribers: Dict[str, List[EventSubscriber]] = {}
        self._global_subscribers: List[EventSubscriber] = []
        self._store = store
        self._lock = threading.Lock()
        self._governance_engine = None
        self._event_signer = event_signer or EventSigner
        self._event_signatures: OrderedDict[str, str] = OrderedDict()
        self._max_signatures: int = 10000
        
        self.num_partitions = num_partitions
        self.max_queue_size = max_queue_size
        
        # ARB-12 Async Reactor components (Bounded Queues per pool type)
        self.max_io_queue_size = max_queue_size
        self.max_cpu_queue_size = 50
        
        self._fast_queues = [queue.Queue(maxsize=self.max_queue_size) for _ in range(self.num_partitions)]
        self._io_queues = [queue.Queue(maxsize=self.max_io_queue_size) for _ in range(self.num_partitions)]
        self._cpu_queues = [queue.Queue(maxsize=self.max_cpu_queue_size) for _ in range(self.num_partitions)]
        
        self._stop_event = threading.Event()
        self._worker_threads: List[threading.Thread] = []

    def set_governance_engine(self, engine):
        self._governance_engine = engine

    def set_event_signer(self, signer: Any) -> None:
        self._event_signer = signer

    def _record_signature(self, event_id: str, signature: str) -> None:
        with self._lock:
            self._event_signatures[event_id] = signature
            while len(self._event_signatures) > self._max_signatures:
                self._event_signatures.popitem(last=False)

    def get_event_signature(self, event_id: str) -> Optional[str]:
        with self._lock:
            return self._event_signatures.get(event_id)

    def _sign_system_event(self, event: SystemEvent) -> Optional[str]:
        signer = self._event_signer
        if signer is None or not hasattr(signer, "sign_payload"):
            return None
        user_id = str((event.metadata or {}).get("user_id") or "system")
        sig = signer.sign_payload(
            event_id=event.event_id,
            event_type=event.event_type,
            user_id=user_id,
            workspace_id=event.workspace_id,
            details=event.payload or {},
            timestamp=event.timestamp,
        )
        self._record_signature(event.event_id, sig)
        return sig

    def verify_event_signature(self, event: SystemEvent, signature: Optional[str] = None) -> bool:
        signer = self._event_signer
        if signer is None or not hasattr(signer, "verify_payload"):
            return False
        sig = signature or (event.metadata or {}).get("integrity_hash") or self.get_event_signature(event.event_id)
        if not sig:
            return False
        user_id = str((event.metadata or {}).get("user_id") or "system")
        return bool(
            signer.verify_payload(
                event_id=event.event_id,
                event_type=event.event_type,
                user_id=user_id,
                workspace_id=event.workspace_id,
                details=event.payload or {},
                timestamp=event.timestamp,
                signature=str(sig),
            )
        )

    def start(self) -> None:
        """Inicia los worker threads particionados."""
        with self._lock:
            if not self._worker_threads:
                self._stop_event.clear()
                for i in range(self.num_partitions):
                    # FAST
                    tf = threading.Thread(target=self._worker_loop, args=(i, self._fast_queues, SubscriberPool.FAST), name=f"EventBus-FAST-{i}", daemon=True)
                    # IO_BOUND
                    ti = threading.Thread(target=self._worker_loop, args=(i, self._io_queues, SubscriberPool.IO_BOUND), name=f"EventBus-IO-{i}", daemon=True)
                    # CPU_BOUND
                    tc = threading.Thread(target=self._worker_loop, args=(i, self._cpu_queues, SubscriberPool.CPU_BOUND), name=f"EventBus-CPU-{i}", daemon=True)
                    
                    self._worker_threads.extend([tf, ti, tc])
                    tf.start()
                    ti.start()
                    tc.start()

    def stop(self) -> None:
        """Detiene los workers de forma controlada, drenando la cola (Clean shutdown)."""
        self._stop_event.set()
        
        # Unblock queues
        for q_list in [self._fast_queues, self._io_queues, self._cpu_queues]:
            for q in q_list:
                try:
                    q.put(None, timeout=0.1)
                except queue.Full:
                    pass
                
        for t in self._worker_threads:
            if t.is_alive():
                t.join(timeout=5.0)
                
        with self._lock:
            self._worker_threads.clear()

    def _worker_loop(self, partition_idx: int, queues_list: List[queue.Queue], pool_type: SubscriberPool) -> None:
        """Procesa eventos de su particion y pool garantizando FIFO."""
        q = queues_list[partition_idx]
        while not self._stop_event.is_set() or not q.empty():
            try:
                event = q.get(timeout=0.1)
                if event is None:
                    q.task_done()
                    continue
                
                with self._lock:
                    global_subs = list(self._global_subscribers)
                    specific_subs = list(self._subscribers.get(event.event_type, []))
                
                all_subs = global_subs + specific_subs
                pool_subs = [s for s in all_subs if s.pool_type == pool_type or getattr(s.pool_type, 'value', None) == pool_type.value]
                
                if not pool_subs:
                    q.task_done()
                    continue

                for sub in pool_subs:
                    self._safe_notify(sub, event)
                    
                q.task_done()
            except queue.Empty:
                continue
            except Exception as e:
                logger.error(f"Error grave en worker {pool_type.name}-{partition_idx} del EventBus: {e}")

    def subscribe(self, event_type: str, subscriber: EventSubscriber) -> None:
        with self._lock:
            if event_type == "*":
                if subscriber not in self._global_subscribers:
                    self._global_subscribers.append(subscriber)
                return
                
            if event_type not in self._subscribers:
                self._subscribers[event_type] = []
            if subscriber not in self._subscribers[event_type]:
                self._subscribers[event_type].append(subscriber)

    def unsubscribe(self, event_type: str, subscriber: EventSubscriber) -> None:
        with self._lock:
            if event_type == "*" and subscriber in self._global_subscribers:
                self._global_subscribers.remove(subscriber)
            elif event_type in self._subscribers and subscriber in self._subscribers[event_type]:
                self._subscribers[event_type].remove(subscriber)

    def get_store(self) -> Optional[EventStore]:
        """Acceso público controlado al EventStore asociado."""
        return self._store

    @property
    def is_running(self) -> bool:
        """Indica si el bus tiene workers activos."""
        with self._lock:
            return bool(self._worker_threads)

    def _validate_payload(self, data: Any) -> None:
        """Valida que el payload no contenga dunder keys ni objetos no serializables."""
        from collections.abc import Mapping
        if isinstance(data, (dict, Mapping)):
            for k, v in data.items():
                if isinstance(k, str) and k.startswith("__") and k.endswith("__"):
                    raise InvalidEventPayloadException(f"Payload contains forbidden dunder key: {k}")
                self._validate_payload(v)
        elif isinstance(data, (list, tuple, set, frozenset)):
            for item in data:
                self._validate_payload(item)
        elif callable(data):
            raise InvalidEventPayloadException("Payload contains forbidden callable object.")

    def publish(self, event: SystemEvent) -> None:
        if not event or not event.event_type:
            raise ValueError("Evento invalido")
            
        if event.payload:
            self._validate_payload(event.payload)
            
        if event.metadata:
            self._validate_payload(event.metadata)
            
        # ARB-18: Intercepcion de Gobernanza
        if getattr(self, '_governance_engine', None):
            try:
                from jarvis.events.exceptions import SecurityPolicyException, WorkspaceAccessDeniedException
                self._governance_engine.intercept(event)
            except (SecurityPolicyException, WorkspaceAccessDeniedException) as e:
                # Emitir SecurityAlert firmado con EventSigner (HMAC-SHA256)
                import time
                import uuid
                alert_id = f"sec_{uuid.uuid4().hex}"
                alert_ts = time.time()
                alert_payload = {"reason": str(e), "blocked_event": event.event_type}
                alert_user = str((event.metadata or {}).get("user_id") or "system")
                alert_meta: Dict[str, Any] = {
                    "original_workspace_id": event.workspace_id,
                    "user_id": alert_user,
                }
                if self._event_signer is not None and hasattr(self._event_signer, "sign_payload"):
                    try:
                        sig = self._event_signer.sign_payload(
                            event_id=alert_id,
                            event_type="SecurityAlert",
                            user_id=alert_user,
                            workspace_id="system_security",
                            details=alert_payload,
                            timestamp=alert_ts,
                        )
                        alert_meta["integrity_hash"] = sig
                        alert_meta["signature_alg"] = "HMAC-SHA256"
                        self._record_signature(alert_id, sig)
                    except Exception as sign_exc:
                        logger.error(f"Failed to sign SecurityAlert: {sign_exc}")

                alert = SystemEvent(
                    event_id=alert_id,
                    timestamp=alert_ts,
                    correlation_id=event.correlation_id,
                    causation_id=event.event_id,
                    aggregate_id=event.correlation_id,
                    aggregate_type="Security",
                    event_type="SecurityAlert",
                    payload=alert_payload,
                    metadata=alert_meta,
                    workspace_id="system_security"
                )
                if self._store:
                    try:
                        self._store.persist_security_alert(alert)
                    except Exception as ex:
                        logger.error(f"Failed to persist SecurityAlert: {ex}")
                logger.error(f"Governance Blocked Event {event.event_type}: {e}")
                raise e # Propagar hacia arriba para fallar deterministamente
            
        # 0.5 Firmar eventos críticos de auditoría con EventSigner
        if event.event_type in SIGNED_AUDIT_EVENTS:
            try:
                sig = self._sign_system_event(event)
                if sig and not (event.metadata or {}).get("integrity_hash"):
                    def _thaw(obj: Any) -> Any:
                        if isinstance(obj, Mapping):
                            return {str(k): _thaw(v) for k, v in obj.items()}
                        if isinstance(obj, tuple):
                            return tuple(_thaw(v) for v in obj)
                        if isinstance(obj, list):
                            return [_thaw(v) for v in obj]
                        return obj

                    merged_meta = _thaw(event.metadata or {})
                    merged_meta["integrity_hash"] = sig
                    merged_meta["signature_alg"] = "HMAC-SHA256"
                    event = SystemEvent(
                        event_id=event.event_id,
                        timestamp=event.timestamp,
                        correlation_id=event.correlation_id,
                        causation_id=event.causation_id,
                        aggregate_id=event.aggregate_id,
                        aggregate_type=event.aggregate_type,
                        event_type=event.event_type,
                        payload=_thaw(event.payload or {}),
                        metadata=merged_meta,
                        workspace_id=event.workspace_id,
                        version=event.version,
                    )
            except Exception as sign_exc:
                logger.error(f"Failed to sign audit event {event.event_type}: {sign_exc}")

        # 1. Pre-verificar capacidad de cola ANTES de persistir para evitar eventos huérfanos en SQLite
        if not self._worker_threads:
            self.start()

        partition_idx = hash(event.workspace_id) % self.num_partitions

        with self._lock:
            global_subs = list(self._global_subscribers)
            specific_subs = list(self._subscribers.get(event.event_type, []))

        all_subs = global_subs + specific_subs
        needs_fast = any(s.pool_type == SubscriberPool.FAST or getattr(s.pool_type, 'value', None) == "fast" for s in all_subs)
        needs_io = any(s.pool_type == SubscriberPool.IO_BOUND or getattr(s.pool_type, 'value', None) == "io_bound" for s in all_subs)
        needs_cpu = any(s.pool_type == SubscriberPool.CPU_BOUND or getattr(s.pool_type, 'value', None) == "cpu_bound" for s in all_subs)

        if needs_fast and self._fast_queues[partition_idx].full():
            raise EventBusBackpressureException(
                f"EventBus FAST partition {partition_idx} is full. Backpressure aplicada."
            )
        if needs_io and self._io_queues[partition_idx].full():
            raise EventBusBackpressureException(
                f"EventBus IO_BOUND partition {partition_idx} is full. Backpressure aplicada."
            )
        if needs_cpu and self._cpu_queues[partition_idx].full():
            raise EventBusBackpressureException(
                f"EventBus CPU_BOUND partition {partition_idx} is full. Backpressure aplicada."
            )

        # 2. Almacenar el evento (Sincrono, solo tras confirmar capacidad en colas)
        if self._store:
            try:
                self._store.append(event)
            except Exception as e:
                if event.event_type in CRITICAL_EVENTS:
                    logger.critical(f"Fallo critico al persistir evento {event.event_id}. Abortando.")
                    raise EventStorageException(f"No se pudo almacenar evento critico {event.event_type}: {e}") from e
                else:
                    logger.error(f"Fallo al persistir evento {event.event_id}: {e}")

        # 3. Encolar para dispatch asincrono particionado
        if needs_fast:
            try:
                self._fast_queues[partition_idx].put_nowait(event)
            except queue.Full:
                raise EventBusBackpressureException(f"EventBus FAST partition {partition_idx} is full. Backpressure aplicada.")
        if needs_io:
            try:
                self._io_queues[partition_idx].put_nowait(event)
            except queue.Full:
                raise EventBusBackpressureException(f"EventBus IO_BOUND partition {partition_idx} is full. Backpressure aplicada.")
        if needs_cpu:
            try:
                self._cpu_queues[partition_idx].put_nowait(event)
            except queue.Full:
                raise EventBusBackpressureException(f"EventBus CPU_BOUND partition {partition_idx} is full. Backpressure aplicada.")

    def _safe_notify(self, subscriber: EventSubscriber, event: SystemEvent) -> None:
        try:
            subscriber.handle_event(event)
        except Exception as e:
            logger.error(
                f"Fallo en subscriber {subscriber.__class__.__name__} "
                f"al procesar evento {event.event_type} ({event.event_id}): {e}"
            )