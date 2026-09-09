"""
Pruebas Unitarias del Motor de Aprendizaje (codigo/learning/).
Fase IV — Programa D.
"""

import sys
import unittest
from pathlib import Path

# Añadir directorio 'codigo' al path
codigo_path = Path(__file__).resolve().parent.parent / "codigo"
if str(codigo_path) not in sys.path:
    sys.path.insert(0, str(codigo_path))

from jarvis.learning import (
    ExperienceCollector,
    PatternMiner,
    PolicyOptimizer,
    SkillExtractor,
    SkillLibrary,
)


class TestLearningEngine(unittest.TestCase):

    def test_01_experience_collection_and_pattern_mining(self):
        collector = ExperienceCollector()
        collector.record_experience("m_01", "exec_tool", True)
        collector.record_experience("m_02", "exec_tool", True)

        experiences = collector.get_experiences()
        self.assertEqual(len(experiences), 2)

        miner = PatternMiner()
        patterns = miner.mine_patterns(experiences)
        self.assertEqual(len(patterns), 1)
        self.assertEqual(patterns[0].pattern_type, "HIGH_SUCCESS_STRATEGY")

    def test_02_skill_extraction_and_library(self):
        miner = PatternMiner()
        collector = ExperienceCollector()
        collector.record_experience("m_01", "search", True)
        collector.record_experience("m_02", "search", True)

        pattern = miner.mine_patterns(collector.get_experiences())[0]

        extractor = SkillExtractor()
        skill = extractor.extract_skill(pattern, "Cómo investigar", ["Buscar", "Sintetizar"])

        lib = SkillLibrary()
        lib.register_skill(skill)

        found = lib.find_skill_by_name("Cómo investigar")
        self.assertIsNotNone(found)
        self.assertEqual(len(found.steps), 2)

    def test_03_policy_optimizer(self):
        opt = PolicyOptimizer()
        updated = opt.optimize_policy({"max_retries": 3, "backoff_factor": 2.0}, success_rate=0.5)
        self.assertEqual(updated["max_retries"], 4)

    def test_04_skill_library_not_found(self):
        lib = SkillLibrary()
        self.assertIsNone(lib.find_skill_by_name("NonExistentSkill"))

    def test_05_policy_optimizer_high_success_rate(self):
        opt = PolicyOptimizer()
        current = {"max_retries": 3, "backoff_factor": 2.0}
        updated = opt.optimize_policy(current, success_rate=0.95)
        self.assertEqual(updated, current)


if __name__ == "__main__":
    unittest.main()
