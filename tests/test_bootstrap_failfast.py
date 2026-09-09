import unittest
import os
import shutil
from jarvis.runtime.engine import RuntimeEngine
from jarvis.bootstrap.constitution_validator import ConstitutionViolationException
from jarvis.runtime.contracts import RuntimeState

class TestBootstrapFailFast(unittest.TestCase):
    def setUp(self):
        self.temp_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'temp_bootstrap_sandbox')
        os.makedirs(self.temp_dir, exist_ok=True)
        # Create a file that violates the constitution (syntax error)
        with open(os.path.join(self.temp_dir, "bad.py"), "w", encoding="utf-8") as f:
            f.write("def bad_syntax(\n")

    def tearDown(self):
        if os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir)

    def test_bootstrap_violation_never_reaches_ready(self):
        # Override the base_path temporarily inside RuntimeEngine's bootstrap_and_start
        engine = RuntimeEngine()
        
        import jarvis.runtime.engine as rt_engine
        original_init = rt_engine.ConstitutionValidator.__init__
        sandbox_dir = self.temp_dir
        def mocked_init(self, base_path=None):
            original_init(self, base_path=sandbox_dir) # Use our sandbox
        
        rt_engine.ConstitutionValidator.__init__ = mocked_init
        
        try:
            with self.assertRaises(rt_engine.ConstitutionViolationException):
                engine.bootstrap_and_start()
                
            self.assertEqual(engine.state, RuntimeState.STOPPED)
            self.assertNotEqual(engine.state, RuntimeState.READY)
            self.assertNotEqual(engine.state, RuntimeState.RUNNING)
        finally:
            rt_engine.ConstitutionValidator.__init__ = original_init
