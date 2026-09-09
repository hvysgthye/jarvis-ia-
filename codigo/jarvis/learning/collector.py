"""
Recolector de Experiencias y Minador de Patrones (ExperienceCollector, PatternMiner).
Fase IV - Programa D.
"""

import time
import uuid
from typing import Dict, List, Optional
from .contracts import Experience, Pattern
from types import MappingProxyType


class ExperienceCollector:
    """Recolector continuo de experiencias generadas por Misiones."""

    def __init__(self):
        self._experiences: List[Experience] = []

    def record_experience(self, mission_id: str, action_taken: str, success: bool, metrics: Optional[Dict[str, float]] = None) -> Experience:
        exp = Experience(
            experience_id=f"exp_{uuid.uuid4().hex[:8]}",
            workspace_id="default",
            causation_id="unknown",
            correlation_id=mission_id,
            action_taken=action_taken,
            success=success,
            performance_metrics=MappingProxyType(metrics or {}),
            timestamp=time.time()
        )
        self._experiences.append(exp)
        return exp

    def get_experiences(self) -> List[Experience]:
        return self._experiences.copy()


class PatternMiner:
    """Minador autonomo de patrones sobre la base de datos de experiencias."""

    def mine_patterns(self, experiences: List[Experience]) -> List[Pattern]:
        patterns = []
        if len(experiences) >= 2:
            successful_count = sum(1 for e in experiences if e.success)
            ratio = successful_count / len(experiences)
            p = Pattern(
                pattern_id=f"pat_{uuid.uuid4().hex[:8]}",
                workspace_id="default",
                causation_id="unknown",
                correlation_id="unknown",
                pattern_type="HIGH_SUCCESS_STRATEGY" if ratio > 0.7 else "FAILURE_PRONE",
                description=f"Patron extraido con tasa de exito de {ratio*100:.1f}%",
                confidence=0.9,
                source_experience_ids=tuple([e.experience_id for e in experiences])
            )
            patterns.append(p)
        return patterns