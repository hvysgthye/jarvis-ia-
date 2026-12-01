"""
Contratos inmutables para Skills declarativas de JARVIS IA (Fase E).
"""

from dataclasses import dataclass
from typing import Optional, Tuple


@dataclass(frozen=True)
class DeclarativeSkillSpec:
    """Definición inmutable de una Skill cargada desde SKILL.md."""

    skill_id: str
    name: str
    description: str
    instructions: str
    allowed_tools: Tuple[str, ...] = ()
    requires_confirmation: bool = False
    source_path: Optional[str] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "allowed_tools", tuple(self.allowed_tools or ()))
