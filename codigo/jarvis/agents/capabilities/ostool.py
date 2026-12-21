"""
OS Tool Capability
En modo mock/pruebas mantiene el simulador determinista seguro;
en modo real delega al DesktopToolRegistry respetando el semáforo de riesgo.
"""

import inspect
import os
from typing import Any, Optional

from .base import BaseCapability
from .contracts import CapabilityResult
from jarvis.agents.contracts import AgentTaskRequest
from jarvis.agents.desktop_tools.windows_apps_tool import _FORBIDDEN_DYNAMIC_OR_CHAIN_RE


class OSToolCapability(BaseCapability):
    """
    Capacidad de sistema operativo:
    - En `JARVIS_INFRA_MODE=mock` (o sin desktop_registry): simulador determinista para tests.
    - En `JARVIS_INFRA_MODE=real` con `desktop_registry`: ejecuta `system_run_command` con semáforo SAFE/CONFIRM/BLOCKED.
    """

    def __init__(self, desktop_registry: Optional[Any] = None, infra_mode: Optional[str] = None) -> None:
        self._desktop_registry = desktop_registry
        self._infra_mode = (infra_mode or "").strip().lower() or None

    @property
    def capability_name(self) -> str:
        return "OS_TOOL_CAPABILITY"

    def _is_real_mode(self) -> bool:
        mode = self._infra_mode or os.environ.get("JARVIS_INFRA_MODE", "mock").strip().lower()
        return mode == "real" and self._desktop_registry is not None

    def execute(self, request: AgentTaskRequest) -> CapabilityResult:
        command = request.parameters.get("command")
        if not command:
            return CapabilityResult(
                success=False,
                output_text="",
                error_message="El parámetro 'command' es obligatorio.",
            )

        if self._is_real_mode():
            risk = self._desktop_registry.evaluate_risk("system_run_command", {"command": str(command)})
            risk_val = str(getattr(risk, "value", risk)).upper()
            if risk_val == "BLOCKED":
                return CapabilityResult(
                    success=False,
                    output_text="",
                    error_message="Ejecución de comandos destructivos bloqueada por política de seguridad.",
                )
            sec_policies = dict(getattr(getattr(request, "execution_context", None), "security_policies", {}) or {})
            is_confirmed = bool(sec_policies.get("user_confirmed"))
            if risk_val == "CONFIRM" and not is_confirmed:
                return CapabilityResult(
                    success=False,
                    output_text="",
                    data={"requires_confirmation": True},
                    confirmation_reason=f"El comando '{command}' requiere confirmación humana.",
                    error_message="Confirmación humana requerida para ejecutar comando.",
                )
            exec_fn = self._desktop_registry.execute
            exec_params = inspect.signature(exec_fn).parameters
            if "confirmed" in exec_params or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in exec_params.values()
            ):
                res = exec_fn("system_run_command", {"command": str(command)}, confirmed=is_confirmed)
            else:
                res = exec_fn("system_run_command", {"command": str(command)})
            return CapabilityResult(
                success=bool(res.ok),
                output_text=res.output_text,
                data=dict(res.data),
                error_message=res.error,
            )

        # Simulación determinista para modo mock/pruebas
        if _FORBIDDEN_DYNAMIC_OR_CHAIN_RE.search(str(command)) or "rm " in command or "del " in command:
            return CapabilityResult(
                success=False,
                output_text="",
                error_message="Ejecución de comandos destructivos o dinámicos bloqueada por política de seguridad.",
            )

        if "simular_error_os" in command:
            return CapabilityResult(
                success=False,
                output_text="",
                error_message="Fallo simulado en la ejecución del comando OS.",
            )

        return CapabilityResult(
            success=True,
            output_text=f"Simulación exitosa del comando: {command}",
            data={"simulated_exit_code": 0},
        )
