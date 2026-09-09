"""
Pruebas Unitarias de Planificación Adaptativa (codigo/core/adaptive_planner.py).
Fase IV — Programa E.
"""

import sys
import unittest
from pathlib import Path

# Añadir directorio 'codigo' al path
codigo_path = Path(__file__).resolve().parent.parent / "codigo"
if str(codigo_path) not in sys.path:
    sys.path.insert(0, str(codigo_path))

from jarvis.core.adaptive_planner import AdaptiveMissionPlanner
from jarvis.core.contracts import EnrichedContext, IntentType, ParsedIntent


class TestAdaptivePlanning(unittest.TestCase):

    def test_01_adaptive_planner_dag_optimization(self):
        planner = AdaptiveMissionPlanner()
        intent = ParsedIntent(intent_type=IntentType.ACTION_EXECUTION, confidence=0.9, target_capability="coding")
        context = EnrichedContext("ws_opt", "user_1")

        dag = planner.build_mission_dag(intent, context)
        optimized_dag = planner.optimize_dag_parallelism(dag)

        self.assertEqual(len(optimized_dag.nodes), len(dag.nodes))
        self.assertEqual(optimized_dag.mission_id, dag.mission_id)


if __name__ == "__main__":
    unittest.main()
