"""
OS Tool Capability
Adaptador determinista simulado (Fake) para herramientas de sistema operativo.
EXCLUSIVO PARA PRUEBAS: Prohíbe rigurosamente la ejecución real mediante subprocess.
"""

from .base import BaseCapability
from .contracts import CapabilityResult
from jarvis.agents.contracts import AgentTaskRequest

class OSToolCapability(BaseCapability):
    """
    Simulador de capacidad para ejecutar comandos.
    Diseñado para garantizar la completitud del Capability Layer sin introducir
    riesgos de ejecución de código arbitrario.
    """
    
    @property
    def capability_name(self) -> str:
        return "OS_TOOL_CAPABILITY"

    def execute(self, request: AgentTaskRequest) -> CapabilityResult:
        command = request.parameters.get("command")
        if not command:
            return CapabilityResult(
                success=False,
                output_text="",
                error_message="El parámetro 'command' es obligatorio."
            )
            
        # BLOQUEO ARQUITECTÓNICO DE SEGURIDAD
        # Jamás utilizar subprocess o os.system aquí.
        
        # Simular respuestas deterministas para los tests
        if "rm " in command or "del " in command:
            return CapabilityResult(
                success=False,
                output_text="",
                error_message="Ejecución de comandos destructivos bloqueada por política de seguridad."
            )
            
        if "simular_error_os" in command:
            return CapabilityResult(
                success=False,
                output_text="",
                error_message="Fallo simulado en la ejecución del comando OS."
            )
            
        return CapabilityResult(
            success=True,
            output_text=f"Simulación exitosa del comando: {command}",
            data={"simulated_exit_code": 0}
        )
