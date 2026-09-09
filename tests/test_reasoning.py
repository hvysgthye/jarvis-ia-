"""
Pruebas Unitarias del Motor de Razonamiento (codigo/cognition/reasoning.py).
Fase IV — Programa A.
"""

import sys
import unittest
from pathlib import Path

# Añadir directorio 'codigo' al path
codigo_path = Path(__file__).resolve().parent.parent / "codigo"
if str(codigo_path) not in sys.path:
    sys.path.insert(0, str(codigo_path))

from jarvis.cognition import DecisionEngine, GoalAnalyzer, Hypothesis, HypothesisGenerator, ReasoningEngine, StrategySelector


class TestReasoningEngine(unittest.TestCase):

    def test_01_goal_analyzer(self):
        analyzer = GoalAnalyzer()
        res = analyzer.analyze_goal("Investigar arquitectura de memoria a largo plazo")
        self.assertEqual(res["complexity"], "medium")
        self.assertIn("investigar", res["keywords"])

    def test_02_hypothesis_generator_and_selection(self):
        gen = HypothesisGenerator()
        selector = StrategySelector()

        hypotheses = gen.generate_hypotheses({"goal": "Prueba"})
        self.assertGreaterEqual(len(hypotheses), 2)

        best = selector.select_best(hypotheses)
        self.assertIsNotNone(best.description)
        self.assertGreater(best.confidence_score, 0.0)

    def test_03_reasoning_engine_pipeline(self):
        engine = ReasoningEngine()
        plan = engine.execute_reasoning_pipeline("Construir modulo de seguridad")

        self.assertTrue(plan.plan_id.startswith("rplan_"))
        self.assertIsNotNone(plan.selected_hypothesis)
        self.assertGreater(plan.confidence, 0.0)

    def test_04_decision_engine(self):
        dec_engine = DecisionEngine()
        h = Hypothesis("h_test", "Descripcion de prueba", 0.92, ["Paso 1"])
        plan = dec_engine.make_decision(h, "Justificacion de prueba")
        self.assertEqual(plan.confidence, 0.92)

    def test_05_strategy_selector_empty_hypotheses_raises_error(self):
        selector = StrategySelector()
        with self.assertRaises(ValueError):
            selector.select_best([])


if __name__ == "__main__":
    unittest.main()
