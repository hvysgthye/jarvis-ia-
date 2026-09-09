"""
Pruebas Unitarias del Motor de Consenso (codigo/agents/cooperation/consensus.py).
Fase IV — Programa B.
"""

import sys
import unittest
from pathlib import Path

# Añadir directorio 'codigo' al path
codigo_path = Path(__file__).resolve().parent.parent / "codigo"
if str(codigo_path) not in sys.path:
    sys.path.insert(0, str(codigo_path))

from jarvis.agents.cooperation import ConsensusManager, Proposal, Vote


class TestConsensusManager(unittest.TestCase):

    def test_01_consensus_majority_vote(self):
        cm = ConsensusManager()
        p1 = Proposal("prop_1", "agent_research", "Usar busqueda directa", 0.9)
        p2 = Proposal("prop_2", "agent_coding", "Generar codigo primero", 0.7)

        v1 = Vote("agent_analysis", "prop_1", True, "Mayor efectividad demostrada")
        v2 = Vote("agent_validation", "prop_1", True, "Coincido con analisis")
        v3 = Vote("agent_coding", "prop_2", True, "Prefiero enfoque directo")

        res = cm.evaluate_proposals([p1, p2], [v1, v2, v3])
        self.assertTrue(res.consensus_reached)
        self.assertEqual(res.winning_proposal.proposal_id, "prop_1")

    def test_02_empty_proposals(self):
        cm = ConsensusManager()
        res = cm.evaluate_proposals([], [])
        self.assertFalse(res.consensus_reached)
        self.assertIsNone(res.winning_proposal)


if __name__ == "__main__":
    unittest.main()
