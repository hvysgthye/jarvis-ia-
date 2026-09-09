"""
Capacidad de referencia determinista para pruebas de arquitectura.
"""

from jarvis.agents.contracts import AgentTaskRequest
from .base import BaseCapability
from .contracts import CapabilityResult


class MissionHealthCheckCapability(BaseCapability):
    """
    Capacidad de prueba para Fase 3B.
    Retorna un estado estructurado evaluando los parámetros de entrada.
    No requiere LLM, filesystem, red ni estado persistente.
    """
    
    @property
    def capability_name(self) -> str:
        return "MISSION_HEALTH_CHECK"
        
    def execute(self, request: AgentTaskRequest) -> CapabilityResult:
        # Validación determinista: comprobamos si hay un parámetro 'fail_test'
        if request.parameters.get("fail_test"):
            return CapabilityResult(
                success=False,
                data={},
                output_text="Health check falló intencionalmente por parámetro de entrada.",
                error_message="Simulación de fallo determinista activada."
            )
            
        return CapabilityResult(
            success=True,
            output_text="ALL_SYSTEMS_NOMINAL",
            data={
                "workspace_id": request.execution_context.workspace_id,
                "agent_type_received": request.agent_type,
                "health_status": "OK"
            }
        )
