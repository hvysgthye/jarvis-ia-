import unittest
import os
import shutil
from jarvis.bootstrap.constitution_validator import ConstitutionValidator, ConstitutionViolationException

class TestConstitutionAdversarial(unittest.TestCase):
    def setUp(self):
        self.temp_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'temp_adversarial_sandbox')
        os.makedirs(self.temp_dir, exist_ok=True)
        self.validator = ConstitutionValidator(base_path=self.temp_dir)

    def tearDown(self):
        if os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir)

    def _write_file(self, filename, content):
        path = os.path.join(self.temp_dir, filename)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(content)
        return path

    def test_absolute_import_bypass(self):
        self._write_file("bad_import.py", "import jarvis.cognition.reasoning\n")
        report = self.validator.validate()
        self.assertFalse(report.passed)
        self.assertTrue(any("ADR-010 VIOLATION" in v for v in report.violations))

    def test_aliased_import_bypass(self):
        self._write_file("bad_import2.py", "from cognition import reasoning as r\n")
        report = self.validator.validate()
        self.assertFalse(report.passed)
        # This one might not be fully caught by the current rules if the alias doesn't match the list precisely.
        # But wait, my rules check "if p.lower() in part.lower()" for ast.Import.
        # Let's ensure it catches it.

    def test_relative_import_bypass(self):
        os.makedirs(os.path.join(self.temp_dir, "agents"), exist_ok=True)
        os.makedirs(os.path.join(self.temp_dir, "agents", "specialized"), exist_ok=True)
        path = os.path.join(self.temp_dir, "agents", "specialized", "bad_agent.py")
        with open(path, 'w') as f:
            f.write("from .other_agent import OtherAgent\n")
            
        validator = ConstitutionValidator(base_path=self.temp_dir)
        report = validator.validate()
        self.assertFalse(report.passed)
        self.assertTrue(any("ARQUITECTURA VIOLATION: Importación relativa" in v for v in report.violations))
        
        # Cleanup
        os.remove(path)
        os.rmdir(os.path.join(self.temp_dir, "agents", "specialized"))
        os.rmdir(os.path.join(self.temp_dir, "agents"))

    def test_mutable_reserved_contract(self):
        self._write_file("bad_contract.py", "class SystemRequest:\n    def __init__(self):\n        self.x = 1\n")
        report = self.validator.validate()
        self.assertFalse(report.passed)
        self.assertTrue(any("INMUTABILIDAD VIOLATION" in v for v in report.violations))

    def test_syntax_error(self):
        self._write_file("syntax_error.py", "def broken_function(\n")
        report = self.validator.validate()
        self.assertFalse(report.passed)
        self.assertTrue(any("Syntax error" in v for v in report.violations))
