"""
Capability para lectura de archivos (ARB-11-C / Endurecimiento anti-symlink Fase B TASK-B3).
Garantiza aislamiento estricto de workspace mediante Path.resolve().is_relative_to().
"""

from pathlib import Path
from .base import BaseCapability
from .contracts import CapabilityResult
from jarvis.agents.contracts import AgentTaskRequest


class WorkspaceScopedFileReadCapability(BaseCapability):
    def __init__(self, workspaces_root: str = "/workspaces"):
        self._workspaces_root = Path(workspaces_root)

    @property
    def capability_name(self) -> str:
        return "WORKSPACE_FILE_READ"

    def execute(self, request: AgentTaskRequest) -> CapabilityResult:
        workspace_id = request.execution_context.workspace_id
        if not workspace_id or not isinstance(workspace_id, str) or not workspace_id.strip():
            return CapabilityResult(success=False, output_text="", error_message="WORKSPACE MISSING")

        if "/" in workspace_id or "\\" in workspace_id or ".." in workspace_id or "\x00" in workspace_id:
            return CapabilityResult(success=False, output_text="", error_message=f"WORKSPACE ESCAPE DETECTED: {workspace_id}")

        file_path = request.parameters.get("file_path")
        if not file_path or not isinstance(file_path, str):
            return CapabilityResult(success=False, output_text="", error_message="MISSING PARAMETER: file_path")

        if "\x00" in file_path:
            return CapabilityResult(success=False, output_text="", error_message=f"WORKSPACE ESCAPE DETECTED: {file_path}")

        root_resolved = self._workspaces_root.resolve()
        ws_root = (root_resolved / workspace_id.strip()).resolve()
        if not ws_root.is_relative_to(root_resolved):
            return CapabilityResult(success=False, output_text="", error_message=f"WORKSPACE ESCAPE DETECTED: {file_path}")

        candidate = Path(file_path)
        if candidate.is_absolute() or file_path.startswith(("/", "\\")):
            resolved_path = candidate.resolve()
        else:
            resolved_path = (ws_root / candidate).resolve()

        # Bloquea path traversal, escapes cross-workspace y symlinks hacia fuera del workspace
        if not resolved_path.is_relative_to(ws_root):
            return CapabilityResult(success=False, output_text="", error_message=f"WORKSPACE ESCAPE DETECTED: {file_path}")

        try:
            if resolved_path.exists() and resolved_path.is_file():
                content = resolved_path.read_text(encoding="utf-8")
                return CapabilityResult(success=True, output_text=content, data={"path": str(resolved_path)})
            return CapabilityResult(success=False, output_text="", error_message=f"FILE NOT FOUND: {file_path}")
        except Exception as e:
            return CapabilityResult(success=False, output_text="", error_message=f"FILE READ ERROR: {str(e)}")
