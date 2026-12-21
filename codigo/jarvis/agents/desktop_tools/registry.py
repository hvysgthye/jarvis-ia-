"""
Registro unificado de herramientas reales de escritorio Windows (Fase 3).
"""

import inspect
from typing import Any, Dict, List, Mapping, Optional

from .chrome_browser_tool import ChromeBrowserToolkit
from .contracts import (
    AllowedRootsPolicy,
    DesktopToolInvocationResult,
    DesktopToolSpec,
    RiskLevel,
)
from .windows_apps_tool import WindowsAppsToolkit
from .windows_files_tool import WindowsFilesToolkit


class DesktopToolRegistry:
    """Agrupa carpetas Windows, aplicaciones/sistema y navegador Chrome para HubAgentService y OSToolCapability."""

    def __init__(
        self,
        policy: Optional[AllowedRootsPolicy] = None,
        *,
        chrome_profile_dir: Optional[str] = None,
        chrome_cdp_url: Optional[str] = None,
        files_toolkit: Optional[WindowsFilesToolkit] = None,
        apps_toolkit: Optional[WindowsAppsToolkit] = None,
        browser_toolkit: Optional[ChromeBrowserToolkit] = None,
    ) -> None:
        self.policy = policy or AllowedRootsPolicy.default_windows_policy()
        self.files = files_toolkit or WindowsFilesToolkit(policy=self.policy)
        self.apps = apps_toolkit or WindowsAppsToolkit()
        self.browser = browser_toolkit or ChromeBrowserToolkit(
            profile_dir=chrome_profile_dir,
            cdp_url=chrome_cdp_url,
        )
        self._specs: Dict[str, DesktopToolSpec] = {}
        self._owners: Dict[str, Any] = {}
        for toolkit in (self.files, self.apps, self.browser):
            for spec in toolkit.get_specs():
                self._specs[spec.name] = spec
                self._owners[spec.name] = toolkit

    def list_specs(self) -> List[DesktopToolSpec]:
        return list(self._specs.values())

    def get_spec(self, name: str) -> Optional[DesktopToolSpec]:
        return self._specs.get(name)

    def evaluate_risk(self, name: str, arguments: Optional[Mapping[str, Any]] = None) -> RiskLevel:
        spec = self._specs.get(name)
        if spec is None:
            return RiskLevel.BLOCKED
        owner = self._owners.get(name)
        eval_fn = getattr(owner, "evaluate_risk", None)
        if callable(eval_fn):
            dynamic = eval_fn(name, arguments or {})
            if isinstance(dynamic, RiskLevel):
                return dynamic
        return spec.risk_level

    def to_openai_tools(self) -> List[Dict[str, Any]]:
        tools: List[Dict[str, Any]] = []
        for spec in self._specs.values():
            tools.append(
                {
                    "type": "function",
                    "function": {
                        "name": spec.name,
                        "description": spec.description,
                        "parameters": dict(spec.parameters_schema)
                        if spec.parameters_schema
                        else {"type": "object", "properties": {}},
                    },
                }
            )
        return tools

    def execute(
        self,
        name: str,
        arguments: Optional[Mapping[str, Any]] = None,
        *,
        confirmed: bool = False,
    ) -> DesktopToolInvocationResult:
        owner = self._owners.get(name)
        if owner is None:
            return DesktopToolInvocationResult(
                ok=False,
                output_text="",
                error=f"Herramienta de escritorio '{name}' no registrada.",
            )
        params = inspect.signature(owner.execute).parameters
        if "confirmed" in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
            return owner.execute(name, arguments or {}, confirmed=bool(confirmed))
        return owner.execute(name, arguments or {})

    def close(self) -> None:
        close_fn = getattr(self.browser, "close", None)
        if callable(close_fn):
            close_fn()
