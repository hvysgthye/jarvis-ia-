"""
Capacidad oficial de integración con Google Drive (GoogleDriveCapability) sobre httpx.
Soporta búsqueda, lectura de archivos, sincronización de carpeta de conocimiento hacia
MemoryEngine (FTS5/Vector) o CognitiveMemoryStore, y escritura con confirmación (ADR-002).
"""

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx

from jarvis.agents.contracts import AgentTaskRequest
from .base import BaseCapability
from .contracts import CapabilityResult, CapabilityTrustLevel
import logging

_logger = logging.getLogger(__name__)


class GoogleDriveCapability(BaseCapability):
    """
    Capacidad de integración con Google Drive.
    - Lectura / búsqueda / sincronización de conocimiento: permiso ('execute', 'read').
    - Subida / creación / movimiento / eliminación: permiso ('execute', 'write') + confirmación ADR-002.
    """

    READ_ACTIONS = ("search_files", "list_files", "read_file_content", "sync_knowledge_folder")
    WRITE_ACTIONS = ("upload_file", "create_folder", "move_file", "delete_file")
    DRIVE_API_BASE = "https://www.googleapis.com/drive/v3"
    DRIVE_UPLOAD_BASE = "https://www.googleapis.com/upload/drive/v3"

    def __init__(
        self,
        client: Optional[Any] = None,
        secret_vault: Optional[Any] = None,
        memory_engine: Optional[Any] = None,
        local_sync_root: Optional[str] = None,
        cli_binary: Optional[str] = None,
        transport: Optional[httpx.BaseTransport] = None,
    ):
        self._client = client
        self._secret_vault = secret_vault
        self._memory_engine = memory_engine
        self._local_sync_root = Path(local_sync_root).resolve() if local_sync_root else None
        self._cli_binary = cli_binary
        self._transport = transport

    @property
    def capability_name(self) -> str:
        return "GDRIVE_CAPABILITY"

    @property
    def trust_level(self) -> CapabilityTrustLevel:
        return CapabilityTrustLevel.EXTERNAL_INTEGRATION

    @property
    def allowed_effects(self) -> Tuple[str, ...]:
        return ("memory", "network", "external_api")

    def required_permissions(self, request: AgentTaskRequest) -> Tuple[str, ...]:
        action = str((request.parameters or {}).get("action", "search_files")).strip().lower()
        if action in self.WRITE_ACTIONS:
            return ("execute", "write")
        return ("execute", "read")

    def confirmation_required(self, request: AgentTaskRequest) -> bool:
        action = str((request.parameters or {}).get("action", "search_files")).strip().lower()
        return action in self.WRITE_ACTIONS

    def _make_client(self, timeout: float = 20.0) -> httpx.Client:
        kwargs: Dict[str, Any] = {"timeout": timeout}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.Client(**kwargs)

    def _resolve_access_token(
        self,
        workspace_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> Optional[str]:
        ws = (workspace_id or "default_workspace").strip() or "default_workspace"
        uid = (user_id or "default_user").strip() or "default_user"
        scoped_prefix = f"oauth:google:{ws}:{uid}:"

        if self._secret_vault is not None:
            try:
                tok = (
                    self._secret_vault.get_secret(f"{scoped_prefix}GDRIVE_ACCESS_TOKEN")
                    or self._secret_vault.get_secret(f"{scoped_prefix}GOOGLE_ACCESS_TOKEN")
                    or self._secret_vault.get_secret("GDRIVE_ACCESS_TOKEN")
                    or self._secret_vault.get_secret("GOOGLE_ACCESS_TOKEN")
                )
                if tok:
                    return str(tok).strip()
            except Exception as _exc:
                _logger.debug("Suppressed non-fatal exception: %s", _exc)
        env_tok = os.environ.get("GDRIVE_ACCESS_TOKEN") or os.environ.get("GOOGLE_ACCESS_TOKEN")
        if env_tok and env_tok.strip():
            return env_tok.strip()

        refresh_tok = os.environ.get("GOOGLE_REFRESH_TOKEN")
        client_id = os.environ.get("GOOGLE_CLIENT_ID")
        client_secret = os.environ.get("GOOGLE_CLIENT_SECRET")
        if self._secret_vault is not None:
            try:
                refresh_tok = (
                    self._secret_vault.get_secret(f"{scoped_prefix}GOOGLE_REFRESH_TOKEN")
                    or refresh_tok
                    or self._secret_vault.get_secret("GOOGLE_REFRESH_TOKEN")
                )
                client_id = (
                    self._secret_vault.get_secret(f"{scoped_prefix}GOOGLE_CLIENT_ID")
                    or client_id
                    or self._secret_vault.get_secret("GOOGLE_CLIENT_ID")
                )
                client_secret = (
                    self._secret_vault.get_secret(f"{scoped_prefix}GOOGLE_CLIENT_SECRET")
                    or client_secret
                    or self._secret_vault.get_secret("GOOGLE_CLIENT_SECRET")
                )
            except Exception as _exc:
                _logger.debug("Suppressed non-fatal exception: %s", _exc)

        if refresh_tok and client_id and client_secret:
            with self._make_client(timeout=15.0) as client:
                resp = client.post(
                    "https://oauth2.googleapis.com/token",
                    data={
                        "client_id": client_id,
                        "client_secret": client_secret,
                        "refresh_token": refresh_tok,
                        "grant_type": "refresh_token",
                    },
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                )
                resp.raise_for_status()
                token_payload = resp.json()
                access_token = token_payload.get("access_token")
                if access_token and self._secret_vault is not None and hasattr(self._secret_vault, "set_secret"):
                    try:
                        self._secret_vault.set_secret(f"{scoped_prefix}GDRIVE_ACCESS_TOKEN", access_token)
                        self._secret_vault.set_secret(f"{scoped_prefix}GOOGLE_ACCESS_TOKEN", access_token)
                    except Exception as _exc:
                        _logger.debug("Suppressed non-fatal exception: %s", _exc)
                return access_token
        return None

    def _rest_json(self, method: str, url: str, token: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        with self._make_client(timeout=20.0) as client:
            resp = client.request(method.upper(), url, headers=headers, json=payload)
            resp.raise_for_status()
            return resp.json() if resp.text.strip() else {}

    def _rest_download_text(self, url: str, token: str) -> str:
        with self._make_client(timeout=20.0) as client:
            resp = client.get(url, headers={"Authorization": f"Bearer {token}"})
            resp.raise_for_status()
            return resp.text

    def _run_cli(self, args: List[str]) -> Dict[str, Any]:
        binary = self._cli_binary or shutil.which("gdrive")
        if not binary:
            raise RuntimeError("GDRIVE_CLI_UNAVAILABLE")
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        proc = subprocess.run(
            [binary, *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=25,
            check=False,
            shell=False,
            creationflags=creationflags,
        )
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip() or f"gdrive CLI salió con código {proc.returncode}")
        out = (proc.stdout or "").strip()
        if not out:
            return {"raw": ""}
        try:
            return {"json": json.loads(out), "raw": out}
        except ValueError:
            return {"raw": out}

    @staticmethod
    def _parse_cli_files(cli_out: Dict[str, Any]) -> List[Dict[str, Any]]:
        json_payload = cli_out.get("json")
        if isinstance(json_payload, list):
            items = json_payload
        elif isinstance(json_payload, dict) and isinstance(json_payload.get("files"), list):
            items = json_payload["files"]
        else:
            items = None

        if items is not None:
            normalized: List[Dict[str, Any]] = []
            for item in items:
                if isinstance(item, dict):
                    normalized.append({
                        "id": str(item.get("id") or item.get("file_id") or ""),
                        "name": str(item.get("name") or item.get("title") or item.get("id") or ""),
                        "mimeType": str(item.get("mimeType") or item.get("mime_type") or "application/octet-stream"),
                    })
            return normalized

        files: List[Dict[str, Any]] = []
        raw = str(cli_out.get("raw") or "")
        for raw_line in raw.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            if line.startswith("{") and line.endswith("}"):
                try:
                    obj = json.loads(line)
                    if isinstance(obj, dict):
                        files.append({
                            "id": str(obj.get("id") or obj.get("file_id") or ""),
                            "name": str(obj.get("name") or obj.get("title") or obj.get("id") or ""),
                            "mimeType": str(obj.get("mimeType") or obj.get("mime_type") or "application/octet-stream"),
                        })
                        continue
                except ValueError:
                    pass
            if set(line) <= {"-", "=", " "}:
                continue
            if "\t" in line:
                parts = [p.strip() for p in line.split("\t") if p.strip()]
            elif "|" in line:
                parts = [p.strip() for p in line.split("|") if p.strip()]
            elif "  " in line:
                parts = [p.strip() for p in re.split(r"\s{2,}", line) if p.strip()]
            else:
                cleaned = line[2:].strip() if line.startswith("- ") else line
                parts = cleaned.split(None, 2)
            if not parts:
                continue
            if parts[0].lower() in ("id", "file_id") and len(parts) > 1 and parts[1].lower() in ("name", "title"):
                continue
            fid = parts[0]
            fname = parts[1] if len(parts) >= 2 else fid
            raw_mime = parts[2] if len(parts) >= 3 else "application/octet-stream"
            mime = "application/vnd.google-apps.folder" if raw_mime.strip().lower() == "folder" else raw_mime
            files.append({"id": fid, "name": fname, "mimeType": mime})
        return files

    def _read_file_via_cli(self, file_id: str) -> str:
        with tempfile.TemporaryDirectory() as tmp_dir:
            out_path = Path(tmp_dir) / "drive_export.txt"
            cli_out: Dict[str, Any] = {}
            exported = False
            try:
                cli_out = self._run_cli(["readonly", "export", file_id, str(out_path), "--format", "txt"])
                exported = out_path.is_file() and out_path.stat().st_size > 0
            except Exception:
                exported = False

            if not exported:
                cli_out = self._run_cli(["readonly", "download", file_id, "--out", str(out_path)])

            if out_path.is_file():
                return out_path.read_text(encoding="utf-8", errors="replace")
            return str(cli_out.get("raw") or "")

    @staticmethod
    def _chunk_text_for_arb19(text: str, max_bytes: int = 460) -> List[str]:
        """Fragmenta contenido en bloques <= 512 bytes UTF-8 para cumplir invariante ARB-19."""
        clean = " ".join((text or "").split())
        if not clean:
            return []
        chunks: List[str] = []
        current = ""
        for word in clean.split(" "):
            candidate = f"{current} {word}".strip() if current else word
            if len(candidate.encode("utf-8")) <= max_bytes:
                current = candidate
            else:
                if current:
                    chunks.append(current)
                trimmed = word
                while len(trimmed.encode("utf-8")) > max_bytes:
                    trimmed = trimmed[:-1]
                current = trimmed
        if current:
            chunks.append(current)
        return chunks

    def _index_documents_to_cognitive_memory(
        self,
        workspace_id: str,
        documents: List[Dict[str, Any]],
    ) -> int:
        if self._memory_engine is None or not documents:
            return 0

        indexed = 0
        if hasattr(self._memory_engine, "evaluate_and_store"):
            from jarvis.memory.contracts import MemoryType as MemType

            for doc in documents:
                doc_id = str(doc.get("id") or doc.get("name") or f"doc_{indexed}")
                doc_name = str(doc.get("name") or doc_id)
                content = str(doc.get("content") or doc.get("text") or "")
                prefix = f"[Drive:{doc_name[:40]}] "
                max_chunk_bytes = max(120, 480 - len(prefix.encode("utf-8")))
                for idx, chunk in enumerate(self._chunk_text_for_arb19(content, max_bytes=max_chunk_bytes)):
                    try:
                        self._memory_engine.evaluate_and_store(
                            workspace_id=workspace_id,
                            content=f"{prefix}{chunk}",
                            proposed_type=MemType.SEMANTIC,
                            metadata={"source": "gdrive", "doc_id": doc_id, "doc_name": doc_name, "chunk": idx},
                        )
                        indexed += 1
                    except Exception:
                        continue
            return indexed

        store = getattr(self._memory_engine, "store", self._memory_engine)
        if not hasattr(store, "upsert_projection"):
            return 0

        from jarvis.memory.models import CognitiveMemory, Lifecycle, MemoryType

        base_seq = int(store.get_last_sequence_number(workspace_id) or 0) + 1
        now = time.time()
        for doc in documents:
            doc_id = str(doc.get("id") or doc.get("name") or f"doc_{indexed}")
            doc_name = str(doc.get("name") or doc_id)
            content = str(doc.get("content") or doc.get("text") or "")
            prefix = f"[Drive:{doc_name[:40]}] "
            max_chunk_bytes = max(120, 480 - len(prefix.encode("utf-8")))
            chunks = self._chunk_text_for_arb19(content, max_bytes=max_chunk_bytes)
            for idx, chunk in enumerate(chunks):
                mem = CognitiveMemory(
                    memory_id=f"drv_{doc_id}_{idx}",
                    proposal_event_id=f"evt_drv_{workspace_id}_{doc_id}_{idx}",
                    causation_id=f"drive_sync_{doc_id}",
                    correlation_id=f"drive_sync_{workspace_id}",
                    workspace_id=workspace_id,
                    type=MemoryType.FACT,
                    lifecycle=Lifecycle.ACTIVE,
                    content=f"{prefix}{chunk}",
                    timestamp=now,
                )
                try:
                    store.upsert_projection(mem, base_seq)
                    indexed += 1
                    base_seq += 1
                except Exception:
                    continue
        return indexed

    def _execute_with_client(self, action: str, params: Dict[str, Any], workspace_id: str) -> CapabilityResult:
        query = str(params.get("query") or "").strip()
        folder_id = str(params.get("folder_id") or "root").strip()

        if action in ("search_files", "list_files"):
            files = list(self._client.search_files(query=query, folder_id=folder_id))
            lines = [f"- {f.get('name')} (id: {f.get('id')}, tipo: {f.get('mimeType', 'desconocido')})" for f in files]
            text = f"Archivos encontrados en Drive ({len(files)}):\n" + "\n".join(lines) if files else "No se encontraron archivos en Drive."
            return CapabilityResult(success=True, output_text=text, data={"action": action, "files": files, "count": len(files)})

        if action == "read_file_content":
            file_id = str(params.get("file_id") or "").strip()
            if not file_id:
                return CapabilityResult(success=False, output_text="", error_message="Falta parámetro obligatorio: file_id.")
            content = self._client.read_file_content(file_id)
            return CapabilityResult(
                success=True,
                output_text=str(content),
                data={"action": action, "file_id": file_id, "content": content},
            )

        if action == "sync_knowledge_folder":
            target_ws = str(params.get("target_workspace_id") or workspace_id)
            docs = list(self._client.list_folder_documents(folder_id=folder_id))
            indexed_chunks = self._index_documents_to_cognitive_memory(target_ws, docs)
            return CapabilityResult(
                success=True,
                output_text=f"Carpeta '{folder_id}' sincronizada: {len(docs)} documentos ({indexed_chunks} fragmentos indexados en {target_ws}).",
                data={"action": action, "folder_id": folder_id, "documents_count": len(docs), "indexed_chunks": indexed_chunks, "documents": docs},
            )

        if action == "upload_file":
            name = str(params.get("name") or params.get("filename") or "").strip()
            content = str(params.get("content") or "")
            if not name:
                return CapabilityResult(success=False, output_text="", error_message="Falta parámetro obligatorio: name.")
            uploaded = self._client.upload_file(name=name, content=content, folder_id=folder_id)
            return CapabilityResult(
                success=True,
                output_text=f"Archivo '{name}' subido correctamente a Google Drive.",
                data={"action": action, "uploaded": uploaded},
            )

        if action == "create_folder":
            name = str(params.get("name") or "").strip()
            if not name:
                return CapabilityResult(success=False, output_text="", error_message="Falta parámetro obligatorio: name.")
            created = self._client.create_folder(name=name, folder_id=folder_id)
            return CapabilityResult(
                success=True,
                output_text=f"Carpeta '{name}' creada correctamente en Google Drive.",
                data={"action": action, "folder": created},
            )

        if action == "move_file":
            file_id = str(params.get("file_id") or "").strip()
            target_folder_id = str(
                params.get("target_folder_id") or params.get("new_parent_id") or params.get("folder_id") or ""
            ).strip()
            if not file_id or not target_folder_id:
                return CapabilityResult(
                    success=False,
                    output_text="",
                    error_message="Faltan parámetros obligatorios: file_id y target_folder_id.",
                )
            moved = self._client.move_file(file_id=file_id, target_folder_id=target_folder_id)
            return CapabilityResult(
                success=True,
                output_text=f"Archivo '{file_id}' movido a carpeta '{target_folder_id}'.",
                data={"action": action, "file": moved},
            )

        if action == "delete_file":
            file_id = str(params.get("file_id") or "").strip()
            if not file_id:
                return CapabilityResult(success=False, output_text="", error_message="Falta parámetro obligatorio: file_id.")
            deleted = self._client.delete_file(file_id=file_id)
            return CapabilityResult(
                success=True,
                output_text=f"Archivo '{file_id}' enviado a la Papelera de Google Drive.",
                data={"action": action, "file": deleted},
            )

        return CapabilityResult(success=False, output_text="", error_message=f"Acción Google Drive no soportada: {action}")

    def _execute_via_rest(self, action: str, params: Dict[str, Any], token: str, workspace_id: str) -> CapabilityResult:
        query = str(params.get("query") or "").strip()
        folder_id = str(params.get("folder_id") or "").strip()

        if action in ("search_files", "list_files"):
            clauses = ["trashed = false"]
            if query:
                safe_q = query.replace("'", "\\'")
                clauses.append(f"name contains '{safe_q}'")
            if folder_id:
                clauses.append(f"'{folder_id}' in parents")
            qs = urllib.parse.urlencode({
                "q": " and ".join(clauses),
                "pageSize": int(params.get("max_results", 15)),
                "fields": "files(id,name,mimeType,modifiedTime,webViewLink)",
            })
            res = self._rest_json("GET", f"{self.DRIVE_API_BASE}/files?{qs}", token)
            files = res.get("files", [])
            lines = [f"- {f.get('name')} (id: {f.get('id')})" for f in files]
            text = f"Archivos en Drive ({len(files)}):\n" + "\n".join(lines) if files else "No se encontraron archivos en Drive."
            return CapabilityResult(success=True, output_text=text, data={"action": action, "files": files, "count": len(files), "backend": "rest"})

        if action == "read_file_content":
            file_id = str(params.get("file_id") or "").strip()
            if not file_id:
                return CapabilityResult(success=False, output_text="", error_message="Falta parámetro obligatorio: file_id.")
            meta = self._rest_json("GET", f"{self.DRIVE_API_BASE}/files/{file_id}?fields=id,name,mimeType", token)
            mime = meta.get("mimeType", "")
            if mime == "application/vnd.google-apps.document":
                url = f"{self.DRIVE_API_BASE}/files/{file_id}/export?mimeType=text/plain"
            elif mime == "application/vnd.google-apps.spreadsheet":
                url = f"{self.DRIVE_API_BASE}/files/{file_id}/export?mimeType=text/csv"
            else:
                url = f"{self.DRIVE_API_BASE}/files/{file_id}?alt=media"
            content = self._rest_download_text(url, token)
            return CapabilityResult(
                success=True,
                output_text=content[:8000],
                data={"action": action, "file": meta, "content": content[:8000], "backend": "rest"},
            )

        if action == "sync_knowledge_folder":
            target_ws = str(params.get("target_workspace_id") or workspace_id)
            if not folder_id:
                return CapabilityResult(success=False, output_text="", error_message="Falta parámetro obligatorio: folder_id.")
            qs = urllib.parse.urlencode({
                "q": f"'{folder_id}' in parents and trashed = false",
                "pageSize": 25,
                "fields": "files(id,name,mimeType)",
            })
            listing = self._rest_json("GET", f"{self.DRIVE_API_BASE}/files?{qs}", token)
            docs: List[Dict[str, Any]] = []
            for f in listing.get("files", []):
                fid = f.get("id")
                mime = f.get("mimeType", "")
                if not fid or mime == "application/vnd.google-apps.folder":
                    continue
                try:
                    if mime == "application/vnd.google-apps.document":
                        url = f"{self.DRIVE_API_BASE}/files/{fid}/export?mimeType=text/plain"
                    else:
                        url = f"{self.DRIVE_API_BASE}/files/{fid}?alt=media"
                    text = self._rest_download_text(url, token)
                    docs.append({"id": fid, "name": f.get("name", fid), "content": text})
                except Exception:
                    continue
            indexed = self._index_documents_to_cognitive_memory(target_ws, docs)
            return CapabilityResult(
                success=True,
                output_text=f"Sincronizados {len(docs)} documentos de Drive ({indexed} fragmentos en '{target_ws}').",
                data={"action": action, "documents_count": len(docs), "indexed_chunks": indexed, "backend": "rest"},
            )

        if action == "upload_file":
            name = str(params.get("name") or params.get("filename") or "").strip()
            content = str(params.get("content") or "")
            if not name:
                return CapabilityResult(success=False, output_text="", error_message="Falta parámetro obligatorio: name.")
            metadata: Dict[str, Any] = {"name": name}
            if folder_id:
                metadata["parents"] = [folder_id]
            created = self._rest_json("POST", f"{self.DRIVE_API_BASE}/files", token, metadata)
            fid = created.get("id")
            if fid and content:
                with self._make_client(timeout=20.0) as client:
                    resp = client.patch(
                        f"{self.DRIVE_UPLOAD_BASE}/files/{fid}?uploadType=media",
                        content=content.encode("utf-8"),
                        headers={"Authorization": f"Bearer {token}", "Content-Type": "text/plain; charset=utf-8"},
                    )
                    resp.raise_for_status()
            return CapabilityResult(
                success=True,
                output_text=f"Archivo '{name}' subido a Drive (id: {fid}).",
                data={"action": action, "file": created, "backend": "rest"},
            )

        if action == "create_folder":
            name = str(params.get("name") or "").strip()
            if not name:
                return CapabilityResult(success=False, output_text="", error_message="Falta parámetro obligatorio: name.")
            metadata = {
                "name": name,
                "mimeType": "application/vnd.google-apps.folder",
            }
            if folder_id:
                metadata["parents"] = [folder_id]
            created = self._rest_json("POST", f"{self.DRIVE_API_BASE}/files", token, metadata)
            return CapabilityResult(
                success=True,
                output_text=f"Carpeta '{name}' creada en Google Drive (id: {created.get('id')}).",
                data={"action": action, "folder": created, "backend": "rest"},
            )

        if action == "move_file":
            file_id = str(params.get("file_id") or "").strip()
            target_folder_id = str(
                params.get("target_folder_id") or params.get("new_parent_id") or params.get("folder_id") or ""
            ).strip()
            if not file_id or not target_folder_id:
                return CapabilityResult(
                    success=False,
                    output_text="",
                    error_message="Faltan parámetros obligatorios: file_id y target_folder_id.",
                )
            meta = self._rest_json("GET", f"{self.DRIVE_API_BASE}/files/{file_id}?fields=id,name,parents", token)
            prev_parents = ",".join(str(p) for p in (meta.get("parents") or []) if p)
            qs_params: Dict[str, str] = {"addParents": target_folder_id, "fields": "id,name,parents"}
            if prev_parents:
                qs_params["removeParents"] = prev_parents
            qs = urllib.parse.urlencode(qs_params)
            moved = self._rest_json("PATCH", f"{self.DRIVE_API_BASE}/files/{file_id}?{qs}", token, {})
            return CapabilityResult(
                success=True,
                output_text=f"Archivo '{meta.get('name') or file_id}' movido a '{target_folder_id}'.",
                data={"action": action, "file": moved, "backend": "rest"},
            )

        if action == "delete_file":
            file_id = str(params.get("file_id") or "").strip()
            if not file_id:
                return CapabilityResult(success=False, output_text="", error_message="Falta parámetro obligatorio: file_id.")
            trashed = self._rest_json(
                "PATCH",
                f"{self.DRIVE_API_BASE}/files/{file_id}?fields=id,name,trashed",
                token,
                {"trashed": True},
            )
            return CapabilityResult(
                success=True,
                output_text=f"Archivo '{trashed.get('name') or file_id}' enviado a la Papelera de Google Drive.",
                data={"action": action, "file": trashed, "trashed": True, "backend": "rest"},
            )

        return CapabilityResult(success=False, output_text="", error_message=f"Acción Google Drive REST no soportada: {action}")

    def _execute_via_local_folder(self, action: str, params: Dict[str, Any], workspace_id: str) -> CapabilityResult:
        if self._local_sync_root is None or not self._local_sync_root.exists():
            raise RuntimeError("LOCAL_DRIVE_SYNC_UNAVAILABLE")

        if action in ("search_files", "list_files"):
            query = str(params.get("query") or "").lower()
            files = []
            for p in self._local_sync_root.rglob("*"):
                if p.is_file() and (not query or query in p.name.lower()):
                    files.append({"id": str(p.relative_to(self._local_sync_root).as_posix()), "name": p.name, "mimeType": "text/plain"})
            text = f"Archivos locales sincronizados ({len(files)}):\n" + "\n".join(f"- {f['name']}" for f in files)
            return CapabilityResult(success=True, output_text=text, data={"action": action, "files": files, "count": len(files), "backend": "local_sync"})

        if action == "sync_knowledge_folder":
            target_ws = str(params.get("target_workspace_id") or workspace_id)
            docs = []
            for p in self._local_sync_root.rglob("*"):
                if p.is_file() and p.suffix.lower() in (".txt", ".md", ".json", ".csv"):
                    docs.append({
                        "id": p.stem,
                        "name": p.name,
                        "content": p.read_text(encoding="utf-8", errors="replace"),
                    })
            indexed = self._index_documents_to_cognitive_memory(target_ws, docs)
            return CapabilityResult(
                success=True,
                output_text=f"Carpeta local sincronizada: {len(docs)} archivos ({indexed} fragmentos indexados).",
                data={"action": action, "documents_count": len(docs), "indexed_chunks": indexed, "backend": "local_sync"},
            )

        raise RuntimeError(f"Acción '{action}' no disponible en modo carpeta local.")

    def _execute_via_cli(self, action: str, params: Dict[str, Any], workspace_id: str = "default_workspace") -> CapabilityResult:
        query = str(params.get("query") or "").strip()
        folder_id = str(params.get("folder_id") or "").strip()
        max_results = max(1, min(100, int(params.get("max_results", 25))))

        if action == "list_files":
            args = ["readonly", "ls", *([folder_id] if folder_id else []), "--max", str(max_results)]
            cli_out = self._run_cli(args)
            files = self._parse_cli_files(cli_out)
            lines = [f"- {f.get('name')} (id: {f.get('id')})" for f in files]
            text = f"Archivos en Drive ({len(files)}):\n" + "\n".join(lines) if files else (cli_out.get("raw") or "Sin resultados en Google Drive.")
            return CapabilityResult(
                success=True,
                output_text=text,
                data={"action": action, "files": files, "count": len(files), "backend": "cli"},
            )

        if action == "search_files":
            if not query:
                args = ["readonly", "ls", *([folder_id] if folder_id else []), "--max", str(max_results)]
            else:
                args = [
                    "readonly",
                    "search",
                    "--name-contains",
                    query,
                    *(["--parent-id", folder_id] if folder_id else []),
                ]
            cli_out = self._run_cli(args)
            files = self._parse_cli_files(cli_out)
            lines = [f"- {f.get('name')} (id: {f.get('id')})" for f in files]
            text = f"Archivos en Drive ({len(files)}):\n" + "\n".join(lines) if files else (cli_out.get("raw") or "Sin resultados en Google Drive.")
            return CapabilityResult(
                success=True,
                output_text=text,
                data={"action": action, "files": files, "count": len(files), "backend": "cli"},
            )

        if action == "read_file_content":
            file_id = str(params.get("file_id") or "").strip()
            if not file_id:
                return CapabilityResult(success=False, output_text="", error_message="Falta parámetro obligatorio: file_id.")
            content = self._read_file_via_cli(file_id)
            return CapabilityResult(
                success=True,
                output_text=content[:8000],
                data={"action": action, "file_id": file_id, "content": content[:8000], "backend": "cli"},
            )

        if action == "sync_knowledge_folder":
            target_ws = str(params.get("target_workspace_id") or workspace_id)
            args = ["readonly", "ls", *([folder_id] if folder_id else []), "--max", str(max_results)]
            cli_out = self._run_cli(args)
            files = self._parse_cli_files(cli_out)
            docs: List[Dict[str, Any]] = []
            for f in files:
                fid = str(f.get("id") or "").strip()
                mime = str(f.get("mimeType") or "")
                if not fid or mime == "application/vnd.google-apps.folder":
                    continue
                try:
                    text = self._read_file_via_cli(fid)
                    if text.strip():
                        docs.append({"id": fid, "name": f.get("name") or fid, "content": text})
                except Exception:
                    continue
            indexed = self._index_documents_to_cognitive_memory(target_ws, docs)
            return CapabilityResult(
                success=True,
                output_text=f"Sincronizados {len(docs)} documentos de Drive ({indexed} fragmentos en '{target_ws}').",
                data={"action": action, "documents_count": len(docs), "indexed_chunks": indexed, "backend": "cli"},
            )

        if action == "upload_file":
            local_path = str(params.get("local_path") or "").strip()
            if not local_path:
                return CapabilityResult(success=False, output_text="", error_message="Falta parámetro 'local_path' para CLI gdrive.")
            cli_out = self._run_cli(["mutate", "upload", local_path])
            return CapabilityResult(
                success=True,
                output_text=cli_out.get("raw") or "Archivo subido vía gdrive CLI.",
                data={"action": action, "backend": "cli"},
            )

        if action == "create_folder":
            name = str(params.get("name") or "").strip()
            if not name:
                return CapabilityResult(success=False, output_text="", error_message="Falta parámetro obligatorio: name.")
            args = ["mutate", "mkdir", name, *(["--parent-id", folder_id] if folder_id else [])]
            cli_out = self._run_cli(args)
            return CapabilityResult(
                success=True,
                output_text=cli_out.get("raw") or f"Carpeta '{name}' creada vía gdrive CLI.",
                data={"action": action, "backend": "cli"},
            )

        if action == "delete_file":
            file_id = str(params.get("file_id") or "").strip()
            if not file_id:
                return CapabilityResult(success=False, output_text="", error_message="Falta parámetro obligatorio: file_id.")
            cli_out = self._run_cli(["mutate", "delete", file_id])
            return CapabilityResult(
                success=True,
                output_text=cli_out.get("raw") or f"Archivo '{file_id}' enviado a la Papelera vía gdrive CLI.",
                data={"action": action, "backend": "cli"},
            )

        return CapabilityResult(success=False, output_text="", error_message=f"Acción gdrive CLI no soportada: {action}")

    def execute(self, request: AgentTaskRequest) -> CapabilityResult:
        params = dict(request.parameters or {})
        action = str(params.get("action", "search_files")).strip().lower()
        workspace_id = request.execution_context.workspace_id if request.execution_context else "default_workspace"

        try:
            if self._client is not None:
                return self._execute_with_client(action, params, workspace_id)

            token = self._resolve_access_token(
                workspace_id=workspace_id,
                user_id=request.execution_context.user_id,
            )
            if token:
                return self._execute_via_rest(action, params, token, workspace_id)

            if self._cli_binary or shutil.which("gdrive"):
                return self._execute_via_cli(action, params, workspace_id)

            if self._local_sync_root is not None and self._local_sync_root.exists():
                return self._execute_via_local_folder(action, params, workspace_id)

            return CapabilityResult(
                success=False,
                output_text="",
                error_message="GDRIVE_NOT_CONFIGURED: Configura GDRIVE_ACCESS_TOKEN (o GOOGLE_ACCESS_TOKEN) en .env o conecta el plugin gdrive.",
            )
        except httpx.HTTPStatusError as http_err:
            return CapabilityResult(
                success=False,
                output_text="",
                error_message=f"Error HTTP de Google Drive API ({http_err.response.status_code}).",
            )
        except Exception as exc:
            return CapabilityResult(
                success=False,
                output_text="",
                error_message=f"Error ejecutando GoogleDriveCapability ({action}): {exc}",
            )
