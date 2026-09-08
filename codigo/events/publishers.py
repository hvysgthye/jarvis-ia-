"""
Interfaces base para la publicación de eventos.
"""

from abc import ABC, abstractmethod
from .contracts import SystemEvent

class EventPublisher(ABC):
    """
    Contrato oficial para publicar eventos en el sistema.
    """
    
    @abstractmethod
    def publish(self, event: SystemEvent) -> None:
        """Emite un evento al sistema."""
        pass
