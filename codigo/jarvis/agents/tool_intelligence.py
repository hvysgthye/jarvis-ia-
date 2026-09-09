"""
Inteligencia y Selección Dinámica de Herramientas (ToolMetrics, ToolRanker).
Fase IV — Programa E.
"""

from dataclasses import dataclass
from typing import Dict, List, Optional
from jarvis.agents.tool_registry import BaseTool


@dataclass(frozen=True)
class ToolMetrics:
    """Métricas operacionales históricas de una herramienta."""
    cost: float = 0.0
    latency_ms: float = 10.0
    reliability: float = 1.0  # 0.0 a 1.0
    failure_rate: float = 0.0
    historical_success_count: int = 10


class ToolRanker:
    """Evaluador y ranking inteligente de herramientas para seleccionar la óptima."""

    def __init__(self):
        self._metrics_map: Dict[str, ToolMetrics] = {}

    def register_tool_metrics(self, tool_id: str, metrics: ToolMetrics) -> None:
        self._metrics_map[tool_id] = metrics

    def calculate_tool_score(self, tool_id: str) -> float:
        m = self._metrics_map.get(tool_id, ToolMetrics())
        # Fórmula de ToolScore: mayor fiabilidad, menor latencia y menor tasa de fallo
        score = (m.reliability * 100.0) - (m.failure_rate * 50.0) - (m.latency_ms * 0.1) - (m.cost * 10.0)
        return score

    def rank_tools(self, tools: List[BaseTool]) -> List[BaseTool]:
        return sorted(tools, key=lambda t: self.calculate_tool_score(t.tool_id), reverse=True)

    def select_best_tool(self, tools: List[BaseTool]) -> Optional[BaseTool]:
        ranked = self.rank_tools(tools)
        return ranked[0] if ranked else None
