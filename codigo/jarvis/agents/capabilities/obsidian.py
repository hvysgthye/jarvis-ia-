"""
Obsidian Capability
Permite interactuar de forma segura con un sistema de archivos tipo Obsidian,
confinando las operaciones al workspace autorizado del ExecutionContext.
"""

import os
from pathlib import Path
from typing import Optional
from .base import BaseCapability
from .contracts import CapabilityResult
from jarvis.agents.contracts import AgentTaskRequest

class ObsidianCapability(BaseCapability):
    """
    Capacidad para leer y escribir notas de Obsidian.
    Implementa seguridad estricta Anti-Path-Traversal.
    """
    def __init__(self, storage_root: str = "/var/jarvis/workspaces"):
        # Directorio base hipotético donde residen los workspaces físicos
        self._storage_root = Path(storage_root).resolve()

    @property
    def capability_name(self) -> str:
        return "OBSIDIAN_CAPABILITY"

    def _resolve_safe_path(self, workspace_id: str, relative_target: str) -> Path:
        """
        Resuelve canónicamente la ruta y asegura que pertenezca al workspace autorizado.
        Rechaza symlinks que escapen, path traversal y accesos cruzados.
        """
        if not workspace_id:
            raise ValueError("workspace_id no puede estar vacío.")
            
        workspace_base = (self._storage_root / workspace_id).resolve()
        
        # Unir la base con el target. Si relative_target es absoluta (ej. /etc/passwd),
        # joinpath() o el operador / la tratará en base a sus reglas, pero Path.resolve()
        # nos dará la ruta absoluta final.
        target_path_obj = Path(relative_target)
        if target_path_obj.is_absolute() or relative_target.startswith("/") or relative_target.startswith("\\"):
            raise PermissionError("Las rutas absolutas no están permitidas.")
            
        final_path = (workspace_base / target_path_obj).resolve()
        
        # Validar confinamiento de forma segura usando pathlib,
        # sin hacer uso de comprobaciones textuales startswith().
        try:
            # is_relative_to verifica jerarquía lógica/física tras resolver
            if not final_path.is_relative_to(workspace_base):
                raise PermissionError("Tentativa de escape del workspace detectada.")
        except AttributeError:
            # Para versiones antiguas de Python
            try:
                final_path.relative_to(workspace_base)
            except ValueError:
                raise PermissionError("Tentativa de escape del workspace detectada.")
                
        # Proteger contra escapes por symlink si resolve() no fue suficiente
        # resolve() ya resuelve symlinks a su destino final, así que la comprobación 
        # is_relative_to sobre las rutas resueltas es hermética.
        
        return final_path

    def execute(self, request: AgentTaskRequest) -> CapabilityResult:
        action = request.parameters.get("action")
        target = request.parameters.get("target")
        content = request.parameters.get("content", "")
        
        if not action or not target:
            return CapabilityResult(
                success=False,
                output_text="",
                error_message="Faltan parámetros requeridos ('action' o 'target')."
            )
            
        workspace_id = request.execution_context.workspace_id
        
        try:
            safe_path = self._resolve_safe_path(workspace_id, target)
            
            # ATENCIÓN: Para pruebas, simularemos un error de I/O si se intenta escribir
            # para no requerir la creación de la estructura real, PERO usaremos los
            # errores del sistema de archivos si el archivo realmente intenta abrirse.
            # Según el mandato, implementaremos un adaptador funcional.
            
            if action == "read":
                if not safe_path.exists():
                    return CapabilityResult(
                        success=False,
                        output_text="",
                        error_message=f"El archivo {target} no existe."
                    )
                with open(safe_path, "r", encoding="utf-8") as f:
                    data = f.read()
                return CapabilityResult(success=True, output_text=data)
                
            elif action == "write":
                safe_path.parent.mkdir(parents=True, exist_ok=True)
                with open(safe_path, "w", encoding="utf-8") as f:
                    f.write(content)
                return CapabilityResult(success=True, output_text="Archivo escrito correctamente.")
                
            else:
                return CapabilityResult(
                    success=False,
                    output_text="",
                    error_message=f"Acción desconocida: {action}"
                )
                
        except PermissionError as e:
            return CapabilityResult(
                success=False,
                output_text="",
                error_message=f"Acceso denegado: {str(e)}"
            )
        except OSError as e:
            return CapabilityResult(
                success=False,
                output_text="",
                error_message=f"Error de sistema de archivos: {str(e)}"
            )
        except Exception as e:
            return CapabilityResult(
                success=False,
                output_text="",
                error_message=f"Fallo inesperado en ObsidianCapability: {str(e)}"
            )
