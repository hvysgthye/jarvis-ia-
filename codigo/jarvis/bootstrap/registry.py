"""
Registro de Scopes y Especificaciones de Componentes para el DependencyContainer.

Responsabilidades:
- Definir el Enum Scope (SINGLETON, TRANSIENT) y las estructuras de registro.

Dependencias Permitidas:
- enum, dataclasses y typing nativos de Python.
"""

from dataclasses import dataclass
from enum import Enum, auto
from typing import Any, Callable, Optional


class Scope(Enum):
    SINGLETON = auto()
    TRANSIENT = auto()


@dataclass(frozen=True)
class ServiceRegistration:
    """Registro interno de una especificación de servicio en el contenedor."""
    token: str
    factory: Callable[..., Any]
    scope: Scope
    instance: Optional[Any] = None
