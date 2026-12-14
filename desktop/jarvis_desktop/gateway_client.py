"""
Cliente HTTP/SSE desacoplado de JARVIS Desktop contra JARVIS Modular (Fase 14.3 — ADR-030).

Frontera no negociable:
- Consume exclusivamente `/v1/intelligence/*` y `/v1/sync/*` vía `httpx`.
- 0 imports de SQLite, 0 acceso a archivos de estado del servidor, 0 imports de `jarvis.*`.
- Adjunta cabeceras ADR-012 (`Authorization: Bearer`, `X-Workspace-ID`, `X-User-ID`, `X-Idempotency-Key`).
- Cancelación inmediata de streams SSE activos (`cancel_all_streams()`) y detección explícita `GATEWAY_UNAVAILABLE`.
"""

import json
import threading
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence
from urllib.parse import quote, urlparse
import uuid

import httpx

from .contracts import DesktopClientConfig, DesktopSSEEvent, GatewayHealthSnapshot
from .exceptions import DesktopAuthError, DesktopClientError, GatewayUnavailableError
from .keystore import DesktopKeystore
import logging

_logger = logging.getLogger(__name__)

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def is_loopback_url(url: str) -> bool:
    """Verifica estrictamente que la URL del Gateway apunte a loopback local."""
    try:
        parsed = urlparse((url or "").strip())
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    host = (parsed.hostname or "").strip().lower()
    return host in _LOOPBACK_HOSTS


