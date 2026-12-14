"""
Supervisor Operacional del Sistema (SystemSupervisor).

Responsabilidades:
- Monitorear periódicamente los componentes auditables.
- Detectar estados degradados y coordinar la recuperación.

Dependencias Permitidas:
- typing y time.
- .contracts, .health.
"""

import threading
import time
from typing import Callable, Dict, Optional
from .contracts import ComponentHealth, HealthStatus
from .health import HealthCheckable
import logging

_logger = logging.getLogger(__name__)


class SystemSupervisor:
    """Supervisor de monitoreo operacional en tiempo real y watchdog periódico."""

    def __init__(self):
        self._checkers: Dict[str, HealthCheckable] = {}
        self._restarts_count: int = 0
        self._critical_errors_count: int = 0
        self._lock = threading.Lock()
        self._watchdog_stop = threading.Event()
        self._watchdog_thread: Optional[threading.Thread] = None

    @property
    def restarts_count(self) -> int:
        return self._restarts_count

    @property
    def critical_errors_count(self) -> int:
        return self._critical_errors_count

    @property
    def watchdog_running(self) -> bool:
        return self._watchdog_thread is not None and self._watchdog_thread.is_alive()

    def register_checker(self, checker: HealthCheckable) -> None:
        """Registra un auditor de salud en el supervisor."""
        with self._lock:
            self._checkers[checker.component_id] = checker

    def inspect_all(self) -> Dict[str, ComponentHealth]:
        """Realiza una inspección completa de salud sobre todos los subsistemas."""
        with self._lock:
            checkers_snapshot = list(self._checkers.items())
        health_map = {}
        for cid, checker in checkers_snapshot:
            try:
                ch = checker.check_health()
                health_map[cid] = ch
                if ch.status == HealthStatus.UNHEALTHY:
                    self._critical_errors_count += 1
            except Exception as e:
                self._critical_errors_count += 1
                health_map[cid] = ComponentHealth(
                    component_id=cid,
                    status=HealthStatus.UNHEALTHY,
                    details={"error": str(e)},
                    timestamp=time.time()
                )
        return health_map

    def start_watchdog(
        self,
        interval_seconds: float = 5.0,
        on_unhealthy: Optional[Callable[[str, ComponentHealth], None]] = None,
    ) -> None:
        """Inicia un hilo watchdog daemon no bloqueante que supervisa salud periódicamente."""
        if self.watchdog_running:
            return
        interval = max(0.05, float(interval_seconds))
        self._watchdog_stop.clear()

        def _loop() -> None:
            while not self._watchdog_stop.is_set():
                if self._watchdog_stop.wait(interval):
                    break
                report = self.inspect_all()
                for cid, health in report.items():
                    if health.status == HealthStatus.UNHEALTHY and on_unhealthy is not None:
                        try:
                            on_unhealthy(cid, health)
                        except Exception as _exc:  # noqa: BLE001
                            _logger.debug("Suppressed non-fatal exception: %s", _exc)

        self._watchdog_thread = threading.Thread(
            target=_loop,
            name="jarvis-supervisor-watchdog",
            daemon=True,
        )
        self._watchdog_thread.start()

    def stop_watchdog(self) -> None:
        """Detiene limpiamente el hilo watchdog activo."""
        self._watchdog_stop.set()
        if self._watchdog_thread is not None and self._watchdog_thread.is_alive():
            self._watchdog_thread.join(timeout=1.5)
        self._watchdog_thread = None
