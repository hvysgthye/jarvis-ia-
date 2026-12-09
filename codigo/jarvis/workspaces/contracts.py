"""
Contratos Inmutables de Identidad Soberana y Contexto de Proyecto (ADR-018, CONST-002).
"""

from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping, Optional, Tuple


class EpistemicStance(Enum):
    CONSTRUCTIVE_CHALLENGER = "constructive_challenger"
    COLLABORATIVE = "collaborative"
    ANALYTICAL = "analytical"


@dataclass(frozen=True)
class UserCognitiveProfile:
    workspace_id: str
    user_id: str
    display_name: str
    epistemic_stance: EpistemicStance = EpistemicStance.CONSTRUCTIVE_CHALLENGER
    preferred_language: str = "es"
    communication_style: str = "concise_technical"
    core_values: Tuple[str, ...] = field(default_factory=tuple)
    active_constraints: Tuple[str, ...] = field(default_factory=tuple)
    require_fact_inference_proposal: bool = True
    metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))
    updated_at: float = 0.0


@dataclass(frozen=True)
class ProjectContext:
    project_id: str
    workspace_id: str
    user_id: str
    name: str
    mission_summary: str
    current_phase: str = ""
    key_invariants: Tuple[str, ...] = field(default_factory=tuple)
    active_goals: Tuple[str, ...] = field(default_factory=tuple)
    tags: Tuple[str, ...] = field(default_factory=tuple)
    is_active: bool = False
    metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))
    updated_at: float = 0.0


@dataclass(frozen=True)
class AssembledIdentityEnvelope:
    workspace_id: str
    user_id: str
    profile: Optional[UserCognitiveProfile]
    active_project: Optional[ProjectContext]
    epistemic_stance: EpistemicStance
    require_fact_inference_proposal: bool
    prompt_block: str
    assembled_at: float
