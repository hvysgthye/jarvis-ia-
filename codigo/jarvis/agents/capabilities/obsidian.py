"""
Obsidian Capability
Permite leer, listar, buscar y escribir notas Markdown en una bóveda Obsidian de Windows
(configurable vía `JARVIS_OBSIDIAN_VAULT_PATH`) con confinamiento estricto anti-path-traversal.
"""

import os
from pathlib import Path
import tempfile
from typing import Any, Dict, List, Optional

from jarvis.agents.contracts import AgentTaskRequest
from .base import BaseCapability
from .contracts import CapabilityResult


def resolve_default_obsidian_vault() -> Path:
    """Resuelve la ruta de bóveda Obsidian en Windows sin depender de rutas Linux rotas."""
    env_vault = os.environ.get("JARVIS_OBSIDIAN_VAULT_PATH", "").strip()
    if env_vault:
        return Path(os.path.expandvars(os.path.expanduser(env_vault))).resolve()
    try:
        home_dir = Path.home()
    except RuntimeError:
        home_dir = Path(os.getenv("USERPROFILE") or os.getenv("HOME") or tempfile.gettempdir())
    docs_obsidian = home_dir / "Documents" / "Obsidian"
    if docs_obsidian.is_dir():
        return docs_obsidian.resolve()
    return (Path("data") / "obsidian_vault").resolve()


