"""
Pruebas Unitarias del Ranking e Inteligencia de Herramientas (codigo/agents/tool_intelligence.py).
Fase IV — Programa E.
"""

import sys
import unittest
from pathlib import Path

# Añadir directorio 'codigo' al path
codigo_path = Path(__file__).resolve().parent.parent / "codigo"
if str(codigo_path) not in sys.path:
    sys.path.insert(0, str(codigo_path))

from jarvis.agents.tool_intelligence import ToolMetrics, ToolRanker
from jarvis.agents.tools import ReadFileTool, SearchFilesTool


class TestToolIntelligence(unittest.TestCase):

    def test_01_tool_scoring_and_ranking(self):
        ranker = ToolRanker()
        tool1 = ReadFileTool()
        tool2 = SearchFilesTool()

        # Configurar métricas: tool1 más rápida y confiable
        ranker.register_tool_metrics("read_file", ToolMetrics(latency_ms=5.0, reliability=0.99))
        ranker.register_tool_metrics("search_files", ToolMetrics(latency_ms=50.0, reliability=0.80))

        best = ranker.select_best_tool([tool2, tool1])
        self.assertIsNotNone(best)
        self.assertEqual(best.tool_id, "read_file")


if __name__ == "__main__":
    unittest.main()
