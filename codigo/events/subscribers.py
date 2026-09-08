"""
Interfaces base para los suscriptores del SystemEventBus.
"""

from abc import ABC, abstractmethod
from enum import Enum
from .contracts import SystemEvent

class SubscriberPool(Enum):
    FAST = "fast"
    IO_BOUND = "io_bound" 
    CPU_BOUND = "cpu_bound"

class EventSubscriber(ABC):
    """
    Contrato oficial para cualquier componente que desee suscribirse a eventos.
    """
    
    @property
    def pool_type(self) -> SubscriberPool:
        """Determina el pool de ejecucion. Por defecto es FAST (inline)."""
        return SubscriberPool.FAST
        
    @abstractmethod
    def handle_event(self, event: SystemEvent) -> None:
        """
        Procesa un evento de forma sincronica dentro del pool asignado.
        El SystemEventBus aislar excepciones generadas aqui.
        """
        pass