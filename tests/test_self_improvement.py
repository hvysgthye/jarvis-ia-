"""
Pruebas Unitarias del Motor de Automejora y Evaluación (codigo/cognition/improvement.py).
Fase IV — Programa F.
"""

import sys
import unittest
from pathlib import Path

# Añadir directorio 'codigo' al path
codigo_path = Path(__file__).resolve().parent.parent / "codigo"
if str(codigo_path) not in sys.path:
    sys.path.insert(0, str(codigo_path))

from jarvis.cognition.improvement import EvaluationEngine, PromptInterpreter, SelfImprovementEngine


class TestSelfImprovement(unittest.TestCase):

    def test_01_prompt_interpreter(self):
        interpreter = PromptInterpreter()
        res = interpreter.refine_intent("  Investigar arquitectura de memoria   ")
        self.assertEqual(res["refined_prompt"], "Investigar arquitectura de memoria")
        self.assertTrue(res["requires_multi_agent"])

    def test_02_evaluation_engine(self):
        eval_engine = EvaluationEngine()
        eval_res = eval_engine.evaluate_response("Respuesta de alta calidad generada.", 25.0)

        self.assertGreater(eval_res.precision_score, 0.8)
        self.assertGreater(eval_res.satisfaction_score, 0.8)
        self.assertEqual(eval_res.latency_ms, 25.0)

    def test_03_self_improvement_engine_proposals(self):
        imp_engine = SelfImprovementEngine()
        proposals = imp_engine.analyze_and_propose(
            frequent_errors=["Timeout en red"],
            slow_tools=["execute_python"]
        )

        self.assertEqual(len(proposals), 2)
        self.assertTrue(proposals[0].proposal_id.startswith("imp_"))
        self.assertTrue(proposals[0].requires_user_approval)


if __name__ == "__main__":
    unittest.main()
