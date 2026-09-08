"""
Gestor de Alertas Enterprise (AlertManager).
Fase III — Programa B.
"""

import time
import uuid
from typing import List
from .contracts import Alert


class AlertManager:
    """Emisor y gestor de alertas del sistema."""

    def __init__(self):
        self._alerts: List[Alert] = []

    def raise_alert(self, severity: str, component: str, reason: str) -> Alert:
        alert = Alert(
            alert_id=f"alt_{uuid.uuid4().hex[:8]}",
            severity=severity,
            component=component,
            reason=reason,
            timestamp=time.time()
        )
        self._alerts.append(alert)
        return alert

    def get_alerts(self) -> List[Alert]:
        return self._alerts.copy()
