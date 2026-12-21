"""
Adaptador de Modelos Locales Ollama (OllamaAdapter) sobre httpx (ADR-004).

Soporta /api/generate (prompt simple) y /api/chat (multi-turno, tool calling, streaming NDJSON).
"""

import json
import os
import re
import time
import urllib.parse
from typing import Any, Dict, Iterator, List, Optional
import httpx

from .base import BaseLLMAdapter
from .contracts import LLMRequest, LLMResponse, StreamChunkEvent, ToolCallRequest, unfreeze_value


_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_THINK_OPEN_TAIL_RE = re.compile(r"<think>.*$", re.DOTALL | re.IGNORECASE)


def _strip_think_tags(text: str) -> str:
    if not text:
        return ""
    cleaned = _THINK_BLOCK_RE.sub("", text)
    cleaned = _THINK_OPEN_TAIL_RE.sub("", cleaned)
    return cleaned


class _ThinkStreamFilter:
    """Elimina bloques <think>...</think> en streaming sin filtrar pensamiento al usuario."""

    _OPEN_TAG = "<think>"
    _CLOSE_TAG = "</think>"

    def __init__(self) -> None:
        self._in_think = False
        self._buf = ""

    def feed(self, chunk: str) -> str:
        if not chunk:
            return ""
        self._buf += chunk
        out: List[str] = []
        while self._buf:
            lower = self._buf.lower()
            if self._in_think:
                end_idx = lower.find(self._CLOSE_TAG)
                if end_idx != -1:
                    self._buf = self._buf[end_idx + len(self._CLOSE_TAG) :]
                    self._in_think = False
                    continue
                keep = len(self._CLOSE_TAG) - 1
                if len(self._buf) > keep:
                    self._buf = self._buf[-keep:]
                break
            start_idx = lower.find(self._OPEN_TAG)
            if start_idx != -1:
                if start_idx > 0:
                    out.append(self._buf[:start_idx])
                self._buf = self._buf[start_idx + len(self._OPEN_TAG) :]
                self._in_think = True
                continue
            partial = 0
            for k in range(min(len(self._OPEN_TAG) - 1, len(lower)), 0, -1):
                if self._OPEN_TAG.startswith(lower[-k:]):
                    partial = k
                    break
            emit_len = len(self._buf) - partial
            if emit_len > 0:
                out.append(self._buf[:emit_len])
                self._buf = self._buf[emit_len:]
            break
        return "".join(out)

    def flush(self) -> str:
        if self._in_think:
            self._buf = ""
            return ""
        rem = self._buf
        self._buf = ""
        return rem


