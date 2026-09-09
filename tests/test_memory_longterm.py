import unittest
from jarvis.memory.longterm import LongTermMemoryManager, MemoryType

class TestLongTermMemory(unittest.TestCase):
    def test_01_long_term_memory_storage_and_retrieval(self):
        ltm = LongTermMemoryManager()
        ltm.store_memory(MemoryType.SEMANTIC, "test")
        self.assertEqual(len(ltm.retrieve_memories(MemoryType.SEMANTIC)), 1)
