"""
SystemEventBus: El sistema circulatorio oficial de eventos en JARVIS AI.

Implementa un patron Pub/Sub con aislamiento ante fallos y persistencia en EventStore.
Incluye concurrencia asincrona (ARB-6) con orden estricto por workspace y backpressure.
Aplica ARB-12-B (Async Reactor) con pools acotados para FAST, IO_BOUND y CPU_BOUND.
"""

import queue
import threading
import logging
from typing import Dict, List, Optional, Any
from .contracts import SystemEvent
from .publishers import EventPublisher
from .subscribers import EventSubscriber, SubscriberPool
from .event_store import EventStore

# Logger dedicado a fallos de bus
logger = logging.getLogger("SystemEventBus")

from .exceptions import EventStorageException, InvalidEventPayloadException, WorkspaceAccessDeniedException, EventBusBackpressureException

CRITICAL_EVENTS = {
    "MissionAccepted",
    "MissionCompleted",
    "MissionFailed",
    "AgentExecutionStarted",
    "AgentCompleted",
    "AgentFailed",
    "MemoryWritten",
    "RuntimeBootstrapping",
    "RuntimeStopped",
    "CoreStarted",
    "CoreStopped"
}

class SystemEventBus(EventPublisher):
    """
    Mediador principal de eventos del sistema.
    Garantiza:
    - Aislamiento de fallos en subscribers.
    - Persistencia si existe un EventStore acoplado.
    - Orden determinista de ejecucion (FIFO por workspace_id) por tipo de pool.
    - Backpressure jerarquico por pool.
    """

    def __init__(self, store: Optional[EventStore] = None, num_partitions: int = 4, max_queue_size: int = 1000):
        self._subscribers: Dict[str, List[EventSubscriber]] = {}
        self._global_subscribers: List[EventSubscriber] = []
        self._store = store
        self._lock = threading.Lock()
        self._governance_engine = None
        
        self.num_partitions = num_partitions
        self.max_queue_size = max_queue_size
        
        # ARB-12 Async Reactor components (Bounded Queues per pool type)
        self.max_io_queue_size = 50
        self.max_cpu_queue_size = 50
        
        self._fast_queues = [queue.Queue(maxsize=self.max_queue_size) for _ in range(self.num_partitions)]
        self._io_queues = [queue.Queue(maxsize=self.max_io_queue_size) for _ in range(self.num_partitions)]
        self._cpu_queues = [queue.Queue(maxsize=self.max_cpu_queue_size) for _ in range(self.num_partitions)]
        
        self._stop_event = threading.Event()
        self._worker_threads: List[threading.Thread] = []

    def set_governance_engine(self, engine):
        self._governance_engine = engine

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
                # Emitir SecurityAlert en su lugar
                import time
                import uuid
                alert = SystemEvent(
                    event_id=f"sec_{uuid.uuid4().hex[:8]}",
                    timestamp=time.time(),
                    correlation_id=event.correlation_id,
                    causation_id=event.event_id,
                    aggregate_id=event.correlation_id,
                    aggregate_type="Security",
                    event_type="SecurityAlert",
                    payload={"reason": str(e), "blocked_event": event.event_type},
                    metadata={"original_workspace_id": event.workspace_id},
                    workspace_id="system_security"
                )
                if self._store:
                    try:
                        self._store.persist_security_alert(alert)
                    except Exception as ex:
                        logger.error(f"Failed to persist SecurityAlert: {ex}")
                logger.error(f"Governance Blocked Event {event.event_type}: {e}")
                raise e # Propagar hacia arriba para fallar deterministamente
            
        # 1. Almacenar el evento (Sincrono, antes de encolar)
        if self._store:
            try:
                self._store.append(event)
            except Exception as e:
                if event.event_type in CRITICAL_EVENTS:
                    logger.critical(f"Fallo critico al persistir evento {event.event_id}. Abortando.")
                    raise EventStorageException(f"No se pudo almacenar evento critico {event.event_type}: {e}") from e
                else:
                    logger.error(f"Fallo al persistir evento {event.event_id}: {e}")

        # 2. Encolar para dispatch asincrono particionado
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