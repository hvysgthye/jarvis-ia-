"""
Excepciones específicas de la Capa de Capacidades.
"""

from jarvis.agents.exceptions import AgentExecutionError


class CapabilityException(AgentExecutionError):
    """Excepción base para fallos de la Capa de Capacidades."""
    pass


class InvalidCapabilityNameException(CapabilityException):
    """Arrojado cuando el nombre de una capability es inválido o nulo."""
    pass


class DuplicateCapabilityException(CapabilityException):
    """Arrojado cuando se intenta registrar una capability con un nombre ya existente."""
    pass


class UnknownCapabilityException(CapabilityException):
    """Arrojado cuando el AgentExecutor intenta resolver una capability inexistente."""
    pass


class CapabilityExecutionException(CapabilityException):
    """Arrojado cuando ocurre un error interno durante la ejecución de una capability."""
    pass
