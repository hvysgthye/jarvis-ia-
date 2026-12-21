"""
Herramientas reales sobre carpetas y archivos de Windows bajo AllowedRootsPolicy (Fase 3).
"""

import fnmatch
import json
import os
from pathlib import Path
import shutil
from typing import Any, Dict, List, Mapping, Optional

try:
    from send2trash import send2trash as _send2trash
except ImportError:  # pragma: no cover
    _send2trash = None  # type: ignore[assignment]

from .contracts import (
    AllowedRootsPolicy,
    DesktopToolInvocationResult,
    DesktopToolSpec,
    RiskLevel,
)


def _extract_pdf_text(path: Path, max_chars: int) -> str:
    try:
        from jarvis.rag.chunker import extract_pdf_text

        return extract_pdf_text(path.read_bytes())[:max_chars]
    except Exception:  # noqa: BLE001
        raw = path.read_bytes()
        return raw.decode("utf-8", errors="replace")[:max_chars]


class WindowsFilesToolkit:
    """Control real de carpetas permitidas en Windows (Escritorio, Documentos, Descargas, C:\\JARVIS)."""

    def __init__(self, policy: Optional[AllowedRootsPolicy] = None) -> None:
        self.policy = policy or AllowedRootsPolicy.default_windows_policy()

    def get_specs(self) -> List[DesktopToolSpec]:
        return [
            DesktopToolSpec(
                name="files_list_dir",
                description="Lista archivos y subcarpetas dentro de una carpeta permitida de Windows.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Ruta de carpeta permitida (por defecto Descargas o primera raíz)."},
                        "pattern": {"type": "string", "description": "Filtro opcional glob (ej. *.pdf, *.docx).", "default": "*"},
                    },
                    "required": ["path"],
                },
                risk_level=RiskLevel.SAFE,
                summary_template="Listar carpeta {path}",
            ),
            DesktopToolSpec(
                name="files_search",
                description="Busca archivos por nombre en las carpetas permitidas (excluye .venv, .git y node_modules).",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Texto o patrón a buscar en el nombre del archivo."},
                        "root": {"type": "string", "description": "Carpeta raíz opcional donde buscar."},
                        "max_results": {"type": "integer", "default": 25},
                    },
                    "required": ["query"],
                },
                risk_level=RiskLevel.SAFE,
                summary_template="Buscar '{query}' en carpetas",
            ),
            DesktopToolSpec(
                name="files_read",
                description="Lee el contenido de un archivo (texto, código, CSV, JSON o PDF) en una carpeta permitida.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Ruta del archivo a leer."},
                        "max_chars": {"type": "integer", "default": 8000},
                    },
                    "required": ["path"],
                },
                risk_level=RiskLevel.SAFE,
                summary_template="Leer archivo {path}",
            ),
            DesktopToolSpec(
                name="files_create_folder",
                description="Crea una carpeta nueva (y subcarpetas necesarias) dentro de una ruta permitida.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Ruta completa de la carpeta a crear."},
                    },
                    "required": ["path"],
                },
                risk_level=RiskLevel.SAFE,
                summary_template="Crear carpeta {path}",
            ),
            DesktopToolSpec(
                name="files_write",
                description="Escribe o agrega contenido UTF-8 a un archivo dentro de una carpeta permitida.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Ruta del archivo destino."},
                        "content": {"type": "string", "description": "Contenido a escribir."},
                        "mode": {"type": "string", "enum": ["overwrite", "append"], "default": "overwrite"},
                    },
                    "required": ["path", "content"],
                },
                risk_level=RiskLevel.SAFE,
                summary_template="Escribir archivo {path}",
            ),
            DesktopToolSpec(
                name="files_move_or_rename",
                description="Mueve o renombra un archivo o carpeta dentro de las carpetas permitidas.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "source": {"type": "string", "description": "Ruta origen."},
                        "destination": {"type": "string", "description": "Ruta destino."},
                    },
                    "required": ["source", "destination"],
                },
                risk_level=RiskLevel.SAFE,
                summary_template="Mover {source} a {destination}",
            ),
            DesktopToolSpec(
                name="files_delete_to_trash",
                description="Envía un archivo o carpeta permitida a la Papelera de Reciclaje de Windows (requiere confirmación).",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Ruta del archivo o carpeta a enviar a la Papelera."},
                    },
                    "required": ["path"],
                },
                risk_level=RiskLevel.CONFIRM,
                summary_template="Enviar a la Papelera: {path}",
            ),
        ]

    def execute(self, name: str, arguments: Mapping[str, Any]) -> DesktopToolInvocationResult:
        args = dict(arguments or {})
        try:
            if name == "files_list_dir":
                return self._list_dir(str(args.get("path") or ""), str(args.get("pattern") or "*"))
            if name == "files_search":
                return self._search(
                    str(args.get("query") or ""),
                    root=str(args.get("root") or "").strip() or None,
                    max_results=int(args.get("max_results") or 25),
                )
            if name == "files_read":
                return self._read(str(args.get("path") or ""), max_chars=int(args.get("max_chars") or 8000))
            if name == "files_create_folder":
                return self._create_folder(str(args.get("path") or ""))
            if name == "files_write":
                return self._write(
                    str(args.get("path") or ""),
                    str(args.get("content") or ""),
                    mode=str(args.get("mode") or "overwrite"),
                )
            if name == "files_move_or_rename":
                return self._move_or_rename(str(args.get("source") or ""), str(args.get("destination") or ""))
            if name == "files_delete_to_trash":
                return self._delete_to_trash(str(args.get("path") or ""))
            return DesktopToolInvocationResult(ok=False, output_text="", error=f"Herramienta desconocida: {name}")
        except PermissionError as exc:
            return DesktopToolInvocationResult(ok=False, output_text="", error=str(exc))
        except Exception as exc:  # noqa: BLE001
            return DesktopToolInvocationResult(ok=False, output_text="", error=f"Error en {name}: {exc}")

    def _list_dir(self, path: str, pattern: str = "*") -> DesktopToolInvocationResult:
        raw_target = path.strip() or (self.policy.allowed_roots[0] if self.policy.allowed_roots else "")
        target = self.policy.resolve_safe_path(raw_target)
        if not target.exists():
            return DesktopToolInvocationResult(ok=False, output_text="", error=f"La carpeta no existe: {target}")
        if not target.is_dir():
            return DesktopToolInvocationResult(ok=False, output_text="", error=f"No es una carpeta: {target}")

        pat = pattern.strip() or "*"
        entries: List[Dict[str, Any]] = []
        for entry in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
            if pat != "*" and not fnmatch.fnmatch(entry.name.lower(), pat.lower()):
                continue
            try:
                st = entry.stat()
                entries.append(
                    {
                        "name": entry.name,
                        "path": str(entry),
                        "type": "dir" if entry.is_dir() else "file",
                        "size_bytes": 0 if entry.is_dir() else int(st.st_size),
                        "modified": float(st.st_mtime),
                    }
                )
            except OSError:
                continue

        lines = [f"[{e['type'].upper()}] {e['name']}" + ("" if e["type"] == "dir" else f" ({e['size_bytes']} B)") for e in entries[:80]]
        summary = f"Carpeta {target} ({len(entries)} elementos):\n" + ("\n".join(lines) if lines else "(vacía)")
        return DesktopToolInvocationResult(
            ok=True,
            output_text=summary,
            data={"path": str(target), "count": len(entries), "entries": entries[:80]},
        )

    def _search(self, query: str, root: Optional[str] = None, max_results: int = 25) -> DesktopToolInvocationResult:
        clean_q = query.strip().lower()
        if not clean_q:
            return DesktopToolInvocationResult(ok=False, output_text="", error="El parámetro 'query' es obligatorio.")
        limit = max(1, min(int(max_results), 100))

        roots_to_scan: List[Path] = []
        if root:
            roots_to_scan.append(self.policy.resolve_safe_path(root))
        else:
            for r in self.policy.allowed_roots:
                p = Path(r)
                if p.is_dir():
                    roots_to_scan.append(p)

        excluded = {d.lower() for d in self.policy.excluded_walk_dirs}
        blocked_segs = {s.lower() for s in self.policy.blocked_segments}
        matches: List[Dict[str, Any]] = []

        for base in roots_to_scan:
            if not base.is_dir():
                continue
            for dirpath, dirnames, filenames in os.walk(base):
                dirnames[:] = [
                    d for d in dirnames
                    if d.lower() not in excluded and d.lower() not in blocked_segs
                ]
                for fname in filenames:
                    if clean_q in fname.lower() or fnmatch.fnmatch(fname.lower(), clean_q):
                        full = Path(dirpath) / fname
                        if not self.policy.is_allowed(str(full)):
                            continue
                        matches.append({"name": fname, "path": str(full)})
                        if len(matches) >= limit:
                            break
                if len(matches) >= limit:
                    break
            if len(matches) >= limit:
                break

        lines = [f"- {m['path']}" for m in matches]
        out = f"Búsqueda '{query}': {len(matches)} coincidencia(s).\n" + ("\n".join(lines) if lines else "Sin coincidencias.")
        return DesktopToolInvocationResult(ok=True, output_text=out, data={"matches": matches, "count": len(matches)})

    def _read(self, path: str, max_chars: int = 8000) -> DesktopToolInvocationResult:
        target = self.policy.resolve_safe_path(path)
        if not target.exists() or not target.is_file():
            return DesktopToolInvocationResult(ok=False, output_text="", error=f"Archivo no encontrado: {target}")

        limit = max(200, min(int(max_chars), 50000))
        suffix = target.suffix.lower()
        if suffix == ".pdf":
            text = _extract_pdf_text(target, limit)
        elif suffix == ".json":
            raw = target.read_text(encoding="utf-8", errors="replace")
            try:
                parsed = json.loads(raw)
                text = json.dumps(parsed, ensure_ascii=False, indent=2)[:limit]
            except json.JSONDecodeError:
                text = raw[:limit]
        else:
            text = target.read_text(encoding="utf-8", errors="replace")[:limit]

        return DesktopToolInvocationResult(
            ok=True,
            output_text=f"Contenido de {target.name}:\n{text}",
            data={"path": str(target), "chars": len(text)},
        )

    def _create_folder(self, path: str) -> DesktopToolInvocationResult:
        target = self.policy.resolve_safe_path(path)
        target.mkdir(parents=True, exist_ok=True)
        return DesktopToolInvocationResult(
            ok=True,
            output_text=f"Carpeta lista: {target}",
            data={"path": str(target), "created": True},
        )

    def _write(self, path: str, content: str, mode: str = "overwrite") -> DesktopToolInvocationResult:
        target = self.policy.resolve_safe_path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        mode_norm = (mode or "overwrite").strip().lower()
        if mode_norm == "append":
            with open(target, "a", encoding="utf-8") as fh:
                fh.write(content)
        else:
            target.write_text(content, encoding="utf-8")
        return DesktopToolInvocationResult(
            ok=True,
            output_text=f"Archivo guardado en {target} ({len(content)} caracteres).",
            data={"path": str(target), "bytes": len(content.encode("utf-8")), "mode": mode_norm},
        )

    def _move_or_rename(self, source: str, destination: str) -> DesktopToolInvocationResult:
        src = self.policy.resolve_safe_path(source)
        dst = self.policy.resolve_safe_path(destination)
        if not src.exists():
            return DesktopToolInvocationResult(ok=False, output_text="", error=f"Origen no existe: {src}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        moved = shutil.move(str(src), str(dst))
        return DesktopToolInvocationResult(
            ok=True,
            output_text=f"Movido/renombrado: {src} -> {moved}",
            data={"source": str(src), "destination": str(moved)},
        )

    def _delete_to_trash(self, path: str) -> DesktopToolInvocationResult:
        target = self.policy.resolve_safe_path(path)
        if not target.exists():
            return DesktopToolInvocationResult(ok=False, output_text="", error=f"No existe la ruta: {target}")
        if _send2trash is None:
            return DesktopToolInvocationResult(
                ok=False,
                output_text="",
                error="Dependencia 'send2trash' no disponible para envío seguro a la Papelera.",
            )
        _send2trash(str(target))
        return DesktopToolInvocationResult(
            ok=True,
            output_text=f"Enviado a la Papelera de Reciclaje: {target}",
            data={"path": str(target), "trashed": True},
        )
