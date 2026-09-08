"""
Persistencia de Misiones y Reportes (MissionPersistenceManager).
Fase III — Programa D.
"""

from typing import Any, Dict, List, Optional


class MissionPersistenceManager:
    """Gestor de almacenamiento inmutable de Mission DAGs y MissionReports."""

    def __init__(self):
        self._stored_dags: Dict[str, Any] = {}
        self._stored_reports: Dict[str, Any] = {}

    def save_mission_dag(self, mission_id: str, dag_data: Any) -> None:
        self._stored_dags[mission_id] = dag_data

    def save_mission_report(self, mission_id: str, report_data: Any) -> None:
        self._stored_reports[mission_id] = report_data

    def get_mission_report(self, mission_id: str) -> Optional[Any]:
        return self._stored_reports.get(mission_id)
