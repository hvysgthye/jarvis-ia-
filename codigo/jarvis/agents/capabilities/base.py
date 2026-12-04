"""
Contrato base para las capacidades de la Capability Layer.
"""

from abc import ABC, abstractmethod
from jarvis.agents.contracts import AgentTaskRequest
from .contracts import CapabilityResult


class BaseCapability(ABC):
    """
    Abstracción base para una capability de IA o infraestructura (Fase 3B).
    Garantiza aislamiento: recibe solo el request y devuelve un resultado estructurado.
    """

    @property
    @abstractmethod
    def capability_name(self) -> str:
        """Identidad estable de la capability (Ej. 'MISSION_HEALTH_CHECK')."""
        pass

    @property
    def requires_confirmation(self) -> bool:
        return False

    def confirmation_required(self, request: AgentTaskRequest) -> bool:
        """Permite confirmación granular ADR-002 por acción (lectura libre vs escritura protegida)."""
        return bool(self.requires_confirmation)

    @abstractmethod
    def execute(self, request: AgentTaskRequest) -> CapabilityResult:
        """
        Ejecuta la capability de forma determinista.
        PROHIBIDO:
        - Acceder al EventStore, EventBus o CoreEngine.
        - Ocultar errores silenciosamente.
        - Retornar success=True en caso de falla.
        """
        pass
