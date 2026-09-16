"""
Almacn de eventos (EventStore).

Responsable de persistir (en memoria por ahora) los eventos del sistema
para auditora y replay.
"""

import abc
from typing import List, Optional
import warnings
from .contracts import SystemEvent
from .exceptions import WorkspaceAccessDeniedException
from .workspace_registry import WorkspaceRegistry

class EventStore(abc.ABC):
    """Interfaz para almacenamiento persistente de eventos."""

    @abc.abstractmethod
    def append(self, event: SystemEvent) -> None:
        pass

    @abc.abstractmethod
    def persist_security_alert(self, event: SystemEvent) -> None:
        pass

    @abc.abstractmethod
    def get(self, event_id: str, workspace_id: Optional[str] = None) -> Optional[SystemEvent]:
        pass

    @abc.abstractmethod
    def list(self, workspace_id: Optional[str] = None) -> List[SystemEvent]:
        pass

    @abc.abstractmethod
    def query(self, event_type: str, workspace_id: Optional[str] = None) -> List[SystemEvent]:
        pass

    @abc.abstractmethod
    def check_correlation_exists(self, correlation_id: str) -> bool:
        pass

    @abc.abstractmethod
    def get_events_by_correlation(self, correlation_id: str, workspace_id: str) -> List[SystemEvent]:
        pass


class InMemoryEventStore(EventStore):
    """Implementacin de referencia en memoria con aislamiento estricto por workspace."""

    def __init__(self):
        self._events: List[SystemEvent] = []

    def _validate_workspace(self, workspace_id: Optional[str]) -> None:
        if workspace_id is None:
            raise WorkspaceAccessDeniedException("WORKSPACE MISSING: Contexto de aislamiento no provedo. No se permite fallback a 'default'.")
        if not isinstance(workspace_id, str):
            raise WorkspaceAccessDeniedException("WORKSPACE INVALID: El tipo de workspace_id debe ser str.")
        if not workspace_id.strip():
            raise WorkspaceAccessDeniedException("WORKSPACE INVALID: Contexto de aislamiento no puede estar vaco o contener solo espacios.")
        if not WorkspaceRegistry.is_authorized(workspace_id):
            raise WorkspaceAccessDeniedException(f"WORKSPACE ACCESS DENIED: Fallback o bypass '{workspace_id}' est estrictamente prohibido. No est en la whitelist.")

    def persist_security_alert(self, event: SystemEvent) -> None:
        if event.event_type != 'SecurityAlert':
            raise ValueError('Only SecurityAlert events are allowed via this bypass.')
        if any(e.event_id == event.event_id for e in self._events):
            from .exceptions import EventAlreadyExistsException
            raise EventAlreadyExistsException(f'El evento {event.event_id} ya existe en el repositorio en memoria.')
        self._events.append(event)

    def append(self, event: SystemEvent) -> None:
        """Agrega un evento verificando invariantes."""
        self._validate_workspace(event.workspace_id)
        if any(e.event_id == event.event_id for e in self._events):
            from .exceptions import EventAlreadyExistsException
            raise EventAlreadyExistsException(f"El evento {event.event_id} ya existe en el repositorio en memoria.")
        
        self._events.append(event)

    def get(self, event_id: str, workspace_id: Optional[str] = None) -> Optional[SystemEvent]:
        self._validate_workspace(workspace_id)
            
        for e in self._events:
            if e.event_id == event_id and e.workspace_id == workspace_id:
                return e
        return None

    def list(self, workspace_id: Optional[str] = None) -> List[SystemEvent]:
        self._validate_workspace(workspace_id)
            
        return [e for e in self._events if e.workspace_id == workspace_id]

    def query(self, event_type: str, workspace_id: Optional[str] = None) -> List[SystemEvent]:
        self._validate_workspace(workspace_id)
            
        return [e for e in self._events if e.event_type == event_type and e.workspace_id == workspace_id]

    def check_correlation_exists(self, correlation_id: str) -> bool:
        return any(e.correlation_id == correlation_id for e in self._events)

    def get_events_by_correlation(self, correlation_id: str, workspace_id: str) -> List[SystemEvent]:
        self._validate_workspace(workspace_id)
        events = [e for e in self._events if e.correlation_id == correlation_id and e.workspace_id == workspace_id]
        events.sort(key=lambda x: x.timestamp)
        return events