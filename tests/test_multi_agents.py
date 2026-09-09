"""
Pruebas Unitarias de Agentes Especializados (codigo/agents/specialized/).
Fase IV — Programa B.
"""

import sys
import unittest
from pathlib import Path

# Añadir directorio 'codigo' al path
codigo_path = Path(__file__).resolve().parent.parent / "codigo"
if str(codigo_path) not in sys.path:
    sys.path.insert(0, str(codigo_path))

from jarvis.agents.contracts import AgentTaskRequest, ExecutionContext
from jarvis.agents.specialized import (
    AnalysisAgent,
    CodingAgent,
    MemoryAgent,
    PlanningAgent,
    ResearchAgent,
    ValidationAgent,
)


class TestSpecializedAgents(unittest.TestCase):

    def setUp(self):
        self.exec_ctx = ExecutionContext("ws_specialized", "user_1")
        self.task_req = AgentTaskRequest(
            task_id="t_spec_1",
            mission_id="m_spec_1",
            agent_type="specialized",
            objective="Analizar requerimiento",
            execution_context=self.exec_ctx
        )

    def test_01_specialized_agents_instantiation_and_capabilities(self):
        research = ResearchAgent()
        coding = CodingAgent()
        planning = PlanningAgent()
        analysis = AnalysisAgent()
        memory = MemoryAgent()
        validation = ValidationAgent()

        self.assertEqual(research.capability, "research")
        self.assertEqual(coding.capability, "coding")
        self.assertEqual(planning.capability, "planning")
        self.assertEqual(analysis.capability, "analysis")
        self.assertEqual(memory.capability, "memory")
        self.assertEqual(validation.capability, "validation")

    def test_02_specialized_agent_execution(self):
        coding_agent = CodingAgent()
        res = coding_agent.execute_task(self.task_req)
        self.assertTrue(res.success)
        self.assertEqual(res.execution_report.agent_type, "coding")

    def test_03_planning_agent_execution(self):
        planning_agent = PlanningAgent()
        res = planning_agent.execute_task(self.task_req)
        self.assertTrue(res.success)
        self.assertIn("Plan generado", res.summary)

    def test_04_validation_agent_execution(self):
        val_agent = ValidationAgent()
        res = val_agent.execute_task(self.task_req)
        self.assertTrue(res.success)
        self.assertIn("Validación aprobada", res.summary)


if __name__ == "__main__":
    unittest.main()
