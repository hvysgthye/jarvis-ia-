"""
Transportes MCP JSON-RPC 2.0: StdioMCPTransport y StreamableHTTPMCPTransport.
"""

from abc import ABC, abstractmethod
from collections.abc import Mapping
import json
import os
import queue
import subprocess
import threading
import urllib.parse
from typing import Any, Dict, Optional, Sequence
import httpx
import logging

_logger = logging.getLogger(__name__)


_BLOCKED_SECRET_PREFIXES = ("GEMINI_API_KEY", "JARVIS_API_TOKEN", "JARVIS_MASTER", "OPENAI_API_KEY", "ANTHROPIC_API_KEY")


def _build_mcp_safe_env(extra_env: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    safe_env: Dict[str, str] = {}
    for key in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "HOME", "USERPROFILE", "PYTHONPATH"):
        val = os.environ.get(key)
        if val is not None:
            safe_env[key] = val
    safe_env["PYTHONUTF8"] = "1"
    safe_env["PYTHONIOENCODING"] = "utf-8"
    if extra_env:
        for key, val in extra_env.items():
            k_str = str(key)
            if any(k_str.upper().startswith(prefix) for prefix in _BLOCKED_SECRET_PREFIXES):
                continue
            safe_env[k_str] = str(val)
    return safe_env


class BaseMCPTransport(ABC):
    """Interfaz base para transportes JSON-RPC 2.0 MCP."""

    @abstractmethod
    def send_request(self, method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        pass

    def send_notification(self, method: str, params: Optional[Dict[str, Any]] = None) -> None:
        return None

    def close(self) -> None:
        return None


class StdioMCPTransport(BaseMCPTransport):
    """Transporte MCP sobre subproceso stdio (shell=False, entorno sanitizado)."""

    def __init__(
        self,
        command: Sequence[str],
        env: Optional[Mapping[str, str]] = None,
        timeout_seconds: float = 15.0,
    ):
        cmd_list = [str(c) for c in (command or ()) if str(c).strip()]
        if not cmd_list:
            raise ValueError("StdioMCPTransport requiere un comando no vacío.")
        self._command = cmd_list
        self._env = _build_mcp_safe_env(env)
        self._timeout = max(0.5, float(timeout_seconds))
        self._lock = threading.Lock()
        self._next_id = 0
        self._proc: Optional[subprocess.Popen] = None
        self._responses: Dict[int, "queue.Queue[Dict[str, Any]]"] = {}
        self._reader_thread: Optional[threading.Thread] = None

    def _ensure_started(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            return
        self._proc = subprocess.Popen(
            self._command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
            shell=False,
            env=self._env,
        )
        self._reader_thread = threading.Thread(target=self._read_loop, daemon=True)
        self._reader_thread.start()

    def _read_loop(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        for raw_line in proc.stdout:
            line = raw_line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            msg_id = msg.get("id")
            if isinstance(msg_id, int):
                with self._lock:
                    q = self._responses.get(msg_id)
                if q is not None:
                    q.put(msg)

    def send_request(self, method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        with self._lock:
            self._ensure_started()
            self._next_id += 1
            req_id = self._next_id
            resp_q: "queue.Queue[Dict[str, Any]]" = queue.Queue(maxsize=1)
            self._responses[req_id] = resp_q
            payload = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
            proc = self._proc
            if proc is None or proc.stdin is None:
                self._responses.pop(req_id, None)
                raise RuntimeError("Subproceso stdio MCP no disponible.")
            try:
                proc.stdin.write(json.dumps(payload) + "\n")
                proc.stdin.flush()
            except Exception:
                self._responses.pop(req_id, None)
                raise

        try:
            msg = resp_q.get(timeout=self._timeout)
        except queue.Empty as exc:
            raise TimeoutError(f"Timeout MCP stdio ({self._timeout}s) esperando '{method}'.") from exc
        finally:
            with self._lock:
                self._responses.pop(req_id, None)

        if "error" in msg and msg["error"] is not None:
            err = msg["error"]
            raise RuntimeError(f"Error MCP ({err.get('code', -1)}): {err.get('message', err)}")
        return msg.get("result") or {}

    def send_notification(self, method: str, params: Optional[Dict[str, Any]] = None) -> None:
        with self._lock:
            self._ensure_started()
            proc = self._proc
            if proc is not None and proc.stdin is not None:
                payload = {"jsonrpc": "2.0", "method": method, "params": params or {}}
                proc.stdin.write(json.dumps(payload) + "\n")
                proc.stdin.flush()

    def close(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except Exception as _exc:
            _logger.debug("Suppressed non-fatal exception: %s", _exc)
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()


class StreamableHTTPMCPTransport(BaseMCPTransport):
    """Transporte MCP HTTP JSON-RPC 2.0 sobre httpx (soporta JSON o SSE)."""

    def __init__(
        self,
        url: str,
        headers: Optional[Mapping[str, str]] = None,
        timeout_seconds: float = 15.0,
        transport: Optional[httpx.BaseTransport] = None,
    ):
        parsed = urllib.parse.urlparse(url or "")
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"URL MCP inválida (se requiere http/https): '{url}'")
        self._url = url
        self._headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            **{str(k): str(v) for k, v in (headers or {}).items()},
        }
        self._timeout = max(0.5, float(timeout_seconds))
        self._transport = transport
        self._lock = threading.Lock()
        self._next_id = 0

    def _make_client(self) -> httpx.Client:
        kwargs: Dict[str, Any] = {"timeout": self._timeout}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.Client(**kwargs)

    def send_request(self, method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        with self._lock:
            self._next_id += 1
            req_id = self._next_id

        payload = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
        with self._make_client() as client:
            resp = client.post(self._url, headers=self._headers, json=payload)

        if resp.status_code >= 400:
            raise RuntimeError(f"MCP HTTP {resp.status_code}: {resp.text[:200]}")

        content_type = (resp.headers.get("content-type") or "").lower()
        msg: Optional[Dict[str, Any]] = None
        if "text/event-stream" in content_type:
            for line in resp.text.splitlines():
                if line.startswith("data:"):
                    raw = line[5:].strip()
                    if raw and raw != "[DONE]":
                        msg = json.loads(raw)
        else:
            msg = resp.json()

        if not isinstance(msg, dict):
            raise RuntimeError("Respuesta MCP HTTP vacía o inválida.")
        if "error" in msg and msg["error"] is not None:
            err = msg["error"]
            raise RuntimeError(f"Error MCP ({err.get('code', -1)}): {err.get('message', err)}")
        return msg.get("result") or {}

    def send_notification(self, method: str, params: Optional[Dict[str, Any]] = None) -> None:
        payload = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        with self._make_client() as client:
            client.post(self._url, headers=self._headers, json=payload)
