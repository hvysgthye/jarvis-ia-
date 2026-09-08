"""
Clase Base Abstracta de Agentes (BaseAgent) del Subsistema de Agentes de JARVIS AI.

Responsabilidades:
- Definir el contrato abstracto e inmutable que todo agente especializado debe implementar.
- Impedir la instanciación directa.

Dependencias Permitidas:
- abc y typing nativos.
- .contracts (AgentTaskRequest, AgentTaskResult).

Dependencias Prohibidas:
- Dependencias con Core, Gateway, Memory o librerías de terceros.
"""

from abc import ABC, abstractmethod
from .contracts import AgentTaskRequest, AgentTaskResult


class BaseAgent(ABC):
    """Clase abstracta inmutable base para agentes especializados del sistema."""

    def __init__(self, agent_type: str, name: str, description: str):
        self._agent_type = agent_type
        self._name = name
        self._description = description

    @property
    def agent_type(self) -> str:
        return self._agent_type

    @property
    def name(self) -> str:
        return self._name

    @property
    def description(self) -> str:
        return self._description

    @abstractmethod
    def execute_task(self, request: AgentTaskRequest) -> AgentTaskResult:
        """Ejecuta una Task constitucional delivered por el Core y devuelve el AgentTaskResult."""
        pass
