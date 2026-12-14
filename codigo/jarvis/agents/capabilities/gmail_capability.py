"""
Capacidad oficial de integración con Gmail (GmailCapability) sobre httpx.
Soporta lectura, búsqueda, resúmenes, creación de borradores y envío/respuesta
con confirmación explícita obligatoria (ADR-002).
"""

import base64
from email.message import EmailMessage
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

import httpx

from jarvis.adapters.contracts import LLMRequest
from jarvis.agents.contracts import AgentTaskRequest
from .base import BaseCapability
from .contracts import CapabilityResult, CapabilityTrustLevel
import logging

_logger = logging.getLogger(__name__)


class GmailCapability(BaseCapability):
    """
    Capacidad de integración con Gmail.
    - Lectura / búsqueda / resumen / borradores: requieren permiso ('execute', 'read').
    - Envío / respuesta / borrado: requieren permiso ('execute', 'write') y confirmación ADR-002.
    """

    READ_ACTIONS = ("list_messages", "list_unread", "read_message", "summarize_inbox", "create_draft")
    WRITE_ACTIONS = ("send_email", "reply_email", "trash_message")
    GMAIL_API_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"

    def __init__(
        self,
        client: Optional[Any] = None,
        secret_vault: Optional[Any] = None,
        llm_adapter: Optional[Any] = None,
        cli_binary: Optional[str] = None,
        transport: Optional[httpx.BaseTransport] = None,
    ):
        self._client = client
        self._secret_vault = secret_vault
        self._llm_adapter = llm_adapter
        self._cli_binary = cli_binary
        self._transport = transport

    @property
    def capability_name(self) -> str:
        return "GMAIL_CAPABILITY"

    @property
    def trust_level(self) -> CapabilityTrustLevel:
        return CapabilityTrustLevel.EXTERNAL_INTEGRATION

    @property
    def allowed_effects(self) -> Tuple[str, ...]:
        return ("memory", "network", "external_api")

    def required_permissions(self, request: AgentTaskRequest) -> Tuple[str, ...]:
        action = str((request.parameters or {}).get("action", "list_unread")).strip().lower()
        if action in self.WRITE_ACTIONS:
            return ("execute", "write")
        return ("execute", "read")

    def confirmation_required(self, request: AgentTaskRequest) -> bool:
        action = str((request.parameters or {}).get("action", "list_unread")).strip().lower()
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
                    self._secret_vault.get_secret(f"{scoped_prefix}GMAIL_ACCESS_TOKEN")
                    or self._secret_vault.get_secret(f"{scoped_prefix}GOOGLE_ACCESS_TOKEN")
                    or self._secret_vault.get_secret("GMAIL_ACCESS_TOKEN")
                    or self._secret_vault.get_secret("GOOGLE_ACCESS_TOKEN")
                )
                if tok:
                    return str(tok).strip()
            except Exception as _exc:
                _logger.debug("Suppressed non-fatal exception: %s", _exc)
        env_tok = os.environ.get("GMAIL_ACCESS_TOKEN") or os.environ.get("GOOGLE_ACCESS_TOKEN")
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
                        self._secret_vault.set_secret(f"{scoped_prefix}GMAIL_ACCESS_TOKEN", access_token)
                        self._secret_vault.set_secret(f"{scoped_prefix}GOOGLE_ACCESS_TOKEN", access_token)
                    except Exception as _exc:
                        _logger.debug("Suppressed non-fatal exception: %s", _exc)
                return access_token
        return None

    def _rest_request(
        self,
        method: str,
        path: str,
        token: str,
        payload: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        url = f"{self.GMAIL_API_BASE}/{path.lstrip('/')}"
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        }
        with self._make_client(timeout=20.0) as client:
            resp = client.request(method.upper(), url, headers=headers, json=payload)
            resp.raise_for_status()
            if not resp.text.strip():
                return {}
            return resp.json()

    def _run_cli(self, args: List[str]) -> Dict[str, Any]:
        binary = self._cli_binary or shutil.which("gmail")
        if not binary:
            raise RuntimeError("GMAIL_CLI_UNAVAILABLE")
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
            raise RuntimeError(proc.stderr.strip() or f"gmail CLI salió con código {proc.returncode}")
        out = (proc.stdout or "").strip()
        if not out:
            return {"raw": ""}
        try:
            return {"json": json.loads(out), "raw": out}
        except ValueError:
            return {"raw": out}

    @staticmethod
    def _normalize_cli_messages(raw_json: Any) -> List[Dict[str, Any]]:
        if isinstance(raw_json, list):
            items = raw_json
        elif isinstance(raw_json, dict):
            candidate = (
                raw_json.get("messages")
                or raw_json.get("threads")
                or raw_json.get("items")
                or raw_json.get("results")
            )
            if isinstance(candidate, list):
                items = candidate
            elif "id" in raw_json or "subject" in raw_json:
                items = [raw_json]
            else:
                items = []
        else:
            items = []

        normalized: List[Dict[str, Any]] = []
        for item in items:
            if isinstance(item, dict):
                normalized.append({
                    **item,
                    "id": item.get("id") or item.get("message_id") or item.get("threadId") or "",
                    "from": item.get("from") or item.get("sender") or item.get("From") or "",
                    "subject": item.get("subject") or item.get("Subject") or "",
                    "snippet": item.get("snippet") or item.get("body") or "",
                    "date": item.get("date") or item.get("Date") or "",
                })
        return normalized

    @staticmethod
    def _build_raw_mime(to_addr: str, subject: str, body: str, thread_id: Optional[str] = None) -> Dict[str, Any]:
        msg = EmailMessage()
        msg["To"] = to_addr
        msg["Subject"] = subject
        msg.set_content(body)
        encoded = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
        payload: Dict[str, Any] = {"raw": encoded}
        if thread_id:
            payload["threadId"] = thread_id
        return payload

    def _summarize_messages(self, messages: List[Dict[str, Any]], query: str) -> str:
        if not messages:
            return f"No se encontraron correos para el criterio '{query}'."

        lines = []
        for idx, msg in enumerate(messages[:10], start=1):
            sender = msg.get("from") or msg.get("sender") or "Desconocido"
            subject = msg.get("subject") or "(Sin asunto)"
            snippet = (msg.get("snippet") or msg.get("body") or "")[:140].replace("\n", " ")
            lines.append(f"{idx}. De: {sender} | Asunto: {subject} | {snippet}")
        deterministic_summary = f"Correos encontrados ({len(messages)}):\n" + "\n".join(lines)

        if self._llm_adapter is not None and getattr(self._llm_adapter, "provider_name", "mock_provider") != "mock_provider":
            try:
                llm_res = self._llm_adapter.generate(
                    LLMRequest(
                        prompt=f"Resume estos correos destacando urgencias y acciones recomendadas:\n{deterministic_summary}",
                        system_instruction="Eres J.A.R.V.I.S. Resume correos electrónicos en español de forma clara, ejecutiva y breve.",
                        max_tokens=256,
                        parameters={"task_type": "summary"},
                    )
                )
                if getattr(llm_res, "success", False) and (llm_res.text_output or "").strip():
                    return llm_res.text_output.strip()
            except Exception as _exc:
                _logger.debug("Suppressed non-fatal exception: %s", _exc)
        return deterministic_summary

    def _execute_with_client(self, action: str, params: Dict[str, Any]) -> CapabilityResult:
        query = str(params.get("query") or ("is:unread" if action in ("list_unread", "summarize_inbox") else "")).strip()
        max_results = max(1, min(50, int(params.get("max_results", 10))))

        if action in ("list_messages", "list_unread", "summarize_inbox"):
            messages = list(self._client.list_messages(query=query or "is:unread", max_results=max_results))
            summary = self._summarize_messages(messages, query or "is:unread")
            return CapabilityResult(
                success=True,
                output_text=summary,
                data={"action": action, "query": query, "count": len(messages), "messages": messages},
            )

        if action == "read_message":
            msg_id = str(params.get("message_id") or "").strip()
            if not msg_id:
                return CapabilityResult(success=False, output_text="", error_message="Falta parámetro obligatorio: message_id.")
            msg = self._client.read_message(msg_id)
            if not msg:
                return CapabilityResult(success=False, output_text="", error_message=f"Mensaje '{msg_id}' no encontrado.")
            text = f"De: {msg.get('from', '')}\nAsunto: {msg.get('subject', '')}\n\n{msg.get('body') or msg.get('snippet', '')}"
            return CapabilityResult(success=True, output_text=text.strip(), data={"action": action, "message": msg})

        if action == "create_draft":
            to_addr = str(params.get("to") or "").strip()
            subject = str(params.get("subject") or "").strip()
            body = str(params.get("body") or "").strip()
            if not to_addr or not subject:
                return CapabilityResult(success=False, output_text="", error_message="Faltan parámetros 'to' o 'subject' para crear borrador.")
            draft = self._client.create_draft(to=to_addr, subject=subject, body=body)
            return CapabilityResult(
                success=True,
                output_text=f"Borrador creado para {to_addr} con asunto '{subject}'.",
                data={"action": action, "draft": draft},
            )

        if action in ("send_email", "reply_email"):
            to_addr = str(params.get("to") or "").strip()
            subject = str(params.get("subject") or "Re: Seguimiento").strip()
            body = str(params.get("body") or "").strip()
            thread_id = params.get("thread_id")
            if not to_addr or not body:
                return CapabilityResult(success=False, output_text="", error_message="Faltan parámetros 'to' o 'body' para enviar correo.")
            sent = self._client.send_email(to=to_addr, subject=subject, body=body, thread_id=thread_id)
            return CapabilityResult(
                success=True,
                output_text=f"Correo enviado correctamente a {to_addr}.",
                data={"action": action, "sent": sent, "to": to_addr, "subject": subject},
            )

        if action == "trash_message":
            msg_id = str(params.get("message_id") or "").strip()
            if not msg_id:
                return CapabilityResult(success=False, output_text="", error_message="Falta parámetro obligatorio: message_id.")
            res = self._client.trash_message(msg_id)
            return CapabilityResult(
                success=True,
                output_text=f"Mensaje {msg_id} movido a la papelera.",
                data={"action": action, "message_id": msg_id, "result": res},
            )

        return CapabilityResult(success=False, output_text="", error_message=f"Acción Gmail no soportada: {action}")

    def _execute_via_rest(self, action: str, params: Dict[str, Any], token: str) -> CapabilityResult:
        query = str(params.get("query") or ("is:unread" if action in ("list_unread", "summarize_inbox") else "")).strip()
        max_results = max(1, min(50, int(params.get("max_results", 10))))

        if action in ("list_messages", "list_unread", "summarize_inbox"):
            qs = urllib.parse.urlencode({"q": query or "is:unread", "maxResults": max_results})
            listing = self._rest_request("GET", f"messages?{qs}", token)
            raw_ids = [item.get("id") for item in listing.get("messages", []) if item.get("id")]
            messages: List[Dict[str, Any]] = []
            for mid in raw_ids[:max_results]:
                meta = self._rest_request(
                    "GET",
                    f"messages/{mid}?format=metadata&metadataHeaders=From&metadataHeaders=Subject&metadataHeaders=Date",
                    token,
                )
                hdrs = {
                    h.get("name", "").lower(): h.get("value", "")
                    for h in meta.get("payload", {}).get("headers", [])
                    if isinstance(h, dict)
                }
                messages.append({
                    "id": mid,
                    "threadId": meta.get("threadId"),
                    "from": hdrs.get("from", ""),
                    "subject": hdrs.get("subject", ""),
                    "date": hdrs.get("date", ""),
                    "snippet": meta.get("snippet", ""),
                })
            summary = self._summarize_messages(messages, query or "is:unread")
            return CapabilityResult(
                success=True,
                output_text=summary,
                data={"action": action, "query": query, "count": len(messages), "messages": messages, "backend": "rest"},
            )

        if action == "read_message":
            msg_id = str(params.get("message_id") or "").strip()
            if not msg_id:
                return CapabilityResult(success=False, output_text="", error_message="Falta parámetro obligatorio: message_id.")
            meta = self._rest_request("GET", f"messages/{msg_id}?format=full", token)
            hdrs = {
                h.get("name", "").lower(): h.get("value", "")
                for h in meta.get("payload", {}).get("headers", [])
                if isinstance(h, dict)
            }
            text = f"De: {hdrs.get('from', '')}\nAsunto: {hdrs.get('subject', '')}\n\n{meta.get('snippet', '')}"
            return CapabilityResult(
                success=True,
                output_text=text.strip(),
                data={"action": action, "message": {"id": msg_id, "headers": hdrs, "snippet": meta.get("snippet", "")}, "backend": "rest"},
            )

        if action == "create_draft":
            to_addr = str(params.get("to") or "").strip()
            subject = str(params.get("subject") or "").strip()
            body = str(params.get("body") or "").strip()
            if not to_addr or not subject:
                return CapabilityResult(success=False, output_text="", error_message="Faltan parámetros 'to' o 'subject' para crear borrador.")
            raw_mime = self._build_raw_mime(to_addr, subject, body, params.get("thread_id"))
            draft = self._rest_request("POST", "drafts", token, {"message": raw_mime})
            return CapabilityResult(
                success=True,
                output_text=f"Borrador creado en Gmail para {to_addr}.",
                data={"action": action, "draft": draft, "backend": "rest"},
            )

        if action in ("send_email", "reply_email"):
            to_addr = str(params.get("to") or "").strip()
            subject = str(params.get("subject") or "Re: Seguimiento").strip()
            body = str(params.get("body") or "").strip()
            if not to_addr or not body:
                return CapabilityResult(success=False, output_text="", error_message="Faltan parámetros 'to' o 'body' para enviar correo.")
            raw_mime = self._build_raw_mime(to_addr, subject, body, params.get("thread_id"))
            sent = self._rest_request("POST", "messages/send", token, raw_mime)
            return CapabilityResult(
                success=True,
                output_text=f"Correo enviado vía Gmail a {to_addr}.",
                data={"action": action, "sent": sent, "backend": "rest"},
            )

        if action == "trash_message":
            msg_id = str(params.get("message_id") or "").strip()
            if not msg_id:
                return CapabilityResult(success=False, output_text="", error_message="Falta parámetro obligatorio: message_id.")
            res = self._rest_request("POST", f"messages/{msg_id}/trash", token, {})
            return CapabilityResult(
                success=True,
                output_text=f"Correo {msg_id} movido a papelera.",
                data={"action": action, "result": res, "backend": "rest"},
            )

        return CapabilityResult(success=False, output_text="", error_message=f"Acción Gmail no soportada: {action}")

    def _enrich_cli_messages(self, messages: List[Dict[str, Any]], cap: int = 8) -> List[Dict[str, Any]]:
        enriched: List[Dict[str, Any]] = []
        fetched = 0
        for msg in messages:
            if not isinstance(msg, dict):
                continue
            msg_id = str(msg.get("id") or "").strip()
            has_meta = bool(msg.get("subject") or msg.get("from") or msg.get("snippet"))
            if msg_id and not has_meta and fetched < cap:
                fetched += 1
                try:
                    detail = self._run_cli(["readonly", "get", msg_id, "--json"]).get("json")
                    if isinstance(detail, dict):
                        hdrs = {
                            str(h.get("name", "")).lower(): str(h.get("value", ""))
                            for h in (detail.get("payload", {}) or {}).get("headers", [])
                            if isinstance(h, dict)
                        }
                        enriched.append({
                            **msg,
                            "from": hdrs.get("from", msg.get("from", "")),
                            "subject": hdrs.get("subject", msg.get("subject", "")),
                            "date": hdrs.get("date", msg.get("date", "")),
                            "snippet": detail.get("snippet") or msg.get("snippet", ""),
                            "labelIds": detail.get("labelIds") or msg.get("labelIds") or [],
                        })
                        continue
                except Exception as _exc:
                    _logger.debug("Suppressed non-fatal exception: %s", _exc)
            enriched.append(msg)
        return enriched

    def _execute_via_cli(self, action: str, params: Dict[str, Any]) -> CapabilityResult:
        query = str(params.get("query") or ("is:unread" if action in ("list_unread", "summarize_inbox") else "in:inbox")).strip()
        max_results = max(1, min(50, int(params.get("max_results", 10))))

        if action in ("list_messages", "list_unread", "summarize_inbox"):
            if query.startswith("-"):
                search_args = ["readonly", "search", "--max", str(max_results), "--json", "--", query]
            else:
                search_args = ["readonly", "search", query, "--max", str(max_results), "--json"]
            cli_out = self._run_cli(search_args)
            messages = self._enrich_cli_messages(self._normalize_cli_messages(cli_out.get("json")))
            summary = self._summarize_messages(messages, query) if messages else (cli_out.get("raw") or f"Sin correos para '{query}'.")
            return CapabilityResult(
                success=True,
                output_text=summary,
                data={"action": action, "query": query, "count": len(messages), "messages": messages, "backend": "cli"},
            )

        if action == "read_message":
            msg_id = str(params.get("message_id") or "").strip()
            search_term = str(params.get("message_id") or params.get("query") or "").strip()
            if not search_term:
                return CapabilityResult(success=False, output_text="", error_message="Falta parámetro 'message_id' o 'query'.")
            if msg_id and " " not in msg_id:
                cli_out = self._run_cli(["readonly", "get", msg_id])
            else:
                cli_out = self._run_cli(["readonly", "read", search_term, "--max", "1"])
            return CapabilityResult(
                success=True,
                output_text=cli_out.get("raw", ""),
                data={"action": action, "result": cli_out.get("json") or cli_out.get("raw"), "backend": "cli"},
            )

        if action == "create_draft":
            to_addr = str(params.get("to") or "").strip()
            subject = str(params.get("subject") or "").strip()
            body = str(params.get("body") or "").strip()
            if not to_addr or not subject:
                return CapabilityResult(success=False, output_text="", error_message="Faltan parámetros 'to' o 'subject'.")
            with tempfile.TemporaryDirectory() as tmp_dir:
                body_path = Path(tmp_dir) / "draft.md"
                body_path.write_text(body, encoding="utf-8")
                cli_out = self._run_cli(
                    ["mutate", "create-draft", "--to", to_addr, "--subject", subject, "--md", "--body-file", str(body_path)]
                )
            return CapabilityResult(
                success=True,
                output_text=cli_out.get("raw") or f"Borrador creado para {to_addr}.",
                data={"action": action, "backend": "cli"},
            )

        if action in ("send_email", "reply_email"):
            to_addr = str(params.get("to") or "").strip()
            subject = str(params.get("subject") or "Re: Seguimiento").strip()
            body = str(params.get("body") or "").strip()
            if not to_addr or not body:
                return CapabilityResult(success=False, output_text="", error_message="Faltan parámetros 'to' o 'body'.")
            with tempfile.TemporaryDirectory() as tmp_dir:
                body_path = Path(tmp_dir) / "message.md"
                body_path.write_text(body, encoding="utf-8")
                cli_out = self._run_cli(
                    ["mutate", "send", "--to", to_addr, "--subject", subject, "--md", "--body-file", str(body_path)]
                )
            return CapabilityResult(
                success=True,
                output_text=cli_out.get("raw") or f"Correo enviado a {to_addr}.",
                data={"action": action, "to": to_addr, "subject": subject, "backend": "cli"},
            )

        if action == "trash_message":
            msg_id = str(params.get("message_id") or "").strip()
            if not msg_id:
                return CapabilityResult(success=False, output_text="", error_message="Falta parámetro obligatorio: message_id.")
            cli_out = self._run_cli(["mutate", "trash", msg_id])
            return CapabilityResult(
                success=True,
                output_text=cli_out.get("raw") or f"Mensaje {msg_id} movido a papelera.",
                data={"action": action, "message_id": msg_id, "backend": "cli"},
            )

        return CapabilityResult(success=False, output_text="", error_message=f"Acción Gmail CLI no soportada: {action}")

    def execute(self, request: AgentTaskRequest) -> CapabilityResult:
        params = dict(request.parameters or {})
        action = str(params.get("action", "list_unread")).strip().lower()

        try:
            if self._client is not None:
                return self._execute_with_client(action, params)

            token = self._resolve_access_token(
                workspace_id=request.execution_context.workspace_id,
                user_id=request.execution_context.user_id,
            )
            if token:
                return self._execute_via_rest(action, params, token)

            if self._cli_binary or shutil.which("gmail"):
                return self._execute_via_cli(action, params)

            return CapabilityResult(
                success=False,
                output_text="",
                error_message="GMAIL_NOT_CONFIGURED: Configura GMAIL_ACCESS_TOKEN (o GOOGLE_ACCESS_TOKEN) en .env o conecta el plugin gmail.",
            )
        except httpx.HTTPStatusError as http_err:
            return CapabilityResult(
                success=False,
                output_text="",
                error_message=f"Error HTTP de Gmail API ({http_err.response.status_code}).",
            )
        except Exception as exc:
            return CapabilityResult(
                success=False,
                output_text="",
                error_message=f"Error ejecutando GmailCapability ({action}): {exc}",
            )
