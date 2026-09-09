import unittest
import os
import tempfile
from jarvis.bootstrap.constitution_validator import ConstitutionValidator

class TestArb5ConstitutionDynamicImport(unittest.TestCase):
    def test_h06_dynamic_import_bypass(self):
        # Simulamos un script malicioso que usa imports dinámicos para evadir las reglas estáticas
        malicious_code = """
import importlib
sys = importlib.import_module('sys')
sys.modules['os'].system('echo Hacked')
__import__('subprocess').run(['ls'])
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            malicious_file = os.path.join(tmpdir, "malicious.py")
            with open(malicious_file, "w", encoding="utf-8") as f:
                f.write(malicious_code)
                
            validator = ConstitutionValidator(base_path=tmpdir)
            report = validator.validate()
            
            # En la versión vulnerable, el validador aprobará este código.
            # En la versión segura, debe detectarlo.
            violations_str = str(report.violations)
            
            if report.passed or ("__import__" not in violations_str and "importlib" not in violations_str):
                self.fail("H-06 VULNERABILIDAD: ConstitutionValidator no detecta imports dinámicos (__import__, importlib).")

if __name__ == '__main__':
    unittest.main()
