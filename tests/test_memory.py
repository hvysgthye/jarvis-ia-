import unittest
import time
from jarvis.memory import MemoryEngine, MemoryType, LifecycleState, EvaluationVerdict
from jarvis.memory.contracts import MemoryQuery

class TestMemoryOfficialPhaseI(unittest.TestCase):
    def setUp(self):
        self.engine = MemoryEngine()

    def test_01_evaluate_and_store_temporal(self):
        res = self.engine.evaluate_and_store("WS1", "Dato util")
        self.assertEqual(res.verdict, EvaluationVerdict.STORE_TEMPORAL)

    def test_02_forget_memory(self):
        res = self.engine.evaluate_and_store("WS1", "olvidame")
        mid = res.proposed_item.memory_id
        self.engine.forget("WS1", mid)
        q = MemoryQuery("WS1", "olvidame")
        items = self.engine.query_context(q).items
        self.assertEqual(len(items), 0)