class ObsidianCapability(BaseCapability):
    """
    Capacidad para leer, buscar y escribir notas en Obsidian.
    Implementa seguridad estricta Anti-Path-Traversal.
    """

    _EXCLUDED_DIRS = frozenset({".obsidian", ".git", ".trash", "node_modules", ".venv"})

    def __init__(self, storage_root: Optional[str] = None, *, vault_mode: Optional[bool] = None):
        if storage_root is not None and str(storage_root).strip():
            self._storage_root = Path(os.path.expandvars(os.path.expanduser(str(storage_root).strip()))).resolve()
            self._vault_mode = bool(vault_mode) if vault_mode is not None else False
        else:
            self._storage_root = resolve_default_obsidian_vault()
            self._vault_mode = True if vault_mode is None else bool(vault_mode)

    @property
    def capability_name(self) -> str:
        return "OBSIDIAN_CAPABILITY"

    @property
    def vault_root(self) -> Path:
        return self._storage_root

    def _base_for_workspace(self, workspace_id: str) -> Path:
        if not workspace_id:
            raise ValueError("workspace_id no puede estar vacío.")
        if self._vault_mode:
            return self._storage_root
        return (self._storage_root / workspace_id).resolve()

    def _resolve_safe_path(self, workspace_id: str, relative_target: str) -> Path:
        """
        Resuelve canónicamente la ruta y asegura que pertenezca a la bóveda o workspace autorizado.
        Rechaza symlinks que escapen, path traversal y rutas absolutas.
        """
        workspace_base = self._base_for_workspace(workspace_id)
        cleaned = str(relative_target or "").strip()
        if not cleaned or "\x00" in cleaned:
            raise PermissionError("Ruta de nota vacía o inválida.")

        target_path_obj = Path(cleaned)
        if target_path_obj.is_absolute() or cleaned.startswith("/") or cleaned.startswith("\\"):
            raise PermissionError("Las rutas absolutas no están permitidas.")

        final_path = (workspace_base / target_path_obj).resolve()
        if not final_path.is_relative_to(workspace_base):
            raise PermissionError("Tentativa de escape de la bóveda/workspace detectada.")
        return final_path

    def list_notes(self, folder: str = "", workspace_id: str = "default_workspace") -> List[Dict[str, Any]]:
        base = self._base_for_workspace(workspace_id)
        scan_root = self._resolve_safe_path(workspace_id, folder) if folder.strip() else base
        if not scan_root.exists() or not scan_root.is_dir():
            return []
        notes: List[Dict[str, Any]] = []
        for dirpath, dirnames, filenames in os.walk(scan_root):
            dirnames[:] = [d for d in dirnames if d.lower() not in self._EXCLUDED_DIRS]
            for fname in filenames:
                if fname.lower().endswith(".md"):
                    full = Path(dirpath) / fname
                    if not full.resolve().is_relative_to(base):
                        continue
                    rel = full.resolve().relative_to(base).as_posix()
                    notes.append({"relative_path": rel, "name": fname, "size_bytes": full.stat().st_size})
        notes.sort(key=lambda item: item["relative_path"].lower())
        return notes

    def search_notes(
        self,
        query: str,
        max_results: int = 20,
        workspace_id: str = "default_workspace",
    ) -> List[Dict[str, Any]]:
        clean_q = (query or "").strip().lower()
        if not clean_q:
            return []
        limit = max(1, min(int(max_results), 50))
        base = self._base_for_workspace(workspace_id)
        if not base.exists():
            return []
        matches: List[Dict[str, Any]] = []
        for note in self.list_notes("", workspace_id=workspace_id):
            rel = note["relative_path"]
            full = (base / rel).resolve()
            hit_name = clean_q in rel.lower()
            snippet = ""
            try:
                text = full.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            idx = text.lower().find(clean_q)
            if idx != -1:
                start = max(0, idx - 60)
                end = min(len(text), idx + len(clean_q) + 100)
                snippet = text[start:end].replace("\n", " ").strip()
            if hit_name or idx != -1:
                matches.append({"relative_path": rel, "name": note["name"], "snippet": snippet or text[:140].strip()})
                if len(matches) >= limit:
                    break
        return matches

    def note_exists(self, relative_path: str, workspace_id: str = "default_workspace") -> bool:
        try:
            p = self._resolve_safe_path(workspace_id, relative_path)
            return p.is_file()
        except Exception:  # noqa: BLE001
            return False

    def read_note(self, relative_path: str, workspace_id: str = "default_workspace") -> str:
        safe_path = self._resolve_safe_path(workspace_id, relative_path)
        if not safe_path.is_file():
            raise FileNotFoundError(f"La nota {relative_path} no existe.")
        return safe_path.read_text(encoding="utf-8", errors="replace")

    def write_note(
        self,
        relative_path: str,
        content: str,
        mode: str = "overwrite",
        workspace_id: str = "default_workspace",
    ) -> Path:
        safe_path = self._resolve_safe_path(workspace_id, relative_path)
        safe_path.parent.mkdir(parents=True, exist_ok=True)
        mode_norm = (mode or "overwrite").strip().lower()
        if mode_norm == "append":
            existing = safe_path.read_text(encoding="utf-8", errors="replace") if safe_path.is_file() else ""
            sep = "\n" if existing and not existing.endswith("\n") else ""
            safe_path.write_text(f"{existing}{sep}{content}", encoding="utf-8")
        elif mode_norm in ("create", "create_or_append"):
            if safe_path.is_file() and mode_norm == "create_or_append":
                existing = safe_path.read_text(encoding="utf-8", errors="replace")
                sep = "\n" if existing and not existing.endswith("\n") else ""
                safe_path.write_text(f"{existing}{sep}{content}", encoding="utf-8")
            elif safe_path.is_file() and mode_norm == "create":
                raise FileExistsError(f"La nota {relative_path} ya existe.")
            else:
                safe_path.write_text(content, encoding="utf-8")
        else:
            safe_path.write_text(content, encoding="utf-8")
        return safe_path

    def execute(self, request: AgentTaskRequest) -> CapabilityResult:
        action = str(request.parameters.get("action") or "").strip().lower()
        target = str(request.parameters.get("target") or "").strip()
        content = str(request.parameters.get("content") or "")

        if not action:
            return CapabilityResult(
                success=False,
                output_text="",
                error_message="Faltan parámetros requeridos ('action').",
            )

        workspace_id = request.execution_context.workspace_id if request.execution_context else "default_workspace"

        try:
            if action == "list":
                notes = self.list_notes(folder=target, workspace_id=workspace_id)
                lines = [f"- {n['relative_path']}" for n in notes[:50]]
                return CapabilityResult(
                    success=True,
                    output_text=f"Notas en Obsidian ({len(notes)}):\n" + ("\n".join(lines) if lines else "(vacía)"),
                    data={"notes": notes, "count": len(notes)},
                )

            if action == "search":
                query = str(request.parameters.get("query") or target).strip()
                hits = self.search_notes(query=query, workspace_id=workspace_id)
                lines = [f"- {h['relative_path']}: {h['snippet']}" for h in hits]
                return CapabilityResult(
                    success=True,
                    output_text=f"Coincidencias en Obsidian ({len(hits)}):\n" + ("\n".join(lines) if lines else "Sin resultados."),
                    data={"matches": hits, "count": len(hits)},
                )

            if not target:
                return CapabilityResult(
                    success=False,
                    output_text="",
                    error_message="Falta parámetro requerido ('target').",
                )

            if action == "read":
                data = self.read_note(target, workspace_id=workspace_id)
                return CapabilityResult(success=True, output_text=data)

            if action == "write":
                mode = str(request.parameters.get("mode") or "overwrite")
                self.write_note(target, content, mode=mode, workspace_id=workspace_id)
                return CapabilityResult(success=True, output_text="Archivo escrito correctamente.")

            return CapabilityResult(
                success=False,
                output_text="",
                error_message=f"Acción desconocida: {action}",
            )
        except FileNotFoundError as e:
            return CapabilityResult(success=False, output_text="", error_message=str(e))
        except PermissionError as e:
            return CapabilityResult(
                success=False,
                output_text="",
                error_message=f"Acceso denegado: {str(e)}",
            )
        except OSError as e:
            return CapabilityResult(
                success=False,
                output_text="",
                error_message=f"Error de sistema de archivos: {str(e)}",
            )
        except Exception as e:
            return CapabilityResult(
                success=False,
                output_text="",
                error_message=f"Fallo inesperado en ObsidianCapability: {str(e)}",
            )
