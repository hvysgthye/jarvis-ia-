"""
Sandbox para ejecución de capacidades (ARB-11-C / Fase H).
Garantiza Timeout no-bloqueante, Fail-Closed y aislamiento básico de ejecución sobre pool acotado.
"""

import concurrent.futures
import threading
from typing import Optional
from jarvis.agents.capabilities.base import BaseCapability
from jarvis.agents.capabilities.contracts import CapabilityResult
from jarvis.agents.contracts import AgentTaskRequest


class CapabilitySandbox:
    """Ejecutor aislado con timeout real no-bloqueante sobre pool compartido acotado."""

    _pool_lock = threading.Lock()
    _shared_pool: Optional[concurrent.futures.ThreadPoolExecutor] = None

    def __init__(self, timeout_seconds: float = 5.0):
        self.timeout_seconds = timeout_seconds

    @classmethod
    def _get_pool(cls) -> concurrent.futures.ThreadPoolExecutor:
        with cls._pool_lock:
            if cls._shared_pool is None:
                cls._shared_pool = concurrent.futures.ThreadPoolExecutor(
                    max_workers=16,
                    thread_name_prefix="jarvis_cap_sandbox",
                )
            return cls._shared_pool

    @classmethod
    def shutdown_pool(cls, wait: bool = False) -> None:
        with cls._pool_lock:
            pool = cls._shared_pool
            cls._shared_pool = None
        if pool is not None:
            pool.shutdown(wait=wait, cancel_futures=True)

    def execute_in_sandbox(self, capability: BaseCapability, request: AgentTaskRequest) -> CapabilityResult:
        """Ejecuta una capacidad aislando fallos y aplicando timeout sin bloquear al salir."""
        if not capability:
            return CapabilityResult(success=False, output_text="", error_message="CAPABILITY IS NULL")

        pool = self._get_pool()
        future = pool.submit(capability.execute, request)
        try:
            result = future.result(timeout=self.timeout_seconds)
            if not isinstance(result, CapabilityResult):
                return CapabilityResult(
                    success=False,
                    output_text="",
                    error_message="CAPABILITY CONTRACT VIOLATION: Result is not CapabilityResult",
                )
            return result
        except concurrent.futures.TimeoutError:
            future.cancel()
            return CapabilityResult(success=False, output_text="", error_message="CAPABILITY TIMEOUT")
        except Exception as e:
            return CapabilityResult(success=False, output_text="", error_message=f"SANDBOX ESCAPE OR CRASH: {str(e)}")
