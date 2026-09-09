"""
Pruebas Unitarias del Motor de Reflexión y Autocrítica (codigo/cognition/reflection.py).
Fase IV — Programa A.
"""

import sys
import unittest
from pathlib import Path

# Añadir directorio 'codigo' al path
codigo_path = Path(__file__).resolve().parent.parent / "codigo"
if str(codigo_path) not in sys.path:
    sys.path.insert(0, str(codigo_path))

from jarvis.cognition import InternalCritic, ReflectionEngine


class TestReflectionEngine(unittest.TestCase):

    def test_01_internal_critic_evaluation(self):
        critic = InternalCritic()
        res_pass = critic.evaluate_output("Respuesta detallada y coherente del sistema.", "Goal 1")
        self.assertTrue(res_pass.passed)
        self.assertGreater(res_pass.quality_score, 0.5)

        res_fail = critic.evaluate_output("", "Goal 1")
        self.assertFalse(res_fail.passed)

    def test_02_reflection_engine_retrospective(self):
        reflection = ReflectionEngine()
        report = reflection.generate_reflection("m_001", success=True, execution_steps_count=3)

        self.assertTrue(report.reflection_id.startswith("refl_"))
        self.assertGreater(len(report.what_worked), 0)
        self.assertEqual(len(report.what_failed), 0)

    def test_03_reflection_engine_failed_retrospective(self):
        reflection = ReflectionEngine()
        report = reflection.generate_reflection("m_002", success=False, execution_steps_count=1)

        self.assertEqual(len(report.what_failed), 1)
        self.assertGreater(len(report.improvements_suggested), 0)

    def test_04_reflection_engine_high_step_count_improvement(self):
        reflection = ReflectionEngine()
        report = reflection.generate_reflection("m_003", success=True, execution_steps_count=10)

        self.assertIn("Optimizar plan de pasos para reducir latencia.", report.improvements_suggested)


if __name__ == "__main__":
    unittest.main()