class DesktopGatewayClient:
    """Cliente HTTP/SSE estricto ADR-012/ADR-030 hacia el Gateway de JARVIS Modular."""

    def __init__(
        self,
        config: DesktopClientConfig,
        keystore: DesktopKeystore,
        *,
        transport: Optional[httpx.BaseTransport] = None,
    ) -> None:
        base = (config.gateway_base_url or "").strip().rstrip("/")
        if not base:
            raise ValueError("gateway_base_url es obligatorio.")
        if not config.allow_non_loopback and not is_loopback_url(base):
            raise DesktopClientError(
                f"URL no loopback bloqueada por política local-first (ADR-030): {base!r}",
                reason_code="NON_LOOPBACK_GATEWAY_BLOCKED",
            )
        self.config = config
        self.keystore = keystore
        self._base_url = base
        self._lock = threading.RLock()
        self._active_streams: Dict[str, TupleStreamHandle] = {}
        client_kwargs: Dict[str, Any] = {
            "base_url": self._base_url,
            "timeout": float(config.timeout_s),
        }
        if transport is not None:
            client_kwargs["transport"] = transport
        self._client = httpx.Client(**client_kwargs)

    @property
    def active_streams_count(self) -> int:
        with self._lock:
            return len(self._active_streams)

    def _build_headers(self, *, require_auth: bool = True, idempotency_key: Optional[str] = None) -> Dict[str, str]:
        headers: Dict[str, str] = {
            "X-Workspace-ID": self.config.workspace_id,
            "X-User-ID": self.config.user_id,
        }
        cred = self.keystore.load_session(self.config.workspace_id, self.config.user_id)
        if cred is not None and cred.access_token:
            headers["Authorization"] = f"Bearer {cred.access_token}"
        elif require_auth:
            raise DesktopAuthError("No hay credencial Bearer almacenada en el keystore del SO.", status_code=401)
        if idempotency_key is not None:
            headers["X-Idempotency-Key"] = idempotency_key
        return headers

    def _handle_response(self, resp: httpx.Response) -> Dict[str, Any]:
        if resp.status_code == 401:
            # Ante revocación o expiración (401), purgar credencial fail-closed (ADR-030 §4)
            self.keystore.clear_session(self.config.workspace_id, self.config.user_id)
            raise DesktopAuthError("Sesión rechazada o revocada por el Gateway (HTTP 401).", status_code=401)
        if resp.status_code == 403:
            raise DesktopAuthError(f"Acceso denegado por el Gateway (HTTP 403): {resp.text[:200]}", status_code=403)
        if resp.status_code >= 400:
            raise DesktopClientError(
                f"Gateway devolvió HTTP {resp.status_code}: {resp.text[:300]}",
                reason_code=f"HTTP_{resp.status_code}",
            )
        return dict(resp.json())

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        require_auth: bool = True,
        idempotency_key: Optional[str] = None,
        params: Optional[Mapping[str, Any]] = None,
        json_body: Optional[Mapping[str, Any]] = None,
    ) -> Dict[str, Any]:
        headers = self._build_headers(require_auth=require_auth, idempotency_key=idempotency_key)
        try:
            resp = self._client.request(
                method,
                path,
                headers=headers,
                params=dict(params) if params is not None else None,
                json=dict(json_body) if json_body is not None else None,
            )
        except (httpx.ConnectError, httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError) as exc:
            raise GatewayUnavailableError(f"GATEWAY_UNAVAILABLE al contactar {self._base_url}{path}: {exc}") from exc
        return self._handle_response(resp)

    def check_health(self) -> GatewayHealthSnapshot:
        """Consulta `GET /v1/intelligence/health`; nunca inventa estado si el Gateway está caído."""
        try:
            resp = self._client.get("/v1/intelligence/health")
        except (httpx.ConnectError, httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError) as exc:
            return GatewayHealthSnapshot(
                available=False,
                status="GATEWAY_UNAVAILABLE",
                offline_mode=False,
                local_only_guard_active=True,
                detail=str(exc),
            )
        if resp.status_code >= 500:
            return GatewayHealthSnapshot(
                available=False,
                status="GATEWAY_UNAVAILABLE",
                offline_mode=False,
                local_only_guard_active=True,
                detail=f"HTTP {resp.status_code}",
            )
        data = resp.json()
        return GatewayHealthSnapshot(
            available=True,
            status=str(data.get("status", "healthy")),
            offline_mode=bool(data.get("offline_mode", False)),
            local_only_guard_active=bool(data.get("local_only_guard_active", True)),
            detail="",
        )

    def chat(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        privacy_scope: str = "PRIVATE",
        route_name: Optional[str] = None,
        use_rag: bool = False,
        rag_top_k: int = 4,
        offline_mode: bool = False,
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {
            "messages": [dict(m) for m in messages],
            "privacy_scope": privacy_scope,
            "use_rag": use_rag,
            "rag_top_k": rag_top_k,
            "offline_mode": offline_mode,
        }
        if route_name is not None:
            body["route_name"] = route_name
        return self._request_json("POST", "/v1/intelligence/chat", json_body=body)

    def stream_chat(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        privacy_scope: str = "PRIVATE",
        route_name: Optional[str] = None,
        use_rag: bool = False,
        cancel_event: Optional[threading.Event] = None,
    ) -> Iterator[DesktopSSEEvent]:
        """Consume `POST /v1/intelligence/chat/stream` con cancelación inmediata y 0 streams huérfanos."""
        headers = self._build_headers(require_auth=True)
        body: Dict[str, Any] = {
            "messages": [dict(m) for m in messages],
            "privacy_scope": privacy_scope,
            "use_rag": use_rag,
        }
        if route_name is not None:
            body["route_name"] = route_name

        local_cancel = cancel_event or threading.Event()
        stream_id = f"dsk_sse_{uuid.uuid4().hex[:10]}"

        try:
            ctx = self._client.stream("POST", "/v1/intelligence/chat/stream", headers=headers, json=body)
            resp = ctx.__enter__()
        except (httpx.ConnectError, httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError) as exc:
            raise GatewayUnavailableError(f"GATEWAY_UNAVAILABLE en stream SSE: {exc}") from exc

        if resp.status_code == 401:
            ctx.__exit__(None, None, None)
            self.keystore.clear_session(self.config.workspace_id, self.config.user_id)
            raise DesktopAuthError("Sesión rechazada en stream SSE (HTTP 401).", status_code=401)
        if resp.status_code >= 400:
            err_text = resp.read().decode("utf-8", errors="replace")[:300]
            ctx.__exit__(None, None, None)
            raise DesktopClientError(
                f"Stream SSE rechazado (HTTP {resp.status_code}): {err_text}",
                reason_code=f"HTTP_{resp.status_code}",
            )

        handle = TupleStreamHandle(cancel_event=local_cancel, response=resp)
        with self._lock:
            self._active_streams[stream_id] = handle

        def _iter_events() -> Iterator[DesktopSSEEvent]:
            event_type = "message"
            data_lines: List[str] = []
            try:
                for line in resp.iter_lines():
                    if local_cancel.is_set():
                        break
                    if line == "":
                        if data_lines:
                            raw_data = "\n".join(data_lines)
                            try:
                                parsed = json.loads(raw_data)
                                payload = parsed if isinstance(parsed, dict) else {"raw": parsed}
                            except json.JSONDecodeError:
                                payload = {"raw": raw_data}
                            yield DesktopSSEEvent(event=event_type, data=payload)
                        event_type = "message"
                        data_lines = []
                        continue
                    if line.startswith("event:"):
                        event_type = line[len("event:") :].strip()
                    elif line.startswith("data:"):
                        data_lines.append(line[len("data:") :].strip())
            except (httpx.ReadError, httpx.StreamClosed, httpx.RemoteProtocolError):
                if not local_cancel.is_set():
                    raise GatewayUnavailableError("Stream SSE interrumpido por desconexión del Gateway.")
            finally:
                local_cancel.set()
                try:
                    resp.close()
                except Exception as _exc:  # noqa: BLE001
                    _logger.debug("Suppressed non-fatal exception: %s", _exc)
                try:
                    ctx.__exit__(None, None, None)
                except Exception as _exc:  # noqa: BLE001
                    _logger.debug("Suppressed non-fatal exception: %s", _exc)
                with self._lock:
                    self._active_streams.pop(stream_id, None)

        return _iter_events()

    def resolve_source(self, source_id: str) -> Dict[str, Any]:
        encoded = quote((source_id or "").strip(), safe="")
        return self._request_json("GET", f"/v1/intelligence/sources/{encoded}")

    def ingest_document(
        self,
        *,
        relative_path: str,
        content: str,
        doc_format: str = "markdown",
        privacy_classification: str = "PRIVATE",
    ) -> Dict[str, Any]:
        return self._request_json(
            "POST",
            "/v1/intelligence/documents",
            json_body={
                "relative_path": relative_path,
                "doc_format": doc_format,
                "content": content,
                "privacy_classification": privacy_classification,
            },
        )

    def delete_document(self, document_id: str, *, idempotency_key: Optional[str] = None) -> Dict[str, Any]:
        ikey = idempotency_key or f"dsk_del_{uuid.uuid4().hex[:12]}"
        encoded = quote((document_id or "").strip(), safe="")
        return self._request_json("DELETE", f"/v1/intelligence/documents/{encoded}", idempotency_key=ikey)

    def list_budgets(self, mission_id: Optional[str] = None) -> Dict[str, Any]:
        params = {"mission_id": mission_id} if mission_id else None
        return self._request_json("GET", "/v1/intelligence/budget", params=params)

    def list_approvals(self, include_resolved: bool = True) -> Dict[str, Any]:
        return self._request_json(
            "GET",
            "/v1/intelligence/approvals",
            params={"include_resolved": str(include_resolved).lower()},
        )

    def resolve_approval(
        self,
        action_id: str,
        *,
        approved: bool,
        reason: str = "",
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        ikey = idempotency_key or f"dsk_apr_{uuid.uuid4().hex[:12]}"
        encoded = quote((action_id or "").strip(), safe="")
        return self._request_json(
            "POST",
            f"/v1/intelligence/approvals/{encoded}/resolve",
            idempotency_key=ikey,
            json_body={"approved": bool(approved), "reason": reason},
        )

    def list_deletions(self) -> Dict[str, Any]:
        return self._request_json("GET", "/v1/intelligence/deletions")

    def list_tool_traces(self, mission_id: Optional[str] = None) -> Dict[str, Any]:
        params = {"mission_id": mission_id} if mission_id else None
        return self._request_json("GET", "/v1/intelligence/tools/traces", params=params)

    def create_sync_pair_challenge(self, ttl_seconds: float = 300.0) -> Dict[str, Any]:
        return self._request_json(
            "POST",
            "/v1/sync/pair/challenge",
            json_body={"ttl_seconds": float(ttl_seconds)},
        )

    def confirm_sync_pairing(
        self,
        *,
        token_id: str,
        peer_device_id: str,
        peer_ed25519_public_key_b64: str,
        peer_x25519_public_key_b64: str,
        human_confirmed_sas: str,
    ) -> Dict[str, Any]:
        return self._request_json(
            "POST",
            "/v1/sync/pair/confirm",
            json_body={
                "token_id": token_id,
                "peer_device_id": peer_device_id,
                "peer_ed25519_public_key_b64": peer_ed25519_public_key_b64,
                "peer_x25519_public_key_b64": peer_x25519_public_key_b64,
                "human_confirmed_sas": human_confirmed_sas,
            },
        )

    def pull_sync_page(self, peer_device_id: str, after_seq: int = 0) -> Dict[str, Any]:
        return self._request_json(
            "GET",
            "/v1/sync/pull",
            params={"peer_device_id": peer_device_id, "after_seq": int(after_seq)},
        )

    def cancel_all_streams(self) -> int:
        """Cancela y cierra inmediatamente todos los streams SSE activos (0 sockets huérfanos)."""
        with self._lock:
            handles = list(self._active_streams.items())
            self._active_streams.clear()
        for _sid, handle in handles:
            handle.cancel_event.set()
            try:
                handle.response.close()
            except Exception as _exc:  # noqa: BLE001
                _logger.debug("Suppressed non-fatal exception: %s", _exc)
        return len(handles)

    def close(self) -> None:
        self.cancel_all_streams()
        self._client.close()


class TupleStreamHandle:
    """Referencia interna de un stream SSE activo para cancelación inmediata al cerrar."""

    __slots__ = ("cancel_event", "response")

    def __init__(self, cancel_event: threading.Event, response: httpx.Response) -> None:
        self.cancel_event = cancel_event
        self.response = response
