"""
Adaptador de Google Gemini API (GeminiAdapter) sobre httpx (ADR-004).

Soporta generación estándar, conversaciones multi-turno, function/tool calling,
streaming SSE, cálculo de uso/coste real y backoff ante errores transitorios.
"""

import json
import os
import re
import time
from typing import Any, Dict, Iterator, List, Optional, Tuple
import httpx

from .base import BaseLLMAdapter
from .contracts import ChatMessage, LLMRequest, LLMResponse, StreamChunkEvent, ToolCallRequest, unfreeze_value
from .openai_compatible import (
    OpenAICompatibleConfig,
    OpenAICompatibleRequest,
    OpenAICompatibleResponse,
    PrivacyEgressViolationError,
)


_API_KEY_PATTERN = re.compile(r"(?:AIza[0-9A-Za-z_-]+|AQ\.[0-9A-Za-z._-]+)")

# Tarifas de referencia por millón de tokens (USD) para estimación local
_GEMINI_RATES_PER_M: Dict[str, Tuple[float, float]] = {
    "gemini-3.5-flash-lite": (0.10, 0.40),
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-2.5-pro": (1.25, 10.00),
    "gemini-2.0-flash": (0.10, 0.40),
}


def _redact_api_key(text: str, api_key: str) -> str:
    cleaned = _API_KEY_PATTERN.sub("[REDACTED_KEY]", text)
    if api_key:
        cleaned = cleaned.replace(api_key, "[REDACTED_KEY]")
    return cleaned