class OllamaAdapter(BaseLLMAdapter):
    """Adaptador para interactuar con Ollama local o remoto vía httpx (ADR-004)."""

    _TRANSIENT_HTTP_CODES = {408, 429, 500, 502, 503, 504}

    def __init__(
        self,
        host_url: Optional[str] = None,
        default_model: str = "qwen3.5:9b",
        timeout_seconds: float = 60.0,
        max_retries: int = 2,
        retry_delay: float = 0.1,
        raise_on_error: bool = False,
        transport: Optional[httpx.BaseTransport] = None,
    ):
        resolved_model = default_model or os.environ.get("JARVIS_OLLAMA_MODEL", "qwen3.5:9b")
        super().__init__(provider_name="ollama_local", default_model=resolved_model)
        resolved_url = (
            host_url
            if host_url is not None
            else (
                os.environ.get("OLLAMA_BASE_URL")
                or os.environ.get("OLLAMA_HOST")
                or os.environ.get("JARVIS_OLLAMA_HOST")
                or "http://localhost:11434"
            )
        )
        parsed = urllib.parse.urlparse(resolved_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(
                f"URL de Ollama inválida (se requiere esquema http o https): {resolved_url}"
            )
        self._host_url = resolved_url.rstrip("/")
        raw_timeout = os.environ.get("JARVIS_LLM_TIMEOUT", "").strip()
        self._timeout = float(raw_timeout) if (raw_timeout and timeout_seconds == 60.0) else float(timeout_seconds)
        self._max_retries = max(0, int(max_retries))
        self._retry_delay = max(0.0, float(retry_delay))
        self._raise_on_error = bool(raise_on_error)
        self._transport = transport

    def _make_client(self) -> httpx.Client:
        kwargs: Dict[str, Any] = {"timeout": self._timeout}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.Client(**kwargs)

    def _use_chat_endpoint(self, request: LLMRequest) -> bool:
        return bool(request.messages or request.tools)

    @staticmethod
    def _should_disable_thinking(model_name: str, request: LLMRequest) -> bool:
        params = request.parameters or {}
        if params.get("think") is True or params.get("enable_thinking") is True:
            return False
        if params.get("think") is False or bool(request.tools):
            return True
        lower_model = (model_name or "").strip().lower()
        return lower_model.startswith(("qwen3", "deepseek-r1"))

    def _build_chat_payload(self, request: LLMRequest, model_name: str, stream: bool) -> Dict[str, Any]:
        messages: List[Dict[str, Any]] = []
        if request.system_instruction:
            messages.append({"role": "system", "content": request.system_instruction})

        if request.messages:
            for msg in request.messages:
                role_lower = (msg.role or "user").lower()
                entry: Dict[str, Any] = {"role": msg.role, "content": msg.content}
                if role_lower == "tool":
                    entry["tool_name"] = msg.name or msg.tool_call_id or "tool"
                    if msg.tool_call_id:
                        entry["tool_call_id"] = msg.tool_call_id
                msg_images = [img.data_base64 for img in (getattr(msg, "images", ()) or ()) if img.data_base64]
                if msg_images:
                    entry["images"] = msg_images
                if msg.tool_calls:
                    entry["tool_calls"] = [
                        {
                            "function": {
                                "name": tc.name,
                                "arguments": unfreeze_value(tc.arguments),
                            }
                        }
                        for tc in msg.tool_calls
                    ]
                messages.append(entry)
        else:
            messages.append({"role": "user", "content": request.prompt})

        payload: Dict[str, Any] = {
            "model": model_name,
            "messages": messages,
            "stream": stream,
            "options": {
                "temperature": request.temperature,
                "num_predict": request.max_tokens,
            },
        }
        if self._should_disable_thinking(model_name, request):
            payload["think"] = False
        if request.tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": tool.description,
                        "parameters": unfreeze_value(tool.parameters_schema)
                        if tool.parameters_schema
                        else {"type": "object", "properties": {}},
                    },
                }
                for tool in request.tools
            ]
        elif (
            request.response_format
            and str(request.response_format).strip().lower() in ("json", "application/json", "json_object")
        ):
            payload["format"] = "json"
        return payload

    def _build_generate_payload(self, request: LLMRequest, model_name: str, stream: bool) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "model": model_name,
            "prompt": request.prompt,
            "stream": stream,
            "options": {
                "temperature": request.temperature,
                "num_predict": request.max_tokens,
            },
        }
        if self._should_disable_thinking(model_name, request):
            payload["think"] = False
        if request.system_instruction:
            payload["system"] = request.system_instruction
        if (
            request.response_format
            and str(request.response_format).strip().lower() in ("json", "application/json", "json_object")
            and not request.tools
        ):
            payload["format"] = "json"
        return payload

    def _parse_response(self, res_data: Dict[str, Any], model_name: str, is_chat: bool, latency_ms: float) -> LLMResponse:
        if not isinstance(res_data, dict):
            raise RuntimeError(
                f"Respuesta JSON inválida desde Ollama: se esperaba objeto, recibido {type(res_data).__name__}"
            )
        tool_calls: List[ToolCallRequest] = []
        if is_chat:
            raw_msg = res_data.get("message")
            msg = raw_msg if isinstance(raw_msg, dict) else {}
            output_text = _strip_think_tags(str(msg.get("content") or res_data.get("response") or "")).strip()
            raw_tcs = msg.get("tool_calls")
            tcs_list = raw_tcs if isinstance(raw_tcs, list) else []
            for idx, tc in enumerate(tcs_list):
                if not isinstance(tc, dict):
                    continue
                fn = tc.get("function") if isinstance(tc.get("function"), dict) else tc
                name = str(fn.get("name", ""))
                args = fn.get("arguments") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except json.JSONDecodeError:
                        args = {"raw": args}
                if name:
                    tool_calls.append(
                        ToolCallRequest(
                            call_id=str(tc.get("id") or f"ollama_call_{idx}_{name}"),
                            name=name,
                            arguments=args if isinstance(args, dict) else {"value": args},
                        )
                    )
        else:
            output_text = _strip_think_tags(str(res_data.get("response", ""))).strip()

        try:
            prompt_tok = int(res_data.get("prompt_eval_count", 0) or 0)
        except (TypeError, ValueError):
            prompt_tok = 0
        try:
            eval_tok = int(res_data.get("eval_count", 0) or 0)
        except (TypeError, ValueError):
            eval_tok = 0
        return LLMResponse(
            text_output=output_text,
            model_name=model_name,
            provider_name=self.provider_name,
            success=True,
            usage_tokens={
                "prompt_tokens": prompt_tok,
                "completion_tokens": eval_tok,
                "eval_count": eval_tok,
                "total_tokens": prompt_tok + eval_tok,
            },
            tool_calls=tuple(tool_calls),
            latency_ms=latency_ms,
            estimated_cost_usd=0.0,
            finish_reason="tool_calls" if tool_calls else "stop",
        )

    def generate(self, request: LLMRequest) -> LLMResponse:
        model_name = str(request.parameters.get("model", self.default_model))
        is_chat = self._use_chat_endpoint(request)
        endpoint = f"{self._host_url}/api/chat" if is_chat else f"{self._host_url}/api/generate"
        payload = (
            self._build_chat_payload(request, model_name, stream=False)
            if is_chat
            else self._build_generate_payload(request, model_name, stream=False)
        )

        last_error: Optional[Exception] = None
        t0 = time.perf_counter()

        for attempt in range(self._max_retries + 1):
            try:
                with self._make_client() as client:
                    resp = client.post(endpoint, headers={"Content-Type": "application/json"}, json=payload)
                if resp.status_code in self._TRANSIENT_HTTP_CODES:
                    last_error = RuntimeError(f"HTTP {resp.status_code} desde Ollama")
                    if attempt < self._max_retries:
                        if self._retry_delay > 0:
                            time.sleep(self._retry_delay * (2**attempt))
                        continue
                    break
                if resp.status_code >= 400:
                    last_error = RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
                    break
                try:
                    res_data = resp.json()
                except (ValueError, json.JSONDecodeError) as exc:
                    last_error = RuntimeError(f"Respuesta JSON malformada desde Ollama: {exc}")
                    break
                if not isinstance(res_data, dict):
                    last_error = RuntimeError(
                        f"Respuesta JSON inválida desde Ollama: se esperaba objeto, recibido {type(res_data).__name__}"
                    )
                    break
                latency_ms = round((time.perf_counter() - t0) * 1000.0, 3)
                return self._parse_response(res_data, model_name, is_chat, latency_ms)
            except (httpx.TimeoutException, httpx.TransportError, OSError) as exc:
                last_error = exc
                if attempt < self._max_retries:
                    if self._retry_delay > 0:
                        time.sleep(self._retry_delay * (2**attempt))
                    continue
                break
            except Exception as exc:
                last_error = exc
                break

        error_msg = f"Fallo de comunicación con Ollama ({self._host_url}): {last_error}"
        if self._raise_on_error:
            raise RuntimeError(error_msg) from last_error

        return LLMResponse(
            text_output="",
            model_name=model_name,
            provider_name=self.provider_name,
            success=False,
            error_message=error_msg,
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )

    def generate_stream_events(self, request: LLMRequest) -> Iterator[StreamChunkEvent]:
        self._last_stream_tool_calls = ()
        model_name = str(request.parameters.get("model", self.default_model))
        is_chat = self._use_chat_endpoint(request)
        endpoint = f"{self._host_url}/api/chat" if is_chat else f"{self._host_url}/api/generate"
        payload = (
            self._build_chat_payload(request, model_name, stream=True)
            if is_chat
            else self._build_generate_payload(request, model_name, stream=True)
        )
        think_filter = _ThinkStreamFilter()
        collected_calls: List[ToolCallRequest] = []

        try:
            with self._make_client() as client:
                with client.stream("POST", endpoint, headers={"Content-Type": "application/json"}, json=payload) as resp:
                    if resp.status_code >= 400:
                        body_preview = resp.read().decode("utf-8", errors="replace")[:200]
                        raise RuntimeError(f"Ollama stream HTTP {resp.status_code}: {body_preview}")
                    for line in resp.iter_lines():
                        if not line or not line.strip():
                            continue
                        try:
                            chunk = json.loads(line)
                        except (ValueError, json.JSONDecodeError) as exc:
                            raise RuntimeError(
                                f"Chunk NDJSON malformado en streaming Ollama ({self._host_url}): {exc}"
                            ) from exc
                        if not isinstance(chunk, dict):
                            raise RuntimeError(
                                f"Chunk NDJSON inválido en streaming Ollama ({self._host_url}): se esperaba objeto JSON"
                            )
                        if is_chat:
                            raw_msg = chunk.get("message")
                            msg = raw_msg if isinstance(raw_msg, dict) else {}
                            text = msg.get("content") or ""
                            raw_tcs = msg.get("tool_calls")
                            if isinstance(raw_tcs, list):
                                for tc in raw_tcs:
                                    if not isinstance(tc, dict):
                                        continue
                                    fn = tc.get("function") if isinstance(tc.get("function"), dict) else tc
                                    name = str(fn.get("name", ""))
                                    args = fn.get("arguments") or {}
                                    if isinstance(args, str):
                                        try:
                                            args = json.loads(args)
                                        except json.JSONDecodeError:
                                            args = {"raw": args}
                                    if name:
                                        collected_calls.append(
                                            ToolCallRequest(
                                                call_id=str(tc.get("id") or f"ollama_call_{len(collected_calls)}_{name}"),
                                                name=name,
                                                arguments=args if isinstance(args, dict) else {"value": args},
                                            )
                                        )
                        else:
                            text = chunk.get("response") or ""
                        if text:
                            filtered = think_filter.feed(str(text))
                            if filtered:
                                yield StreamChunkEvent(
                                    kind="token",
                                    text=filtered,
                                    provider_name=self.provider_name,
                                    model_name=model_name,
                                )
        except (httpx.TimeoutException, httpx.TransportError, httpx.HTTPError, OSError) as exc:
            raise RuntimeError(
                f"Error de comunicación en streaming con Ollama ({self._host_url}): {exc}"
            ) from exc

        tail = think_filter.flush()
        if tail:
            yield StreamChunkEvent(
                kind="token",
                text=tail,
                provider_name=self.provider_name,
                model_name=model_name,
            )
        if collected_calls:
            self._last_stream_tool_calls = tuple(collected_calls)
            yield StreamChunkEvent(
                kind="tool_calls",
                tool_calls=tuple(collected_calls),
                provider_name=self.provider_name,
                model_name=model_name,
            )
        yield StreamChunkEvent(
            kind="done",
            provider_name=self.provider_name,
            model_name=model_name,
        )

    def generate_stream(self, request: LLMRequest) -> Iterator[str]:
        for ev in self.generate_stream_events(request):
            if ev.kind == "token" and ev.text:
                yield ev.text
