"""
Excepciones de dominio para el módulo de eventos.
"""

class EventException(Exception):
    """Base para excepciones del sistema de eventos."""
    pass

class EventConstructionException(EventException):
    """Lanzada cuando la construcción estructural del evento falla por falta de dependencias u otros."""
    pass

class InvalidEventPayloadException(EventConstructionException):
    """Lanzada cuando el payload del evento contiene objetos no serializables, mutables o bloqueados."""
    pass

class EventStorageException(EventException):
    """Lanzada cuando un evento crítico no puede persistirse en el EventStore."""
    pass

class WorkspaceAccessDeniedException(EventException):
    """Lanzada cuando se intenta acceder al EventStore sin un workspace explícito válido."""
    pass

class EventBusBackpressureException(EventException):
    """Lanzada cuando la cola del EventBus está saturada (Backpressure)."""
    pass

class EventAlreadyExistsException(EventStorageException):
    """Lanzada cuando se intenta insertar un evento idempotente duplicado."""
    pass


class SecurityPolicyException(Exception):
    """Lanzada cuando una política de seguridad o gobernanza bloquea un evento."""
    pass
