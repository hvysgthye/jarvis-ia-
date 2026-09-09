import unittest
import tempfile
import os
from jarvis.bootstrap.constitution_validator import ConstitutionValidator, ConstitutionViolationException

class TestArb6ConstitutionImmutabilityBypass(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.validator = ConstitutionValidator(base_path=self.temp_dir)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.temp_dir)

    def write_test_file(self, filename, content):
        path = os.path.join(self.temp_dir, filename)
        # Create subdirs if necessary
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
        return path

    def test_h09_detects_deceptive_suffix_in_contracts(self):
        content = '''from dataclasses import dataclass
@dataclass
class DynamicDataReq:
    pass
'''
        # It's in a contracts.py file!
        path = self.write_test_file("codigo/core/contracts.py", content)
        self.validator._violations.clear()
        self.validator._validate_immutability()
        self.assertGreater(len(self.validator._violations), 0, "VULNERABILITY: Non-frozen dataclass in contracts.py allowed because of deceptive suffix!")

    def test_h09_detects_dynamic_type_creation(self):
        content = '''
DynamicReq = type("DynamicReq", (object,), {})
'''
        path = self.write_test_file("codigo/core/contracts.py", content)
        self.validator._violations.clear()
        self.validator._validate_dynamic_imports() # or wherever we check type()
        self.assertGreater(len(self.validator._violations), 0, "VULNERABILITY: Dynamic class creation via type() allowed!")

if __name__ == '__main__':
    unittest.main()
