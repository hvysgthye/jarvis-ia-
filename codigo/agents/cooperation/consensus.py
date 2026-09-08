"""
Gestor de Consenso Multagente (ConsensusManager).
Fase IV — Programa B.
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass(frozen=True)
class Proposal:
    """Propuesta generada por un agente."""
    proposal_id: str
    agent_id: str
    content: str
    confidence: float


@dataclass(frozen=True)
class Vote:
    """Voto emitido por un agente sobre una propuesta."""
    agent_id: str
    proposal_id: str
    in_favor: bool
    justification: str


@dataclass(frozen=True)
class ConsensusResult:
    """Resultado del proceso de decisión por consenso."""
    consensus_reached: bool
    winning_proposal: Optional[Proposal]
    votes_summary: Dict[str, int]
    reasoning: str


class ConsensusManager:
    """Administrador de debate, votación y mediación entre agentes."""

    def evaluate_proposals(self, proposals: List[Proposal], votes: List[Vote]) -> ConsensusResult:
        if not proposals:
            return ConsensusResult(
                consensus_reached=False,
                winning_proposal=None,
                votes_summary={},
                reasoning="No se presentaron propuestas."
            )

        tally: Dict[str, int] = {p.proposal_id: 0 for p in proposals}
        for v in votes:
            if v.in_favor and v.proposal_id in tally:
                tally[v.proposal_id] += 1

        best_pid = max(tally, key=tally.get)
        winning_prop = next(p for p in proposals if p.proposal_id == best_pid)
        total_votes = len(votes)
        winning_votes = tally[best_pid]

        reached = winning_votes > (total_votes / 2) if total_votes > 0 else True

        return ConsensusResult(
            consensus_reached=reached,
            winning_proposal=winning_prop,
            votes_summary=tally,
            reasoning=f"Propuesta '{winning_prop.proposal_id}' obtuvo {winning_votes} votos."
        )
