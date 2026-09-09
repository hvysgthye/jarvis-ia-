import unittest
import dataclasses
from unittest.mock import patch, MagicMock

from jarvis.bootstrap.container import DependencyContainer
from jarvis.memory.contracts import MemoryType, MemoryItem, KnowledgeNode, KnowledgeEdge, MemoryQuery
from jarvis.core.contracts import CoreRequest

from jarvis.events.workspace_registry import WorkspaceRegistry

class TestPhase5Memory(unittest.TestCase):
    def setUp(self):
        # Autorizar workspaces para evitar WorkspaceAccessDeniedException
        self.test_workspaces = ["WS1", "WS_A", "WS_B", "WS_TARGET", "WS_HACKER", "WS_E", "WS_F", "WS_G", "WS_H", "WS_EMPTY", "WS_J", "WS_C", "WS_D", "WS_VICTIM"]
        for ws in self.test_workspaces:
            WorkspaceRegistry.register(ws)
            
        self.container = DependencyContainer.build_default()
        self.core = self.container.resolve("CoreEngine")
        self.memory_engine = self.container.resolve("MemoryEngine")
        self.bus = self.container.resolve("SystemEventBus")
        self.core.start()

    def tearDown(self):
        self.core.shutdown()
        for ws in self.test_workspaces:
            WorkspaceRegistry._authorized_workspaces.discard(ws)

    # F5-A Immutability
    def test_f5_a_contract_immutability(self):
        item = MemoryItem(memory_id="1", workspace_id="A", memory_type=MemoryType.TEMPORAL, content="test")
        with self.assertRaises(dataclasses.FrozenInstanceError):
            item.content = "hacked"
        node = KnowledgeNode(node_id="1", workspace_id="A", name="User", category="PERSON")
        with self.assertRaises(dataclasses.FrozenInstanceError):
            node.name = "Hacker"

    # F5-B Memory Write
    def test_f5_b_memory_write(self):
        res = self.memory_engine.evaluate_and_store("WS1", "El usuario prefiere Python")
        self.assertEqual(res.verdict.name, "STORE_TEMPORAL")
        q = MemoryQuery(workspace_id="WS1", query_text="Python")
        ret = self.memory_engine.query_context(q)
        self.assertEqual(len(ret.items), 1)

    # F5-C Workspace Isolation
    def test_f5_c_workspace_isolation(self):
        self.memory_engine.evaluate_and_store("WS_A", "Dato de A")
        self.memory_engine.evaluate_and_store("WS_B", "Dato de B")
        q_a = MemoryQuery(workspace_id="WS_A", query_text="Dato")
        res_a = self.memory_engine.query_context(q_a)
        self.assertTrue(all("Dato de A" in it.content for it in res_a.items))
        self.assertFalse(any("Dato de B" in it.content for it in res_a.items))

    # F5-D Cross Workspace Attack
    def test_f5_d_cross_workspace_attack(self):
        self.memory_engine.evaluate_and_store("WS_TARGET", "Secret de Target")
        q_hacker = MemoryQuery(workspace_id="WS_HACKER", query_text="Secret de Target")
        res_hacker = self.memory_engine.query_context(q_hacker)
        self.assertEqual(len(res_hacker.items), 0)

    # F5-E Context Retrieval
    def test_f5_e_context_retrieval(self):
        self.memory_engine.evaluate_and_store("WS_E", "Contexto historico 123")
        req = CoreRequest(request_id="r1", workspace_id="WS_E", user_id="u1", message="haz algo con 123")
        res = self.core.process(req)
        self.assertIsNotNone(res)

    # F5-F Irrelevant Memory
    def test_f5_f_irrelevant_memory(self):
        self.memory_engine.evaluate_and_store("WS_F", "Memoria irrelevant zzzzz")
        q = MemoryQuery(workspace_id="WS_F", query_text="Totalmente distinto")
        res = self.memory_engine.query_context(q)
        self.assertEqual(len(res.items), 0)

    # F5-G Event Driven Write
    def test_f5_g_event_driven_write(self):
        from jarvis.events.contracts import SystemEvent
        import time
        import uuid
        evt = SystemEvent(
            event_id=f"evt_{uuid.uuid4().hex[:8]}",
            timestamp=time.time(),
            correlation_id="corr1",
            causation_id="cause1",
            aggregate_id="agent1",
            aggregate_type="AgentEngine",
            event_type="AgentCompleted",
            payload={"output": "Agente logro configurar la DB"},
            metadata={},
            workspace_id="WS_G"
        )
        self.bus.publish(evt)
        # Give subscriber a moment to process the event
        time.sleep(0.1)
        q = MemoryQuery(workspace_id="WS_G", query_text="configurar DB", causation_id="cause1")
        res = self.memory_engine.query_context(q)
        self.assertEqual(len(res.items), 1)

    # F5-H Secret Isolation
    def test_f5_h_secret_isolation(self):
        res = self.memory_engine.evaluate_and_store("WS_H", "mi api_key: 123456")
        self.assertEqual(res.verdict.name, "DISCARD")
        q = MemoryQuery(workspace_id="WS_H", query_text="api_key")
        self.assertEqual(len(self.memory_engine.query_context(q).items), 0)

    # F5-I Empty Memory
    def test_f5_i_empty_memory(self):
        q = MemoryQuery(workspace_id="WS_EMPTY", query_text="hola")
        res = self.memory_engine.query_context(q)
        self.assertEqual(len(res.items), 0)

    # F5-J Persistence Failure
    @patch('jarvis.memory.provider.InMemoryStorageProvider.list_by_workspace')
    def test_f5_j_persistence_failure(self, mock_list):
        mock_list.side_effect = Exception("Storage offline")
        req = CoreRequest(request_id="r_j", workspace_id="WS_J", user_id="u1", message="haz algo")
        res = self.core.process(req)
        self.assertIsNotNone(res)

    # F5-K Anti-Tautology Workspace
    def test_f5_k_anti_tautology_workspace(self):
        # Insertamos en B y leemos en A
        self.memory_engine.evaluate_and_store("WS_B", "Data for B")
        q = MemoryQuery(workspace_id="WS_A", query_text="Data")
        res = self.memory_engine.query_context(q)
        for item in res.items:
            self.assertEqual(item.workspace_id, q.workspace_id, "Contaminacion de workspace_id detectada")

    # F5-L Anti-Tautology Retrieval
    def test_f5_l_anti_tautology_retrieval(self):
        # Insertamos una entidad en WS_C y tratamos de crear un relation en WS_D a WS_C
        node = self.memory_engine.graph.add_node("WS_C", "SecretNode", "SECRET")
        with self.assertRaises(ValueError):
            self.memory_engine.graph.add_edge("WS_D", node.node_id, "other_id", "DEPENDS_ON")
