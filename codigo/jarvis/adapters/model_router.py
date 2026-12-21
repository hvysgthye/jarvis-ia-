"""
Enrutador Inteligente de Modelos LLM (ModelRouter) con Failover, CircuitBreaker,
recorte de ventana de contexto y contabilidad de uso por workspace (ADR-004).
"""

import json
import threading
from typing import Dict, Iterator, List, Optional, Sequence, Tuple

from jarvis.resilience.circuit_breaker import CircuitBreaker, CircuitBreakerOpenException
from jarvis.resilience.contracts import CircuitState
from .base import BaseLLMAdapter
from .contracts import ChatMessage, LLMRequest, LLMResponse, StreamChunkEvent, ToolCallRequest
import logging

_logger = logging.getLogger(__name__)


class _AdapterFailureSignal(RuntimeError):
    """Señal interna para informar al CircuitBreaker cuando un adaptador devuelve success=False."""

    def __init__(self, response: LLMResponse):
        super().__init__(response.error_message or "Adapter error")
        self.response = response


class ModelRouter(BaseLLMAdapter):
    """
    Orquesta múltiples proveedores LLM (p.ej. Gemini + Ollama) con failover
    automático, protección por CircuitBreaker, recorte de ventana de contexto y
    registro por workspace de tokens, llamadas, failovers y coste estimado.
    """

    def __init__(
        self,
        adapters: Sequence[BaseLLMAdapter],
        max_context_tokens: int = 16000,
        failure_threshold: int = 3,
        reset_timeout_seconds: float = 15.0,
    ):
        adapter_list = [a for a in adapters if a is not None]
        if not adapter_list:
            raise ValueError("ModelRouter requiere al menos un adaptador LLM válido.")
        primary = adapter_list[0]
        super().__init__(provider_name="model_router", default_model=primary.default_model)
        self._adapters: List[BaseLLMAdapter] = adapter_list
        self._max_context_tokens = max(256, int(max_context_tokens))
        self._breakers: Dict[Tuple[str, str], CircuitBreaker] = {
            self._breaker_key(adapter): CircuitBreaker(
                failure_threshold=failure_threshold,
                reset_timeout_seconds=reset_timeout_seconds,
            )
            for adapter in adapter_list
        }
        self._usage_lock = threading.Lock()
        self._workspace_usage: Dict[str, Dict[str, float]] = {}

    @staticmethod
    def _breaker_key(adapter: BaseLLMAdapter) -> Tuple[str, str]:
        return (str(adapter.provider_name), str(adapter.default_model))

    @property
    def adapters(self) -> List[BaseLLMAdapter]:
        return list(self._adapters)

    @staticmethod
    def _estimate_tokens(text: str) -> int:
        if not text:
            return 0
        # Aproximación conservadora (~4 chars/token) compatible offline
        return max(1, (len(text) + 3) // 4)

    def _trim_request_context(self, request: LLMRequest) -> LLMRequest:
        budget = max(128, self._max_context_tokens - min(request.max_tokens, self._max_context_tokens // 2))
        sys_tokens = self._estimate_tokens(request.system_instruction or "")
        remaining = max(64, budget - sys_tokens)

        if request.messages:
            system_msgs = [m for m in request.messages if (m.role or "").lower() == "system"]
            non_system_msgs = [m for m in request.messages if (m.role or "").lower() != "system"]
            sys_msg_tokens = sum(self._estimate_tokens(m.content) + 4 for m in system_msgs)
            non_sys_budget = max(64, remaining - sys_msg_tokens)
            preserved: List[ChatMessage] = []
            used = 0
            # Conservar mensajes system intactos y los turnos más recientes dentro del presupuesto
            for msg in reversed(non_system_msgs):
                cost = self._estimate_tokens(msg.content) + 4
                if preserved and used + cost > non_sys_budget:
                    break
                preserved.append(msg)
                used += cost
            preserved.reverse()
            combined = system_msgs + preserved
            if len(combined) == len(request.messages):
                return request
            return LLMRequest(
                prompt=request.prompt,
                system_instruction=request.system_instruction,
                temperature=request.temperature,
                max_tokens=request.max_tokens,
                parameters=dict(request.parameters),
                messages=tuple(combined),
                tools=request.tools,
                workspace_id=request.workspace_id,
                stream=request.stream,
                response_format=request.response_format,
            )

        max_chars = remaining * 4
        if len(request.prompt) <= max_chars:
            return request
        trimmed_prompt = request.prompt[-max_chars:]
        return LLMRequest(
            prompt=trimmed_prompt,
            system_instruction=request.system_instruction,
            temperature=request.temperature,
            max_tokens=request.max_tokens,
            parameters=dict(request.parameters),
            messages=request.messages,
            tools=request.tools,
            workspace_id=request.workspace_id,
            stream=request.stream,
            response_format=request.response_format,
        )

    def _record_usage(self, workspace_id: str, response: LLMResponse, failover_occurred: bool) -> None:
        ws_key = (workspace_id or "default").strip() or "default"
        usage = response.usage_tokens or {}
        prompt_tok = int(usage.get("prompt_tokens", 0) or 0)
        comp_tok = int(usage.get("completion_tokens", usage.get("eval_count", 0)) or 0)
        total_tok = int(usage.get("total_tokens", prompt_tok + comp_tok) or 0)
        with self._usage_lock:
            stats = self._workspace_usage.setdefault(
                ws_key,
                {
                    "calls": 0,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                    "failovers": 0,
                    "estimated_cost_usd": 0.0,
                },
            )
            stats["calls"] += 1
            stats["prompt_tokens"] += prompt_tok
            stats["completion_tokens"] += comp_tok
            stats["total_tokens"] += total_tok
            if failover_occurred:
                stats["failovers"] += 1
            stats["estimated_cost_usd"] = round(
                float(stats["estimated_cost_usd"]) + float(response.estimated_cost_usd or 0.0),
                8,
            )

    def get_workspace_usage(self, workspace_id: str) -> Dict[str, float]:
        ws_key = (workspace_id or "default").strip() or "default"
        with self._usage_lock:
            stats = self._workspace_usage.get(ws_key)
            if stats is None:
                return {
                    "calls": 0,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                    "failovers": 0,
                    "estimated_cost_usd": 0.0,
                }
            return dict(stats)

    def get_all_usage(self) -> Dict[str, Dict[str, float]]:
        with self._usage_lock:
            return {ws: dict(vals) for ws, vals in self._workspace_usage.items()}

    def get_usage_snapshot(self) -> Dict[str, Dict[str, float]]:
        return self.get_all_usage()

    def generate(self, request: LLMRequest) -> LLMResponse:
        bounded_request = self._trim_request_context(request)
        errors: List[str] = []

        for idx, adapter in enumerate(self._adapters):
            breaker = self._breakers[self._breaker_key(adapter)]

            def _invoke(target_adapter: BaseLLMAdapter = adapter) -> LLMResponse:
                res = target_adapter.generate(bounded_request)
                if not res.success:
                    raise _AdapterFailureSignal(res)
                return res

            try:
                resp = breaker.execute(_invoke)
                self._record_usage(bounded_request.workspace_id, resp, failover_occurred=(idx > 0))
                return resp
            except CircuitBreakerOpenException as exc:
                errors.append(f"{adapter.provider_name}: {exc}")
            except _AdapterFailureSignal as exc:
                errors.append(f"{adapter.provider_name}: {exc.response.error_message}")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{adapter.provider_name}: {exc}")

        return LLMResponse(
            text_output="",
            model_name=self.default_model,
            provider_name=self.provider_name,
            success=False,
            error_message="Todos los proveedores LLM fallaron en ModelRouter: " + " | ".join(errors),
        )

    def _estimate_request_prompt_tokens(self, request: LLMRequest) -> int:
        parts: List[str] = []
        if request.system_instruction:
            parts.append(request.system_instruction)
        if request.messages:
            parts.extend(m.content for m in request.messages if m.content)
        elif request.prompt:
            parts.append(request.prompt)
        return self._estimate_tokens("\n".join(parts))

    def generate_stream_events(self, request: LLMRequest) -> Iterator[StreamChunkEvent]:
        """Streaming estructurado (texto + tool_calls) protegido por CircuitBreaker y failover."""
        self._last_stream_tool_calls = ()
        bounded_request = self._trim_request_context(request)
        prompt_tokens = self._estimate_request_prompt_tokens(bounded_request)
        errors: List[str] = []

        for idx, adapter in enumerate(self._adapters):
            breaker = self._breakers[self._breaker_key(adapter)]
            if breaker.state == CircuitState.OPEN:
                errors.append(f"{adapter.provider_name}: CircuitBreaker en estado OPEN.")
                continue

            emitted = False
            emitted_chunks: List[str] = []
            collected_calls: List[ToolCallRequest] = []
            try:
                ev_iter = iter(adapter.generate_stream_events(bounded_request))
                first_ev: Optional[StreamChunkEvent] = None
                for candidate in ev_iter:
                    if candidate.kind == "done":
                        continue
                    if candidate.kind == "token" and not candidate.text:
                        continue
                    if candidate.kind == "tool_calls" and not candidate.tool_calls:
                        continue
                    first_ev = candidate
                    break

                if first_ev is None:
                    breaker.record_failure()
                    errors.append(f"{adapter.provider_name}: Stream vacío sin chunks")
                    continue

                breaker.record_success()
                emitted = True
                if first_ev.kind == "token":
                    emitted_chunks.append(first_ev.text)
                elif first_ev.kind == "tool_calls":
                    collected_calls.extend(first_ev.tool_calls)
                yield first_ev

                for ev in ev_iter:
                    if ev.kind == "done":
                        continue
                    if ev.kind == "token" and ev.text:
                        emitted_chunks.append(ev.text)
                        yield ev
                    elif ev.kind == "tool_calls" and ev.tool_calls:
                        collected_calls.extend(ev.tool_calls)
                        yield ev
                    elif ev.kind == "error":
                        yield ev

                if collected_calls:
                    self._last_stream_tool_calls = tuple(collected_calls)

                comp_tokens = self._estimate_tokens("".join(emitted_chunks))
                self._record_usage(
                    bounded_request.workspace_id,
                    LLMResponse(
                        text_output="",
                        model_name=adapter.default_model,
                        provider_name=adapter.provider_name,
                        success=True,
                        usage_tokens={
                            "prompt_tokens": prompt_tokens,
                            "completion_tokens": comp_tokens,
                            "total_tokens": prompt_tokens + comp_tokens,
                        },
                        tool_calls=tuple(collected_calls),
                    ),
                    failover_occurred=(idx > 0),
                )
                yield StreamChunkEvent(
                    kind="done",
                    provider_name=adapter.provider_name,
                    model_name=adapter.default_model,
                )
                return
            except CircuitBreakerOpenException as exc:
                errors.append(f"{adapter.provider_name}: {exc}")
            except Exception as exc:  # noqa: BLE001
                breaker.record_failure()
                if emitted:
                    comp_tokens = self._estimate_tokens("".join(emitted_chunks))
                    self._record_usage(
                        bounded_request.workspace_id,
                        LLMResponse(
                            text_output="",
                            model_name=adapter.default_model,
                            provider_name=adapter.provider_name,
                            success=False,
                            usage_tokens={
                                "prompt_tokens": prompt_tokens,
                                "completion_tokens": comp_tokens,
                                "total_tokens": prompt_tokens + comp_tokens,
                            },
                            error_message=str(exc),
                        ),
                        failover_occurred=(idx > 0),
                    )
                    yield StreamChunkEvent(
                        kind="error",
                        provider_name=adapter.provider_name,
                        model_name=adapter.default_model,
                        error_message=str(exc),
                    )
                    return
                errors.append(f"{adapter.provider_name}: {exc}")

        raise RuntimeError("Streaming falló en ModelRouter: " + " | ".join(errors))

    def generate_stream(self, request: LLMRequest) -> Iterator[str]:
        """
        Streaming protegido por CircuitBreaker y contabilidad de tokens por workspace.

        Garantía de integridad SSE:
        - Si un adaptador falla ANTES de emitir chunks (`emitted == False`), registra el
          fallo en su CircuitBreaker y hace failover limpio al siguiente adaptador.
        - Si ya se emitió al menos un chunk (`emitted == True`) y el stream se interrumpe,
          NUNCA concatena la salida de otro modelo: registra el fallo en el CircuitBreaker,
          contabiliza los tokens parciales y emite un evento SSE explícito de error/truncado.
        """
        bounded_request = self._trim_request_context(request)
        prompt_tokens = self._estimate_request_prompt_tokens(bounded_request)
        errors: List[str] = []

        for idx, adapter in enumerate(self._adapters):
            breaker = self._breakers[self._breaker_key(adapter)]
            if breaker.state == CircuitState.OPEN:
                errors.append(f"{adapter.provider_name}: CircuitBreaker en estado OPEN.")
                continue

            emitted = False
            emitted_chunks: List[str] = []
            try:
                stream_iter = iter(adapter.generate_stream(bounded_request))
                first_chunk: Optional[str] = None
                for candidate in stream_iter:
                    if candidate:
                        first_chunk = candidate
                        break

                if first_chunk is None:
                    breaker.record_failure()
                    errors.append(f"{adapter.provider_name}: Stream vacío sin chunks")
                    continue

                # Consumir el primer chunk real antes de cerrar HALF_OPEN -> CLOSED
                breaker.record_success()
                emitted = True
                emitted_chunks.append(first_chunk)
                yield first_chunk

                for chunk in stream_iter:
                    if not chunk:
                        continue
                    emitted_chunks.append(chunk)
                    yield chunk

                comp_tokens = self._estimate_tokens("".join(emitted_chunks))
                self._record_usage(
                    bounded_request.workspace_id,
                    LLMResponse(
                        text_output="",
                        model_name=adapter.default_model,
                        provider_name=adapter.provider_name,
                        success=True,
                        usage_tokens={
                            "prompt_tokens": prompt_tokens,
                            "completion_tokens": comp_tokens,
                            "total_tokens": prompt_tokens + comp_tokens,
                        },
                    ),
                    failover_occurred=(idx > 0),
                )
                return
            except CircuitBreakerOpenException as exc:
                errors.append(f"{adapter.provider_name}: {exc}")
            except Exception as exc:  # noqa: BLE001
                breaker.record_failure()

                if emitted:
                    comp_tokens = self._estimate_tokens("".join(emitted_chunks))
                    self._record_usage(
                        bounded_request.workspace_id,
                        LLMResponse(
                            text_output="",
                            model_name=adapter.default_model,
                            provider_name=adapter.provider_name,
                            success=False,
                            usage_tokens={
                                "prompt_tokens": prompt_tokens,
                                "completion_tokens": comp_tokens,
                                "total_tokens": prompt_tokens + comp_tokens,
                            },
                            error_message=str(exc),
                        ),
                        failover_occurred=(idx > 0),
                    )
                    payload = json.dumps(
                        {
                            "error": "stream_truncated",
                            "provider": adapter.provider_name,
                            "model": adapter.default_model,
                            "truncated": True,
                            "chunks_emitted": len(emitted_chunks),
                            "detail": str(exc),
                        },
                        ensure_ascii=False,
                    )
                    yield f"event: error\ndata: {payload}\n\n"
                    return
                errors.append(f"{adapter.provider_name}: {exc}")

        raise RuntimeError("Streaming falló en ModelRouter: " + " | ".join(errors))
