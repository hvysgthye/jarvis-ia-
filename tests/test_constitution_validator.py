import unittest
import os
from jarvis.bootstrap.constitution_validator import ConstitutionValidator

class TestConstitutionValidator(unittest.TestCase):
    def setUp(self):
        # Usamos el path del proyecto real
        self.base_path = os.path.join(os.path.dirname(__file__), '..')
        self.validator = ConstitutionValidator(base_path=self.base_path)

    def test_01_constitution_passes_clean_codebase(self):
        """Verifica que el codebase actual pase la validación constitucional sin errores."""
        report = self.validator.validate()
        
        # En caso de fallar, imprimimos las violaciones para depuración
        if not report.passed:
            print("Violaciones encontradas:", report.violations)
            
        self.assertTrue(report.passed, f"La validación falló con {len(report.violations)} violaciones.")
        self.assertEqual(len(report.violations), 0)
        self.assertEqual(report.rules_checked, 5)
        self.assertEqual(report.rules_passed, 5)

if __name__ == '__main__':
    unittest.main()
