"""
Sandbox para ejecucion de capacidades (ARB-11-C).
Garantiza Timeout, Fail-Closed y aislamiento basico de ejecucion.
"""
import concurrent.futures
from typing import Optional
from jarvis.agents.capabilities.base import BaseCapability
from jarvis.agents.capabilities.contracts import CapabilityResult
from jarvis.agents.contracts import AgentTaskRequest

class CapabilitySandbox:
    def __init__(self, timeout_seconds: float = 5.0):
        self.timeout_seconds = timeout_seconds

    def execute_in_sandbox(self, capability: BaseCapability, request: AgentTaskRequest) -> CapabilityResult:
        """Ejecuta una capacidad aislando fallos y aplicando timeouts."""
        if not capability:
            return CapabilityResult(success=False, output_text="", error_message="CAPABILITY IS NULL")
            
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(capability.execute, request)
            try:
                result = future.result(timeout=self.timeout_seconds)
                if not isinstance(result, CapabilityResult):
                    return CapabilityResult(success=False, output_text="", error_message="CAPABILITY CONTRACT VIOLATION: Result is not CapabilityResult")
                return result
            except concurrent.futures.TimeoutError:
                return CapabilityResult(success=False, output_text="", error_message="CAPABILITY TIMEOUT")
            except Exception as e:
                return CapabilityResult(success=False, output_text="", error_message=f"SANDBOX ESCAPE OR CRASH: {str(e)}")