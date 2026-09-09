"""
Supervisor Operacional del Sistema (SystemSupervisor).

Responsabilidades:
- Monitorear periódicamente los componentes auditables.
- Detectar estados degradados y coordinar la recuperación.

Dependencias Permitidas:
- typing y time.
- .contracts, .health.
"""

import time
from typing import Dict, List, Optional
from .contracts import ComponentHealth, HealthStatus
from .health import HealthCheckable


class SystemSupervisor:
    """Supervisor de monitoreo operacional en tiempo real."""

    def __init__(self):
        self._checkers: Dict[str, HealthCheckable] = {}
        self._restarts_count: int = 0
        self._critical_errors_count: int = 0

    @property
    def restarts_count(self) -> int:
        return self._restarts_count

    @property
    def critical_errors_count(self) -> int:
        return self._critical_errors_count

    def register_checker(self, checker: HealthCheckable) -> None:
        """Registra un auditor de salud en el supervisor."""
        self._checkers[checker.component_id] = checker

    def inspect_all(self) -> Dict[str, ComponentHealth]:
        """Realiza una inspección completa de salud sobre todos los subsistemas."""
        health_map = {}
        for cid, checker in self._checkers.items():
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
