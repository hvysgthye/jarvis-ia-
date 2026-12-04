"""
Facade Principal (RuntimeEngine) del Subsistema de Runtime.

Responsabilidades:
- Gobernar el ciclo de vida del proceso ejecutable del sistema.
- Coordinar la inicialización, supervisión, generación de RuntimeReport y el apagado ordenado inverso.

Dependencias Permitidas:
- typing, time, uuid.
- .contracts, .health, .supervisor.
- bootstrap (DependencyContainer).
"""

import time
import uuid
import logging
from typing import Optional
from jarvis.bootstrap import DependencyContainer, SystemConfiguration
from .contracts import ComponentHealth, HealthStatus, RuntimeReport, RuntimeState
from .health import GenericComponentHealthChecker
from .supervisor import SystemSupervisor
from jarvis.events import SystemEvent, SystemEventBus
from jarvis.events.exceptions import EventStorageException, InvalidEventPayloadException
from jarvis.bootstrap.constitution_validator import ConstitutionValidator, ConstitutionViolationException
import os

_logger = logging.getLogger(__name__)


class RuntimeEngine:
    """Motor central de runtime y observabilidad operacional de JARVIS AI."""

    def __init__(self, container: Optional[DependencyContainer] = None, event_bus: Optional[SystemEventBus] = None):
        self._runtime_id = f"rt_{uuid.uuid4().hex[:8]}"
        self._container = container or DependencyContainer.build_default()
        
        self._event_bus = event_bus or self._container.resolve("SystemEventBus")
        self._supervisor = SystemSupervisor()
        self._state = RuntimeState.CREATED
        self._start_time: float = 0.0
        self._started_bus: bool = False
        self._started_core: bool = False

    def _publish_event(self, event_type: str, payload: dict = None):
        if self._event_bus:
            event = SystemEvent(
                event_id=f"evt_{uuid.uuid4().hex[:8]}",
                timestamp=time.time(),
                correlation_id=self._runtime_id,
                causation_id=None,
                aggregate_id=self._runtime_id,
                aggregate_type="RuntimeEngine",
                event_type=event_type,
                payload=payload or {},
                metadata={},
                workspace_id="system"
            )
            self._event_bus.publish(event)

    @property
    def runtime_id(self) -> str:
        return self._runtime_id

    @property
    def state(self) -> RuntimeState:
        return self._state

    @property
    def container(self) -> DependencyContainer:
        return self._container

    def bootstrap_and_start(self) -> None:
        """Proceso completo de arranque: Bootstrap -> Validator -> Containers -> Start Core & Gateway -> RUNNING."""
        from jarvis.core.lifecycle import CoreState

        self._state = RuntimeState.BOOTSTRAPPING
        if self._event_bus and not self._event_bus.is_running:
            self._event_bus.start()
            self._started_bus = True
        try:
            self._publish_event("RuntimeBootstrapping")
        except (EventStorageException, InvalidEventPayloadException) as e:
            self._state = RuntimeState.FAILED
            raise ConstitutionViolationException(f"Fallo catastrófico de infraestructura al iniciar Bootstrap: {e}") from e

        self._start_time = time.time()

        # 1. Validación Constitucional
        base_path = os.path.join(os.path.dirname(__file__), '..')
        validator = ConstitutionValidator(base_path=base_path)
        report = validator.validate()
        if not report.passed:
            self._state = RuntimeState.STOPPED
            self._publish_event("RuntimeStopped", payload={"reason": "CONSTITUTION_VIOLATION", "violations": report.violations})
            raise ConstitutionViolationException(f"El sistema ha violado {len(report.violations)} reglas constitucionales.\nDetalles: {report.violations}")

        self._state = RuntimeState.INITIALIZING
        core_engine = self._container.resolve("CoreEngine")
        gateway_engine = self._container.resolve("GatewayEngine")
        memory_engine = self._container.resolve("MemoryEngine")
        agent_engine = self._container.resolve("AgentEngine")

        # Registrar auditores de salud
        self._supervisor.register_checker(GenericComponentHealthChecker("GatewayEngine", gateway_engine))
        self._supervisor.register_checker(GenericComponentHealthChecker("CoreEngine", core_engine))
        self._supervisor.register_checker(GenericComponentHealthChecker("MemoryEngine", memory_engine))
        self._supervisor.register_checker(GenericComponentHealthChecker("AgentEngine", agent_engine))

        # Iniciar subsistemas
        self._state = RuntimeState.READY
        try:
            self._publish_event("RuntimeReady")
        except (EventStorageException, InvalidEventPayloadException) as e:
            self._state = RuntimeState.FAILED
            raise ConstitutionViolationException(f"Fallo catastrófico de infraestructura al iniciar Ready: {e}") from e

        if core_engine.state in (CoreState.UNINITIALIZED, CoreState.SHUTDOWN):
            core_engine.start()
            self._started_core = True

        self._state = RuntimeState.RUNNING
        try:
            self._publish_event("RuntimeRunning")
        except (EventStorageException, InvalidEventPayloadException) as e:
            self._state = RuntimeState.FAILED
            raise ConstitutionViolationException(f"Fallo catastrófico de infraestructura al iniciar Running: {e}") from e

        if os.environ.get("JARVIS_WATCHDOG_ENABLED", "false").strip().lower() in ("1", "true", "yes"):
            interval = float(os.environ.get("JARVIS_WATCHDOG_INTERVAL", "5.0"))
            self._supervisor.start_watchdog(interval_seconds=interval)

    def shutdown(self) -> None:
        """Secuencia de apagado ordenado inverso: Watchdog -> Core -> Container -> EventBus -> STOPPED."""
        from jarvis.core.lifecycle import CoreState

        self._supervisor.stop_watchdog()

        if self._state == RuntimeState.STOPPED:
            return

        self._state = RuntimeState.SHUTTING_DOWN
        try:
            self._publish_event("RuntimeShuttingDown")
        except (EventStorageException, InvalidEventPayloadException):
            pass # We are shutting down anyway

        try:
            core_engine = self._container.resolve("CoreEngine")
            if core_engine.state != CoreState.SHUTDOWN:
                core_engine.shutdown()
        except Exception as _exc:  # noqa: BLE001
            # Defensive: STOPPED must be reached even if CoreEngine.shutdown() fails.
            # This path executes during error recovery; silence is intentional but
            # we record the exception for observability (M3-B).
            _logger.debug("CoreEngine.shutdown() raised during RuntimeEngine teardown (non-critical): %s", _exc)

        self._state = RuntimeState.STOPPED
        try:
            self._publish_event("RuntimeStopped")
        except (EventStorageException, InvalidEventPayloadException):
            pass

        if self._started_bus and self._event_bus and self._event_bus.is_running:
            self._event_bus.stop()
            self._started_bus = False

        self._close_registered_instances()

    def _close_registered_instances(self) -> None:
        """Cierra instancias ya resueltas en el contenedor sin instanciar servicios nuevos."""
        registrations = getattr(self._container, "_registrations", None)
        if not isinstance(registrations, dict):
            return
        for token in (
            "Logger",
            "MetricsEngine",
            "MemoryEngine",
            "EventStore",
            "SnapshotEngine",
            "ConversationStore",
            "ProactiveOmnichannelMonitor",
            "MCPRegistry",
        ):
            reg = registrations.get(token)
            instance = getattr(reg, "instance", None) if reg is not None else None
            if instance is None:
                continue
            for method_name in ("shutdown", "_shutdown", "close"):
                method = getattr(instance, method_name, None)
                if callable(method):
                    try:
                        method()
                    except Exception as _exc:  # noqa: BLE001
                        _logger.debug("%s.%s() raised during teardown: %s", token, method_name, _exc)
                    break

    def generate_report(self) -> RuntimeReport:
        """Genera el reporte inmutable de observabilidad operacional."""
        health_map = self._supervisor.inspect_all()
        uptime = time.time() - self._start_time if self._start_time > 0 else 0.0

        degraded = [cid for cid, ch in health_map.items() if ch.status != HealthStatus.HEALTHY]

        return RuntimeReport(
            runtime_id=self._runtime_id,
            global_status=self._state.name,
            uptime_seconds=uptime,
            active_components_count=len(health_map),
            degraded_components=degraded,
            restarts_history_count=self._supervisor.restarts_count,
            critical_errors_count=self._supervisor.critical_errors_count,
            health_map=health_map,
            timestamp=time.time()
        )

    def recover_state(self, workspace_id: str):
        """Recupera el estado de misiones pendientes a partir exclusivamente de eventos persistidos (ARB-13 Fase F)."""
        core_engine = self._container.resolve("CoreEngine")
        return core_engine.recover_state(workspace_id=workspace_id)

