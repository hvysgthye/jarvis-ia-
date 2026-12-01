"""
Registro explícito y determinista de capacidades.
"""

from typing import Dict
from .base import BaseCapability
from .exceptions import (
    DuplicateCapabilityException,
    InvalidCapabilityNameException,
    UnknownCapabilityException
)


class CapabilityRegistry:
    """
    Registro determinista de capacidades (Fase 3B).
    Garantiza que no hay mutaciones accidentales ni fallbacks automáticos.
    """

    def __init__(self):
        self._capabilities: Dict[str, BaseCapability] = {}

    def register(self, capability: BaseCapability) -> None:
        """Registra una nueva capacidad. Prohíbe sobrescritura."""
        if not capability or not hasattr(capability, 'capability_name'):
            raise InvalidCapabilityNameException("La capacidad provista es nula o inválida.")
            
        name = capability.capability_name
        
        if not name or not isinstance(name, str) or not name.strip():
            raise InvalidCapabilityNameException(f"Nombre de capacidad inválido: '{name}'")
            
        name = name.strip()
        
        if name in self._capabilities:
            raise DuplicateCapabilityException(f"La capacidad '{name}' ya está registrada. Prohibida la sobrescritura silenciosa.")
            
        self._capabilities[name] = capability

    def has_capability(self, capability_name: str) -> bool:
        if not capability_name or not isinstance(capability_name, str):
            return False
        return capability_name.strip() in self._capabilities

    def list_capabilities(self) -> tuple[str, ...]:
        return tuple(sorted(self._capabilities.keys()))

    def resolve(self, capability_name: str) -> BaseCapability:
        """Resuelve una capacidad registrada. Lanza error determinista si no existe."""
        if not capability_name or not isinstance(capability_name, str):
            raise InvalidCapabilityNameException(f"Nombre de capacidad de resolución inválido: '{capability_name}'")
            
        name = capability_name.strip()
        
        if name not in self._capabilities:
            raise UnknownCapabilityException(f"Capacidad '{name}' no encontrada en el CapabilityRegistry.")
            
        return self._capabilities[name]
