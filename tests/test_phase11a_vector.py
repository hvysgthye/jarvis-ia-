import tempfile
import unittest
import os
import uuid
from types import MappingProxyType
from jarvis.memory.persistent_vector_provider import PersistentVectorProvider
from jarvis.memory.embedding import DeterministicEmbeddingProvider
from jarvis.memory.contracts import MemoryItem, MemoryType
from jarvis.events.exceptions import WorkspaceAccessDeniedException
from jarvis.events.workspace_registry import WorkspaceRegistry

class TestPhase11AVectorPersistence(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, "test.db")
            
        WorkspaceRegistry._authorized_workspaces.add("ws_test")
        WorkspaceRegistry._authorized_workspaces.add("ws_other")

    def tearDown(self):
        try:
            if hasattr(self, "store1"):
                self.store1.close()
            if hasattr(self, "store2"):
                self.store2.close()
            if hasattr(self, "store"):
                self.store.close()
            if hasattr(self, "provider1"):
                self.provider1.close()
            if hasattr(self, "provider2"):
                self.provider2.close()
            if hasattr(self, "provider"):
                self.provider.close()
        except Exception:
            pass
        if hasattr(self, "temp_dir"):
            try:
                self.temp_dir.cleanup()
            except Exception:
                pass


    def test_f11_d_vector_persistence(self):
        emb_prov = DeterministicEmbeddingProvider()
        self.provider1 = PersistentVectorProvider(emb_prov, self.db_path)
        
        item = MemoryItem(
            memory_id="mem_1",
            workspace_id="ws_test",
            memory_type=MemoryType.SEMANTIC,
            content="Hello world",
            tags=("test",),
            metadata=MappingProxyType({"key": "val"}),
            timestamp=10.0
        )
        self.provider1.save(item)
        
        del self.provider1
        
        self.provider2 = PersistentVectorProvider(emb_prov, self.db_path)
        recovered = self.provider2.get_by_id("ws_test", "mem_1")
        
        self.assertIsNotNone(recovered)
        self.assertEqual(recovered.memory_id, "mem_1")
        self.assertEqual(recovered.content, "Hello world")
        self.assertEqual(recovered.memory_type, MemoryType.SEMANTIC)
        self.assertEqual(recovered.tags, ("test",))
        self.assertEqual(recovered.metadata["key"], "val")
        
        res = self.provider2.search_similar("ws_test", "Hello world", threshold=0.9)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0].memory_id, "mem_1")

    def test_f11_e_vector_workspace_isolation(self):
        emb_prov = DeterministicEmbeddingProvider()
        self.provider = PersistentVectorProvider(emb_prov, self.db_path)
        
        item1 = MemoryItem(memory_id="mem_1", workspace_id="ws_test", memory_type=MemoryType.SEMANTIC, content="hello", tags=(), metadata=MappingProxyType({}), timestamp=1.0)
        item2 = MemoryItem(memory_id="mem_2", workspace_id="ws_other", memory_type=MemoryType.SEMANTIC, content="hello", tags=(), metadata=MappingProxyType({}), timestamp=2.0)
        
        self.provider.save(item1)
        self.provider.save(item2)
        
        # Isolation in get_by_id
        self.assertIsNone(self.provider.get_by_id("ws_test", "mem_2"))
        
        # Isolation in search
        res = self.provider.search_similar("ws_test", "hello", threshold=0.9)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0].memory_id, "mem_1")

        with self.assertRaises(WorkspaceAccessDeniedException):
            self.provider.search_similar(None, "hello")

if __name__ == '__main__':
    unittest.main()