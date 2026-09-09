"""
Contratos inmutables del SystemEventBus.

Define los eventos oficiales del sistema con garantías de deep immutability.
"""

from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Dict, Optional, Mapping

import copy
from .exceptions import InvalidEventPayloadException

def _deep_freeze(obj: Any, visited: Optional[set] = None) -> Any:
    if visited is None:
        visited = set()
    
    obj_id = id(obj)
    if obj_id in visited:
        raise InvalidEventPayloadException("Cyclic reference detected in payload")
        
    try:
        if isinstance(obj, dict):
            visited.add(obj_id)
            res = MappingProxyType({k: _deep_freeze(v, visited.copy()) for k, v in obj.items()})
            return res
        elif isinstance(obj, (list, tuple)):
            visited.add(obj_id)
            return tuple(_deep_freeze(v, visited.copy()) for v in obj)
        elif isinstance(obj, set):
            visited.add(obj_id)
            return frozenset(_deep_freeze(v, visited.copy()) for v in obj)
        elif isinstance(obj, (int, float, str, bool, type(None))):
            return obj
        
        # Protect against unclonable objects like callables or threads
        if callable(obj) or hasattr(obj, '__call__'):
             raise InvalidEventPayloadException("Callable objects are not allowed in payload")
             
        # Reject custom objects that are not natively serializable/immutable
        raise InvalidEventPayloadException(f"Unsupported payload type: {type(obj)}")
    except (TypeError, ValueError, RecursionError) as e:
        if isinstance(e, InvalidEventPayloadException):
            raise
        raise InvalidEventPayloadException(f"Invalid payload content: {e}") from e

@dataclass(frozen=True)
class SystemEvent:
    event_id: str
    timestamp: float
    correlation_id: str
    causation_id: Optional[str]
    aggregate_id: str
    aggregate_type: str
    event_type: str
    payload: Mapping[str, Any]
    metadata: Mapping[str, Any]
    workspace_id: str
    version: str = "1.0.0"

    def __post_init__(self):
        # Deep Immutability defensiva para garantizar protección de estructuras anidadas
        object.__setattr__(self, 'payload', _deep_freeze(self.payload))
        object.__setattr__(self, 'metadata', _deep_freeze(self.metadata))
