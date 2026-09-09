import unittest
import ast
import tempfile
import os
from jarvis.bootstrap.constitution_validator import ConstitutionValidator, ConstitutionViolationException

class TestArb6ConstitutionDynamicBypass(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.validator = ConstitutionValidator(base_path=self.temp_dir)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.temp_dir)

    def write_test_file(self, filename, content):
        path = os.path.join(self.temp_dir, filename)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
        return path

    def test_h06_detects_exec_import(self):
        content = 'exec("import jarvis.cognition.engine")\n'
        path = self.write_test_file("test_exec.py", content)
        self.validator._violations.clear()
        self.validator._validate_dynamic_imports()
        self.assertGreater(len(self.validator._violations), 0, "VULNERABILITY: exec bypass not detected")

    def test_h06_detects_eval_import(self):
        content = 'eval("__import__(\'codigo.cognition.engine\')")\n'
        path = self.write_test_file("test_eval.py", content)
        self.validator._violations.clear()
        self.validator._validate_dynamic_imports()
        self.assertGreater(len(self.validator._violations), 0, "VULNERABILITY: eval bypass not detected")

    def test_h06_detects_getattr_import(self):
        content = 'getattr(__builtins__, "__import__")("codigo.cognition.engine")\n'
        path = self.write_test_file("test_getattr.py", content)
        self.validator._violations.clear()
        self.validator._validate_dynamic_imports()
        self.assertGreater(len(self.validator._violations), 0, "VULNERABILITY: getattr bypass not detected")

    def test_h06_detects_importlib_import_module(self):
        content = 'import importlib as x\nx.import_module("codigo.cognition.engine")\n'
        path = self.write_test_file("test_importlib.py", content)
        self.validator._violations.clear()
        self.validator._validate_dynamic_imports()
        self.assertGreater(len(self.validator._violations), 0, "VULNERABILITY: importlib bypass not detected")

if __name__ == '__main__':
    unittest.main()
