"""
LLM Capability
Implementa la ejecución de solicitudes a un modelo de lenguaje.
Garantiza el aislamiento y la captura controlada de errores de infraestructura.
"""

from typing import Optional
from .base import BaseCapability
from .contracts import CapabilityResult
from jarvis.agents.contracts import AgentTaskRequest
from jarvis.resilience.circuit_breaker import CircuitBreaker, CircuitBreakerOpenException
from jarvis.resilience.contracts import CircuitState

class LLMClientException(Exception):
    """Excepción base para fallos en el cliente LLM."""
    pass

class LLMTimeoutException(LLMClientException):
    pass

class DummyLLMClient:
    """Cliente simulado determinista para LLMCapability."""
    def generate(self, prompt: str) -> str:
        if "simular_timeout" in prompt.lower():
            raise LLMTimeoutException("Timeout al conectar con el proveedor LLM.")
        if "simular_error" in prompt.lower():
            raise LLMClientException("Error inesperado en la API del LLM.")
        return f"Respuesta generada para: {prompt}"

class LLMCapability(BaseCapability):
    """
    Capacidad para invocar a un Modelo de Lenguaje con protección de CircuitBreaker (ARB-13 Fase E).
    No maneja secretos expuestos, utiliza un cliente inyectado y protege contra fallos en cascada.
    """
    def __init__(self, client: Optional[DummyLLMClient] = None, circuit_breaker: Optional[CircuitBreaker] = None):
        self._client = client or DummyLLMClient()
        self._circuit_breaker = circuit_breaker or CircuitBreaker(failure_threshold=5, reset_timeout_seconds=5.0)

    @property
    def capability_name(self) -> str:
        return "LLM_CAPABILITY"

    @property
    def circuit_breaker(self) -> CircuitBreaker:
        return self._circuit_breaker

    def execute(self, request: AgentTaskRequest) -> CapabilityResult:
        prompt = request.parameters.get("prompt", "")
        if not prompt:
            return CapabilityResult(
                success=False,
                output_text="",
                error_message="El parámetro 'prompt' es obligatorio."
            )
        
        # Validación Fail-Closed previa: si el circuito está OPEN, no invocar la llamada remota
        if self._circuit_breaker.state == CircuitState.OPEN:
            return CapabilityResult(
                success=False,
                output_text="",
                error_message="CircuitBreaker en estado OPEN. Solicitud rechazada."
            )

        try:
            response_text = self._circuit_breaker.execute(lambda: self._client.generate(prompt))
            return CapabilityResult(
                success=True,
                output_text=response_text,
                data={"tokens_used": len(response_text)}
            )
        except CircuitBreakerOpenException as e:
            return CapabilityResult(
                success=False,
                output_text="",
                error_message="CircuitBreaker en estado OPEN. Solicitud rechazada."
            )
        except LLMTimeoutException as e:
            return CapabilityResult(
                success=False,
                output_text="",
                error_message=f"Timeout del LLM: {str(e)}"
            )
        except LLMClientException as e:
            return CapabilityResult(
                success=False,
                output_text="",
                error_message=f"Fallo del cliente LLM: {str(e)}"
            )
        except Exception as e:
            # Atrapa cualquier otro error inesperado sin corromper el agent executor
            return CapabilityResult(
                success=False,
                output_text="",
                error_message=f"Error interno inesperado en LLMCapability: {str(e)}"
            )

