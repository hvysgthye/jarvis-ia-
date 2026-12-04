"""
Servidor MCP nativo de JARVIS IA (Model Context Protocol JSON-RPC 2.0 sobre stdio).
Expone herramientas y recursos seguros confinados al workspace autorizado sin
dependencias circulares con bootstrap ni runtime.
"""

import json
import os
from pathlib import Path
import sqlite3
import sys
from typing import Any, Dict, IO, List, Optional

from jarvis.skills.loader import SkillLoader


class JarvisMCPServer:
    """Servidor MCP JSON-RPC 2.0 (protocolo 2024-11-05) para consumo interno o IDEs externos."""

    PROTOCOL_VERSION = "2024-11-05"
    _IGNORED_DIRS = frozenset(
        {".git", "node_modules", ".next", "__pycache__", ".pytest_cache", ".ruff_cache", "data", ".venv", "venv"}
    )

    def __init__(
        self,
        workspace_id: str = "default_workspace",
        workspace_root: str = ".",
        skills_dir: Optional[str] = "skills",
        vector_db_path: Optional[str] = None,
        memory_engine: Optional[Any] = None,
        skill_loader: Optional[SkillLoader] = None,
    ):
        self._workspace_id = (workspace_id or "default_workspace").strip()
        self._workspace_root = Path(workspace_root or ".").resolve()
        self._skills_dir = skills_dir
        self._vector_db_path = vector_db_path
        self._memory_engine = memory_engine
        self._skill_loader = skill_loader or SkillLoader()
        if skills_dir and os.path.isdir(skills_dir) and not self._skill_loader.list_skills():
            self._skill_loader.load_directory(skills_dir)

    def _list_tools_payload(self) -> List[Dict[str, Any]]:
        return [
            {
                "name": "jarvis_system_health",
                "description": "Devuelve el estado operacional del servidor MCP, workspace activo, skills cargadas y memoria.",
                "inputSchema": {"type": "object", "properties": {}, "required": []},
            },
            {
                "name": "jarvis_list_skills",
                "description": "Lista las skills declarativas (SKILL.md) disponibles en JARVIS IA.",
                "inputSchema": {"type": "object", "properties": {}, "required": []},
            },
            {
                "name": "jarvis_search_memory",
                "description": "Busca fragmentos en la memoria híbrida FTS5/Vector del workspace activo.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Texto o palabras clave a buscar"},
                        "limit": {"type": "integer", "description": "Máximo de resultados (1-20)"},
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "jarvis_workspace_search",
                "description": "Busca archivos y coincidencias seguras dentro del directorio del workspace.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Subcadena de nombre o contenido a buscar"},
                        "subpath": {"type": "string", "description": "Subdirectorio relativo opcional"},
                        "max_results": {"type": "integer", "description": "Máximo de coincidencias (1-30)"},
                    },
                    "required": ["query"],
                },
            },
        ]

    def _tool_system_health(self) -> Dict[str, Any]:
        skills = self._skill_loader.list_skills()
        vec_exists = bool(self._vector_db_path and os.path.isfile(self._vector_db_path))
        return {
            "status": "ok",
            "server": "jarvis-mcp-server",
            "workspace_id": self._workspace_id,
            "workspace_root": str(self._workspace_root),
            "skills_loaded": len(skills),
            "skill_names": sorted(s.name for s in skills),
            "vector_db_available": vec_exists or (self._memory_engine is not None),
        }

    def _tool_list_skills(self) -> List[Dict[str, Any]]:
        return [
            {
                "name": spec.name,
                "description": spec.description,
                "allowed_tools": list(spec.allowed_tools),
                "requires_confirmation": bool(spec.requires_confirmation),
            }
            for spec in sorted(self._skill_loader.list_skills(), key=lambda s: s.name)
        ]

    def _tool_search_memory(self, query: str, limit: int = 5) -> List[Dict[str, Any]]:
        q_clean = (query or "").strip()
        if not q_clean:
            return []
        top_k = max(1, min(20, int(limit)))

        if self._memory_engine is not None and hasattr(self._memory_engine, "query_context"):
            from jarvis.memory.contracts import MemoryQuery

            res = self._memory_engine.query_context(
                MemoryQuery(query_text=q_clean, workspace_id=self._workspace_id, limit=top_k)
            )
            return [
                {
                    "memory_id": item.memory_id,
                    "content": item.content,
                    "type": getattr(item.memory_type, "name", str(item.memory_type)),
                }
                for item in (getattr(res, "items", ()) or ())
            ]

        if not self._vector_db_path or not os.path.isfile(self._vector_db_path):
            return []

        conn = sqlite3.connect(self._vector_db_path, timeout=5.0)
        try:
            like_pat = f"%{q_clean}%"
            rows = conn.execute(
                """
                SELECT memory_id, memory_type, content
                FROM vector_memory
                WHERE workspace_id = ?
                  AND lifecycle_state != 'DELETED'
                  AND content LIKE ?
                ORDER BY timestamp DESC
                LIMIT ?
                """,
                (self._workspace_id, like_pat, top_k),
            ).fetchall()
            return [
                {"memory_id": str(r[0]), "type": str(r[1]), "content": str(r[2])}
                for r in rows
            ]
        except sqlite3.Error:
            return []
        finally:
            conn.close()

    def _tool_workspace_search(self, query: str, subpath: str = "", max_results: int = 15) -> List[Dict[str, Any]]:
        q_clean = (query or "").strip().lower()
        if not q_clean:
            raise ValueError("El parámetro 'query' no puede estar vacío.")

        base = self._workspace_root
        if subpath:
            candidate = (self._workspace_root / subpath).resolve()
            if not candidate.is_relative_to(self._workspace_root):
                raise PermissionError(f"Path traversal bloqueado fuera de workspace_root: '{subpath}'")
            base = candidate

        if not base.exists():
            return []

        limit = max(1, min(30, int(max_results)))
        hits: List[Dict[str, Any]] = []

        for root, dirs, files in os.walk(base):
            dirs[:] = sorted(d for d in dirs if d not in self._IGNORED_DIRS)
            for fname in sorted(files):
                if fname.startswith(".env") or fname.endswith((".db", ".db-wal", ".db-shm", ".sqlite", ".pyc")):
                    continue
                fpath = Path(root) / fname
                try:
                    resolved = fpath.resolve()
                    if not resolved.is_relative_to(self._workspace_root):
                        continue
                except OSError:
                    continue
                rel = resolved.relative_to(self._workspace_root).as_posix()
                matched_line = ""
                if q_clean in rel.lower():
                    hits.append({"path": rel, "match": "filename"})
                else:
                    try:
                        if resolved.stat().st_size <= 262_144:
                            text = resolved.read_text(encoding="utf-8", errors="ignore")
                            for line_no, line in enumerate(text.splitlines(), 1):
                                if q_clean in line.lower():
                                    matched_line = f"L{line_no}: {line.strip()[:160]}"
                                    hits.append({"path": rel, "match": matched_line})
                                    break
                    except OSError:
                        continue
                if len(hits) >= limit:
                    return hits
        return hits

    def _call_tool(self, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        args = dict(arguments or {})
        try:
            if name == "jarvis_system_health":
                data = self._tool_system_health()
                return {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, indent=2)}], "isError": False}
            if name == "jarvis_list_skills":
                skills = self._tool_list_skills()
                return {"content": [{"type": "text", "text": json.dumps({"skills": skills}, ensure_ascii=False, indent=2)}], "isError": False}
            if name == "jarvis_search_memory":
                items = self._tool_search_memory(str(args.get("query", "")), int(args.get("limit", 5) or 5))
                return {"content": [{"type": "text", "text": json.dumps({"items": items}, ensure_ascii=False, indent=2)}], "isError": False}
            if name == "jarvis_workspace_search":
                matches = self._tool_workspace_search(
                    query=str(args.get("query", "")),
                    subpath=str(args.get("subpath", "") or ""),
                    max_results=int(args.get("max_results", 15) or 15),
                )
                return {"content": [{"type": "text", "text": json.dumps({"matches": matches}, ensure_ascii=False, indent=2)}], "isError": False}
            return {"content": [{"type": "text", "text": f"Tool MCP desconocida: '{name}'"}], "isError": True}
        except Exception as exc:  # noqa: BLE001
            return {"content": [{"type": "text", "text": f"Error ejecutando '{name}': {exc}"}], "isError": True}

    def handle_request(self, message: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Procesa un único mensaje JSON-RPC 2.0 y devuelve la respuesta (o None si es notificación)."""
        if not isinstance(message, dict):
            return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}

        req_id = message.get("id")
        method = str(message.get("method", ""))
        params = message.get("params") or {}

        if req_id is None and method.startswith("notifications/"):
            return None

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": self.PROTOCOL_VERSION,
                    "capabilities": {"tools": {}, "resources": {}},
                    "serverInfo": {"name": "jarvis-ia-mcp", "version": "1.0.0"},
                },
            }
        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": self._list_tools_payload()}}
        if method == "tools/call":
            tool_name = str(params.get("name", ""))
            tool_args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
            return {"jsonrpc": "2.0", "id": req_id, "result": self._call_tool(tool_name, tool_args)}
        if method == "resources/list":
            uri = f"jarvis://workspace/{self._workspace_id}/skills"
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "resources": [
                        {
                            "uri": uri,
                            "name": "JARVIS Declarative Skills",
                            "description": "Catálogo de skills declarativas del workspace activo.",
                            "mimeType": "application/json",
                        }
                    ]
                },
            }
        if method == "resources/read":
            uri = str(params.get("uri", ""))
            expected_uri = f"jarvis://workspace/{self._workspace_id}/skills"
            if uri == expected_uri:
                payload = json.dumps({"skills": self._tool_list_skills()}, ensure_ascii=False, indent=2)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"contents": [{"uri": uri, "mimeType": "application/json", "text": payload}]},
                }
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32002, "message": f"Resource not found: {uri}"}}

        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}

    def serve_stdio(self, stdin: Optional[IO[str]] = None, stdout: Optional[IO[str]] = None) -> None:
        if stdin is None and hasattr(sys.stdin, "reconfigure"):
            sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        if stdout is None and hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        in_stream = stdin or sys.stdin
        out_stream = stdout or sys.stdout
        for raw_line in in_stream:
            line = raw_line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                err = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
                out_stream.write(json.dumps(err, ensure_ascii=True) + "\n")
                out_stream.flush()
                continue
            response = self.handle_request(msg)
            if response is not None:
                out_stream.write(json.dumps(response, ensure_ascii=True) + "\n")
                out_stream.flush()
