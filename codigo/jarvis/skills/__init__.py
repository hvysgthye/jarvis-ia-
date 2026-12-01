"""
Subpaquete de Skills Declarativas de JARVIS IA (Fase E).
"""

from .capability import SkillExecutionCapability
from .contracts import DeclarativeSkillSpec
from .loader import SkillLoader

__all__ = [
    "DeclarativeSkillSpec",
    "SkillLoader",
    "SkillExecutionCapability",
]
