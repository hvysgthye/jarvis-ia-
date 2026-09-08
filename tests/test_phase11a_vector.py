import unittest
import os
import uuid
from types import MappingProxyType
from memory.persistent_vector_provider import PersistentVectorProvider
from memory.embedding import DeterministicEmbeddingProvider
from memory.contracts import MemoryItem, MemoryType
from events.exceptions import WorkspaceAccessDeniedException
from events.workspace_registry import WorkspaceRegistry

class TestPhase11AVectorPersistence(unittest.TestCase):
    def setUp(self):
        self.db_path = f"test_vector_{uuid.uuid4().hex}.db"
        if os.path.exists(self.db_path):
            os.remove(self.db_path)
            
        WorkspaceRegistry._authorized_workspaces.add("ws_test")
        WorkspaceRegistry._authorized_workspaces.add("ws_other")

    def tearDown(self):
        if os.path.exists(self.db_path):
            try:
                os.remove(self.db_path)
            except:
                pass

    def test_f11_d_vector_persistence(self):
        emb_prov = DeterministicEmbeddingProvider()
        provider1 = PersistentVectorProvider(emb_prov, self.db_path)
        
        item = MemoryItem(
            memory_id="mem_1",
            workspace_id="ws_test",
            memory_type=MemoryType.SEMANTIC,
            content="Hello world",
            tags=("test",),
            metadata=MappingProxyType({"key": "val"}),
            timestamp=10.0
        )
        provider1.save(item)
        
        del provider1
        
        provider2 = PersistentVectorProvider(emb_prov, self.db_path)
        recovered = provider2.get_by_id("ws_test", "mem_1")
        
        self.assertIsNotNone(recovered)
        self.assertEqual(recovered.memory_id, "mem_1")
        self.assertEqual(recovered.content, "Hello world")
        self.assertEqual(recovered.memory_type, MemoryType.SEMANTIC)
        self.assertEqual(recovered.tags, ("test",))
        self.assertEqual(recovered.metadata["key"], "val")
        
        res = provider2.search_similar("ws_test", "Hello world", threshold=0.9)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0].memory_id, "mem_1")

    def test_f11_e_vector_workspace_isolation(self):
        emb_prov = DeterministicEmbeddingProvider()
        provider = PersistentVectorProvider(emb_prov, self.db_path)
        
        item1 = MemoryItem(memory_id="mem_1", workspace_id="ws_test", memory_type=MemoryType.SEMANTIC, content="hello", tags=(), metadata=MappingProxyType({}), timestamp=1.0)
        item2 = MemoryItem(memory_id="mem_2", workspace_id="ws_other", memory_type=MemoryType.SEMANTIC, content="hello", tags=(), metadata=MappingProxyType({}), timestamp=2.0)
        
        provider.save(item1)
        provider.save(item2)
        
        # Isolation in get_by_id
        self.assertIsNone(provider.get_by_id("ws_test", "mem_2"))
        
        # Isolation in search
        res = provider.search_similar("ws_test", "hello", threshold=0.9)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0].memory_id, "mem_1")

        with self.assertRaises(WorkspaceAccessDeniedException):
            provider.search_similar(None, "hello")

if __name__ == '__main__':
    unittest.main()