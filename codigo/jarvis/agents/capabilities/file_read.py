"""
Capability para lectura de archivos (ARB-11-C).
Garantiza aislamiento de workspace.
"""
import os
from typing import Dict, Any
from .base import BaseCapability
from .contracts import CapabilityResult
from jarvis.agents.contracts import AgentTaskRequest

class WorkspaceScopedFileReadCapability(BaseCapability):
    @property
    def capability_name(self) -> str:
        return "WORKSPACE_FILE_READ"
        
    def execute(self, request: AgentTaskRequest) -> CapabilityResult:
        workspace_id = request.execution_context.workspace_id
        if not workspace_id:
            return CapabilityResult(success=False, output_text="", error_message="WORKSPACE MISSING")
            
        file_path = request.parameters.get("file_path")
        if not file_path:
            return CapabilityResult(success=False, output_text="", error_message="MISSING PARAMETER: file_path")
            
        # Para simular Workspace Isolation: el workspace_id debe coincidir con el directorio raiz.
        # Asumimos que los workspaces estn mapeados a rutas. 
        # En esta simulacin, workspace_id debe ser un prefijo del path o un string clave en el path.
        # Vamos a usar una regla estricta: file_path DEBE empezar con /workspaces/{workspace_id}/
        
        normalized_path = os.path.normpath(file_path).replace("\\", "/")
        expected_prefix = f"/workspaces/{workspace_id}/"
        
        if not normalized_path.startswith(expected_prefix):
            return CapabilityResult(success=False, output_text="", error_message=f"WORKSPACE ESCAPE DETECTED: {file_path}")
            
        if ".." in normalized_path:
            return CapabilityResult(success=False, output_text="", error_message="PATH TRAVERSAL DETECTED")
            
        # Si la ruta es vlida, intentamos leer
        try:
            # Fake read for testing, or real read if we assume /workspaces/ exists
            # We'll just return a mock content if the path doesn't exist but is validly scoped, 
            # so tests can pass without creating real files. Or we can do a real read if it exists.
            if os.path.exists(file_path):
                with open(file_path, "r", encoding="utf-8") as f:
                    content = f.read()
                return CapabilityResult(success=True, output_text=content, data={"path": file_path})
            else:
                return CapabilityResult(success=False, output_text="", error_message=f"FILE NOT FOUND: {file_path}")
                
        except Exception as e:
            return CapabilityResult(success=False, output_text="", error_message=f"FILE READ ERROR: {str(e)}")