class GeminiAdapter(BaseLLMAdapter):
    """Adaptador para Google Gemini Developer API v1beta sobre httpx."""

    _BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
    _VERTEX_EXPRESS_BASE_URL = "https://aiplatform.googleapis.com/v1/publishers/google"
    _TRANSIENT_HTTP_CODES = {408, 429, 500, 502, 503, 504}

    def __init__(
        self,
        api_key: Optional[str] = None,
        default_model: str = "gemini-2.5-flash",
        timeout_seconds: float = 60.0,
        max_retries: int = 2,
        retry_delay: float = 0.2,
        transport: Optional[httpx.BaseTransport] = None,
        base_url: Optional[str] = None,
    ):
        resolved_model = default_model or os.environ.get("JARVIS_GEMINI_MODEL", "gemini-2.5-flash")
        super().__init__(provider_name="gemini_api", default_model=resolved_model)
        self._api_key = (api_key if api_key is not None else os.environ.get("GEMINI_API_KEY", "")).strip()
        raw_timeout = os.environ.get("JARVIS_LLM_TIMEOUT", "").strip()
        self._timeout = float(raw_timeout) if (raw_timeout and timeout_seconds == 60.0) else float(timeout_seconds)
        self._max_retries = max(0, int(max_retries))
        self._retry_delay = max(0.0, float(retry_delay))
        self._transport = transport
        env_base = os.environ.get("JARVIS_GEMINI_BASE_URL", "").strip()
        resolved_base = base_url or env_base or self._BASE_URL
        self._base_url = resolved_base.rstrip("/")

    def _build_payload(self, request: LLMRequest) -> Dict[str, Any]:
        contents: List[Dict[str, Any]] = []
        system_parts: List[str] = []
        if request.system_instruction:
            system_parts.append(request.system_instruction)

        if request.messages:
            for msg in request.messages:
                role_lower = (msg.role or "user").lower()
                if role_lower == "system":
                    if msg.content:
                        system_parts.append(msg.content)
                    continue
                if role_lower == "tool":
                    fn_name = msg.name or msg.tool_call_id or "tool_fn"
                    try:
                        parsed_content = json.loads(msg.content) if msg.content else {}
                        if not isinstance(parsed_content, dict):
                            parsed_content = {"result": parsed_content}
                    except Exception:
                        parsed_content = {"result": msg.content}
                    contents.append(
                        {
                            "role": "user",
                            "parts": [
                                {
                                    "functionResponse": {
                                        "name": fn_name,
                                        "response": parsed_content,
                                    }
                                }
                            ],
                        }
                    )
                    continue

                gemini_role = "model" if role_lower in ("assistant", "model") else "user"
                parts: List[Dict[str, Any]] = []
                if msg.content:
                    parts.append({"text": msg.content})
                for img in getattr(msg, "images", ()) or ():
                    if img.data_base64:
                        parts.append(
                            {
                                "inlineData": {
                                    "mimeType": img.mime_type or "image/png",
                                    "data": img.data_base64,
                                }
                            }
                        )
                for tc in msg.tool_calls:
                    parts.append(
                        {
                            "functionCall": {
                                "name": tc.name,
                                "args": unfreeze_value(tc.arguments),
                            }
                        }
                    )
                if parts:
                    contents.append({"role": gemini_role, "parts": parts})
        else:
            contents.append({"role": "user", "parts": [{"text": request.prompt}]})

        if not contents:
            contents.append({"role": "user", "parts": [{"text": request.prompt or ""}]})

        payload: Dict[str, Any] = {
            "contents": contents,
            "generationConfig": {
                "temperature": request.temperature,
                "maxOutputTokens": request.max_tokens,
            },
        }
        if (
            request.response_format
            and str(request.response_format).strip().lower() in ("json", "application/json", "json_object")
            and not request.tools
        ):
            payload["generationConfig"]["responseMimeType"] = "application/json"
        if system_parts:
            payload["systemInstruction"] = {
                "parts": [{"text": "\n".join(system_parts)}]
            }
        if request.tools:
            declarations = []
            for tool in request.tools:
                declarations.append(
                    {
                        "name": tool.name,
                        "description": tool.description,
                        "parameters": unfreeze_value(tool.parameters_schema)
                        if tool.parameters_schema
                        else {"type": "object", "properties": {}},
                    }
                )
            payload["tools"] = [{"functionDeclarations": declarations}]

        return payload

    def _estimate_cost(self, model_name: str, prompt_tokens: int, completion_tokens: int) -> float:
        in_rate, out_rate = _GEMINI_RATES_PER_M.get(model_name, (0.15, 0.60))
        return round((prompt_tokens * in_rate + completion_tokens * out_rate) / 1_000_000.0, 8)

    def _parse_response_data(self, res_data: Dict[str, Any], model_name: str, latency_ms: float) -> LLMResponse:
        candidates = res_data.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            return LLMResponse(
                text_output="",
                model_name=model_name,
                provider_name=self.provider_name,
                success=False,
                error_message="Respuesta de Gemini sin 'candidates' válidos.",
                latency_ms=latency_ms,
            )

        cand = candidates[0]
        content = cand.get("content") or {}
        parts = content.get("parts") or []
        text_chunks: List[str] = []
        tool_calls: List[ToolCallRequest] = []

        for idx, part in enumerate(parts):
            if not isinstance(part, dict):
                continue
            if "text" in part and part["text"] is not None:
                text_chunks.append(str(part["text"]))
            if "functionCall" in part and isinstance(part["functionCall"], dict):
                fc = part["functionCall"]
                fn_name = str(fc.get("name", ""))
                fn_args = fc.get("args") if isinstance(fc.get("args"), dict) else {}
                if fn_name:
                    tool_calls.append(
                        ToolCallRequest(
                            call_id=f"gemini_call_{idx}_{fn_name}",
                            name=fn_name,
                            arguments=fn_args,
                        )
                    )

        usage_raw = res_data.get("usageMetadata") or {}
        prompt_tok = int(usage_raw.get("promptTokenCount", 0) or 0)
        comp_tok = int(usage_raw.get("candidatesTokenCount", 0) or 0)
        total_tok = int(usage_raw.get("totalTokenCount", prompt_tok + comp_tok) or 0)
        usage_tokens = {
            "prompt_tokens": prompt_tok,
            "completion_tokens": comp_tok,
            "total_tokens": total_tok,
        }
        finish_reason = str(cand.get("finishReason", "STOP")).lower()
        cost_usd = self._estimate_cost(model_name, prompt_tok, comp_tok)

        return LLMResponse(
            text_output="\n".join(text_chunks).strip() if text_chunks else "",
            model_name=model_name,
            provider_name=self.provider_name,
            success=True,
            usage_tokens=usage_tokens,
            tool_calls=tuple(tool_calls),
            latency_ms=latency_ms,
            estimated_cost_usd=cost_usd,
            finish_reason="tool_calls" if tool_calls else finish_reason,
        )

    def _make_client(self) -> httpx.Client:
        kwargs: Dict[str, Any] = {"timeout": self._timeout}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.Client(**kwargs)

    def generate(self, request: LLMRequest) -> LLMResponse:
        model_name = str(request.parameters.get("model", self.default_model))
        if not self._api_key:
            return LLMResponse(
                text_output="",
                model_name=model_name,
                provider_name=self.provider_name,
                success=False,
                error_message="GEMINI_API_KEY no configurada.",
            )

        endpoint = f"{self._base_url}/models/{model_name}:generateContent"
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self._api_key,
        }
        payload = self._build_payload(request)
        last_error_msg = "Fallo desconocido comunicando con Gemini API"
        t0 = time.perf_counter()

        for attempt in range(self._max_retries + 1):
            try:
                with self._make_client() as client:
                    resp = client.post(endpoint, headers=headers, json=payload)
                if resp.status_code in self._TRANSIENT_HTTP_CODES:
                    last_error_msg = f"HTTP {resp.status_code} desde Gemini API"
                    if attempt < self._max_retries:
                        if self._retry_delay > 0:
                            time.sleep(self._retry_delay * (2**attempt))
                        continue
                    break
                if resp.status_code >= 400:
                    last_error_msg = f"Fallo HTTP {resp.status_code} en Gemini API: {_redact_api_key(resp.text[:200], self._api_key)}"
                    break
                res_data = resp.json()
                latency_ms = round((time.perf_counter() - t0) * 1000.0, 3)
                return self._parse_response_data(res_data, model_name, latency_ms)
            except (httpx.TimeoutException, httpx.TransportError, OSError) as exc:
                last_error_msg = f"Fallo de comunicación con Gemini API: {_redact_api_key(str(exc), self._api_key)}"
                if attempt < self._max_retries:
                    if self._retry_delay > 0:
                        time.sleep(self._retry_delay * (2**attempt))
                    continue
                break
            except Exception as exc:
                last_error_msg = f"Error procesando respuesta de Gemini API: {_redact_api_key(str(exc), self._api_key)}"
                break

        return LLMResponse(
            text_output="",
            model_name=model_name,
            provider_name=self.provider_name,
            success=False,
            error_message=last_error_msg,
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )

    def generate_stream_events(self, request: LLMRequest) -> Iterator[StreamChunkEvent]:
        if not self._api_key:
            raise RuntimeError("GEMINI_API_KEY no configurada.")

        self._last_stream_tool_calls = ()
        model_name = str(request.parameters.get("model", self.default_model))
        endpoint = f"{self._base_url}/models/{model_name}:streamGenerateContent?alt=sse"
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self._api_key,
        }
        payload = self._build_payload(request)
        collected_calls: List[ToolCallRequest] = []

        with self._make_client() as client:
            with client.stream("POST", endpoint, headers=headers, json=payload) as resp:
                if resp.status_code >= 400:
                    raise RuntimeError(f"Gemini stream HTTP {resp.status_code}")
                for line in resp.iter_lines():
                    if not line:
                        continue
                    data_str = line[5:].strip() if line.startswith("data:") else line.strip()
                    if not data_str or data_str == "[DONE]":
                        continue
                    chunk = json.loads(data_str)
                    candidates = chunk.get("candidates") or []
                    if not candidates:
                        continue
                    parts = (candidates[0].get("content") or {}).get("parts") or []
                    for part in parts:
                        if not isinstance(part, dict):
                            continue
                        if part.get("text"):
                            yield StreamChunkEvent(
                                kind="token",
                                text=str(part["text"]),
                                provider_name=self.provider_name,
                                model_name=model_name,
                            )
                        if "functionCall" in part and isinstance(part["functionCall"], dict):
                            fc = part["functionCall"]
                            fn_name = str(fc.get("name", ""))
                            fn_args = fc.get("args") if isinstance(fc.get("args"), dict) else {}
                            if fn_name:
                                collected_calls.append(
                                    ToolCallRequest(
                                        call_id=f"gemini_call_{len(collected_calls)}_{fn_name}",
                                        name=fn_name,
                                        arguments=fn_args,
                                    )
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


class GeminiOpenAICompatibleBridge:
    """
    Puente ligero que adapta `GeminiAdapter` al contrato `OpenAICompatibleAdapter`
    consumido por `IntelligenceGateway` como proveedor remoto (con guardia LOCAL_ONLY).
    """

    def __init__(self, adapter: GeminiAdapter, *, offline_mode: bool = False) -> None:
        self._adapter = adapter
        self.config = OpenAICompatibleConfig(
            base_url=getattr(adapter, "_base_url", GeminiAdapter._BASE_URL),
            api_key=getattr(adapter, "_api_key", ""),
            model=adapter.default_model,
            timeout_s=float(getattr(adapter, "_timeout", 60.0)),
            max_retries=int(getattr(adapter, "_max_retries", 2)),
            offline_mode=bool(offline_mode),
        )

    @property
    def gemini_adapter(self) -> GeminiAdapter:
        return self._adapter

    def _enforce_egress_guard(self, privacy_scope: str) -> None:
        scope_norm = (privacy_scope or "").strip().upper()
        if scope_norm == "LOCAL_ONLY" or self.config.offline_mode:
            raise PrivacyEgressViolationError(
                f"Bloqueo fail-closed (ADR-022): proveedor remoto Gemini prohibido bajo privacy_scope='{scope_norm}'.",
                base_url=self.config.base_url,
                privacy_scope=scope_norm,
                offline_mode=self.config.offline_mode,
            )

    def _to_llm_request(self, request: OpenAICompatibleRequest, *, stream: bool) -> LLMRequest:
        msgs = tuple(ChatMessage(role=m.role, content=m.content) for m in request.messages)
        last_user = ""
        for m in reversed(msgs):
            if m.role == "user" and m.content:
                last_user = m.content
                break
        params: Dict[str, Any] = {}
        if request.model:
            params["model"] = request.model
        return LLMRequest(
            prompt=last_user or (msgs[-1].content if msgs else ""),
            messages=msgs,
            temperature=float(request.temperature),
            max_tokens=int(request.max_tokens) if request.max_tokens is not None else 1024,
            parameters=params,
            workspace_id=request.workspace_id,
            stream=stream,
        )

    def chat_complete(self, request: OpenAICompatibleRequest) -> OpenAICompatibleResponse:
        self._enforce_egress_guard(request.privacy_scope)
        llm_req = self._to_llm_request(request, stream=False)
        res = self._adapter.generate(llm_req)
        if not res.success:
            raise RuntimeError(res.error_message or "Fallo en GeminiAdapter remoto.")
        usage = res.usage_tokens or {}
        pt = int(usage.get("prompt_tokens", 0) or 0)
        ct = int(usage.get("completion_tokens", 0) or 0)
        tt = int(usage.get("total_tokens", pt + ct) or 0)
        return OpenAICompatibleResponse(
            model=res.model_name or self.config.model,
            content=res.text_output,
            finish_reason=res.finish_reason or "stop",
            prompt_tokens=pt,
            completion_tokens=ct,
            total_tokens=tt,
            latency_ms=float(res.latency_ms or 0.0),
            status_code=200,
            attempts=1,
        )

    def stream_chat_complete(self, request: OpenAICompatibleRequest) -> Iterator[str]:
        self._enforce_egress_guard(request.privacy_scope)
        llm_req = self._to_llm_request(request, stream=True)
        return self._adapter.generate_stream(llm_req)
