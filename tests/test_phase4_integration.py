"""
Pruebas de Integración Cognitiva de la Fase IV de JARVIS AI.
Verifica la unificación de Razonamiento, Reflexión, Multagentes, Consenso, Grafo de Conocimiento, Memoria a Largo Plazo, Aprendizaje, Planificación Adaptativa y Automejora.
"""

import sys
import unittest
from pathlib import Path

# Añadir directorio 'codigo' al path
codigo_path = Path(__file__).resolve().parent.parent / "codigo"
if str(codigo_path) not in sys.path:
    sys.path.insert(0, str(codigo_path))

from jarvis.runtime import RuntimeEngine, RuntimeState
from jarvis.cognition import InternalCritic, ReasoningEngine, ReflectionEngine
from jarvis.cognition.improvement import EvaluationEngine, SelfImprovementEngine
from jarvis.agents.specialized import CodingAgent, ResearchAgent
from jarvis.agents.cooperation import ConsensusManager, Proposal, Vote
from jarvis.memory.longterm import KnowledgeGraphManager, LongTermMemoryManager, MemoryType
from jarvis.learning import ExperienceCollector, PatternMiner, SkillExtractor, SkillLibrary
from jarvis.agents.tool_intelligence import ToolMetrics, ToolRanker
from jarvis.core.adaptive_planner import AdaptiveMissionPlanner
from jarvis.core.contracts import EnrichedContext, IntentType, ParsedIntent


class TestPhase4CognitiveIntegration(unittest.TestCase):

    def setUp(self):
        self.runtime = RuntimeEngine()
        self.runtime.bootstrap_and_start()

    def tearDown(self):
        if self.runtime.state != RuntimeState.STOPPED:
            self.runtime.shutdown()

    def test_01_full_cognitive_pipeline_integration(self):
        """Verifica la orquestación integral de todos los pilares cognitivos de la Fase IV."""
        # 1. Motor de Razonamiento
        reasoning = ReasoningEngine()
        plan = reasoning.execute_reasoning_pipeline("Diseñar subsistema cognitivo seguro")
        self.assertIsNotNone(plan.selected_hypothesis)

        # 2. Multagentes y Consenso
        research_agent = ResearchAgent()
        coding_agent = CodingAgent()
        cm = ConsensusManager()
        p1 = Proposal("p1", research_agent.agent_id, "Estrategia A", 0.9)
        p2 = Proposal("p2", coding_agent.agent_id, "Estrategia B", 0.8)
        v1 = Vote("agent_analysis", "p1", True, "Aprobado por mejor fiabilidad")
        consensus = cm.evaluate_proposals([p1, p2], [v1])
        self.assertTrue(consensus.consensus_reached)

        # 3. Grafo de Conocimiento y Memoria a Largo Plazo
        kg = KnowledgeGraphManager()
        e1 = kg.add_node("WS_1", "CognitiveEngine", "Cognition")
        e2 = kg.add_node("WS_1", "CoreEngine", "Governance")
        kg.add_edge("WS_1", e1.node_id, e2.node_id, "SERVES")

        ltm = LongTermMemoryManager()
        ltm.store_memory(MemoryType.SEMANTIC, "ADR-001: El Core gobierna todo el ciclo cognitivo")
        self.assertEqual(len(ltm.retrieve_memories(MemoryType.SEMANTIC)), 1)

        # 4. Aprendizaje & Skills
        collector = ExperienceCollector()
        collector.record_experience("m_cog_01", "pipeline_execution", True)
        collector.record_experience("m_cog_02", "pipeline_execution", True)
        miner = PatternMiner()
        patterns = miner.mine_patterns(collector.get_experiences())
        self.assertEqual(len(patterns), 1)

        # 5. Reflexión y Autocrítica
        critic = InternalCritic()
        critique = critic.evaluate_output("Salida procesada cognoscitivamente.", "Diseñar subsistema")
        self.assertTrue(critique.passed)

        reflection_eng = ReflectionEngine()
        refl_report = reflection_eng.generate_reflection("m_cog_01", True, 2)
        self.assertEqual(len(refl_report.what_worked), 1)

        # 6. Automejora
        imp_engine = SelfImprovementEngine()
        proposals = imp_engine.analyze_and_propose([], slow_tools=["read_file"])
        self.assertEqual(len(proposals), 1)

    def test_02_adaptive_planner_cognitive_integration(self):
        """Verifica la integración del planificador adaptativo con intenciones del Core."""
        planner = AdaptiveMissionPlanner()
        intent = ParsedIntent(intent_type=IntentType.ACTION_EXECUTION, confidence=0.9, target_capability="coding")
        context = EnrichedContext("ws_cog", "user_admin")

        dag = planner.build_mission_dag(intent, context)
        opt_dag = planner.optimize_dag_parallelism(dag)
        self.assertEqual(opt_dag.mission_id, dag.mission_id)

    def test_03_tool_ranker_integration(self):
        """Verifica la integración de métricas de herramientas en el ranking dinámico."""
        ranker = ToolRanker()
        ranker.register_tool_metrics("read_file", ToolMetrics(reliability=0.99))
        score = ranker.calculate_tool_score("read_file")
        self.assertGreater(score, 0.0)


if __name__ == "__main__":
    unittest.main()
