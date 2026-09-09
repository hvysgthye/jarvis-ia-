"""
Extractor y Libreria de Skills (SkillExtractor, SkillLibrary).
Fase IV - Programa D.
"""

import uuid
from typing import Dict, List, Optional
from .contracts import Pattern, Skill


class SkillExtractor:
    """Extrae habilidades ejecutables a partir de un Patron de alta confianza."""

    def extract_skill(self, pattern: Pattern, skill_name: str, steps: List[str]) -> Skill:
        return Skill(
            skill_id=f"sk_{uuid.uuid4().hex[:8]}",
            workspace_id=pattern.workspace_id,
            causation_id=pattern.causation_id,
            correlation_id=pattern.correlation_id,
            name=skill_name,
            description=f"Skill extraida del patron '{pattern.pattern_id}'",
            steps=tuple(steps),
            source_pattern_id=pattern.pattern_id
        )


class SkillLibrary:
    """Repositorio de Skills aprendidas para uso del Swarm."""

    def __init__(self):
        self._skills: Dict[str, Skill] = {}

    def register_skill(self, skill: Skill):
        self._skills[skill.skill_id] = skill

    def get_skill(self, skill_id: str) -> Optional[Skill]:
        return self._skills.get(skill_id)

    def find_skill_by_name(self, name_query: str) -> Optional[Skill]:
        for s in self._skills.values():
            if name_query.lower() in s.name.lower():
                return s
        return None