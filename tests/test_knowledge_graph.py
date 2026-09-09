import unittest
from jarvis.memory.longterm import KnowledgeGraphManager

class TestKnowledgeGraph(unittest.TestCase):
    def test_01_entities_and_relationships(self):
        kg = KnowledgeGraphManager()
        n1 = kg.add_node("WS_1", "Node1", "Type1")
        n2 = kg.add_node("WS_1", "Node2", "Type2")
        e1 = kg.add_edge("WS_1", n1.node_id, n2.node_id, "CONNECTS")
        self.assertEqual(len(kg.get_nodes("WS_1")), 2)
        self.assertEqual(len(kg.get_edges("WS_1")), 1)

    def test_02_workspace_isolation(self):
        kg = KnowledgeGraphManager()
        n1 = kg.add_node("WS_1", "Node1", "Type1")
        n2 = kg.add_node("WS_2", "Node2", "Type2")
        with self.assertRaises(ValueError):
            kg.add_edge("WS_1", n1.node_id, n2.node_id, "CONNECTS")
