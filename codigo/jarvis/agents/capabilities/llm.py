"""
LLM Capability
Implementa la ejecución de solicitudes a un modelo de lenguaje.
Garantiza el aislamiento, protección de CircuitBreaker e integración con BaseLLMAdapter (TASK-D1).
"""

import os
from typing import Any, Optional, Union
from .base import BaseCapability
from .contracts import CapabilityResult
from jarvis.adapters.base import BaseLLMAdapter
from jarvis.adapters.contracts import ChatMessage, LLMRequest
from jarvis.agents.contracts import AgentTaskRequest
from jarvis.resilience.circuit_breaker import CircuitBreaker, CircuitBreakerOpenException
from jarvis.resilience.contracts import CircuitState


class LLMClientException(Exception):
    """Excepción base para fallos en el cliente LLM."""

    pass


class LLMTimeoutException(LLMClientException):
    pass


def _build_personal_system_instruction() -> str:
    owner_name = os.environ.get("JARVIS_OWNER_NAME", "").strip()
    owner_clause = f"de {owner_name}" if owner_name else "del usuario"
    return (
        f"Eres JARVIS, el asistente personal inteligente {owner_clause}. "
        "Responde en español de forma natural, clara, directa y útil. "
        "Utiliza los recuerdos y el contexto proporcionado cuando sea relevante, sin inventar datos ni resultados. "
        "Si falta información para completar una tarea, dilo con honestidad y sugiere el siguiente paso práctico."
    )


_JARVIS_PERSONAL_SYSTEM_INSTRUCTION = (
    "Eres JARVIS, el asistente personal inteligente del usuario. "
    "Responde en español de forma natural, clara, directa y útil. "
    "Utiliza los recuerdos y el contexto proporcionado cuando sea relevante, sin inventar datos ni resultados. "
    "Si falta información para completar una tarea, dilo con honestidad y sugiere el siguiente paso práctico."
)
_PROJECT_BRIEFING_SYSTEM_INSTRUCTION = _JARVIS_PERSONAL_SYSTEM_INSTRUCTION


class DummyLLMClient:
    """Cliente simulado determinista para LLMCapability en modo mock/testing."""

    def generate(self, prompt: str) -> str:
        if "simular_timeout" in prompt.lower():
            raise LLMTimeoutException("Timeout al conectar con el proveedor LLM.")
        if "simular_error" in prompt.lower():
            raise LLMClientException("Error inesperado en la API del LLM.")
        return f"Respuesta generada para: {prompt}"


class LLMCapability(BaseCapability):
    """
    Capacidad para invocar a un Modelo de Lenguaje con protección de CircuitBreaker (ARB-13 Fase E).
    Acepta un BaseLLMAdapter real (GeminiAdapter, OllamaAdapter, ModelRouter) o un cliente legacy.
    """

    def __init__(
        self,
        client: Optional[Union[DummyLLMClient, BaseLLMAdapter, Any]] = None,
        circuit_breaker: Optional[CircuitBreaker] = None,
        adapter: Optional[BaseLLMAdapter] = None,
        allow_dummy: Optional[bool] = None,
    ):
        infra_real = os.environ.get("JARVIS_INFRA_MODE", "").strip().lower() == "real"
        llm_prov = os.environ.get("JARVIS_LLM_PROVIDER", "").strip().lower()
        is_prod = os.environ.get("JARVIS_ENV", "").strip().lower() == "production"
        forbid_dummy = (
            allow_dummy is False
            or (
                allow_dummy is None
                and infra_real
                and (is_prod or (llm_prov not in ("", "mock")))
            )
        )
        if adapter is not None:
            self._adapter: Optional[BaseLLMAdapter] = adapter
            self._client: Optional[Any] = None
        elif isinstance(client, BaseLLMAdapter):
            self._adapter = client
            self._client = None
        else:
            if forbid_dummy and (client is None or isinstance(client, DummyLLMClient)):
                raise ValueError(
                    "DummyLLMClient prohibido en JARVIS_INFRA_MODE=real; proporcione un BaseLLMAdapter real."
                )
            self._adapter = None
            self._client = client or DummyLLMClient()
        self._circuit_breaker = circuit_breaker or CircuitBreaker(failure_threshold=5, reset_timeout_seconds=5.0)

    @property
    def capability_name(self) -> str:
        return "LLM_CAPABILITY"

    @property
    def circuit_breaker(self) -> CircuitBreaker:
        return self._circuit_breaker

    @property
    def adapter(self) -> Optional[BaseLLMAdapter]:
        return self._adapter

    def _invoke_adapter(self, request: AgentTaskRequest, prompt: str):
        assert self._adapter is not None
        params = dict(request.parameters or {})
        exec_ctx = getattr(request, "execution_context", None)
        raw_snippets = getattr(exec_ctx, "active_memory_snippets", None) or ()
        memory_snippets = [str(s).strip() for s in raw_snippets if s is not None and str(s).strip()]

        effective_prompt = prompt
        if memory_snippets:
            memory_block = "\n".join(f"- {snippet}" for snippet in memory_snippets)
            effective_prompt = (
                f"Contexto de memoria semántica recuperada:\n{memory_block}\n\n"
                f"Solicitud del usuario:\n{prompt}"
            )

        raw_messages = params.get("messages")
        if isinstance(raw_messages, (list, tuple)) and raw_messages:
            messages = tuple(raw_messages)
        else:
            conv_hist = params.get("conversation_history") or ()
            hist_msgs = [
                ChatMessage(role=str(t.get("role", "user")), content=str(t.get("content", "")))
                for t in conv_hist
                if isinstance(t, dict) and t.get("content")
            ]
            if hist_msgs and effective_prompt:
                hist_msgs.append(ChatMessage(role="user", content=effective_prompt))
            messages = tuple(hist_msgs)

        default_system = _build_personal_system_instruction()
        base_system = params.get("system_instruction")
        if base_system and str(base_system).strip():
            system_instruction = f"{str(base_system).strip()}\n\n{default_system}"
        else:
            system_instruction = default_system

        raw_tools = params.get("tools")
        tools = tuple(raw_tools) if isinstance(raw_tools, (list, tuple)) else ()
        llm_req = LLMRequest(
            prompt=effective_prompt,
            system_instruction=system_instruction,
            temperature=float(params.get("temperature", 0.7)),
            max_tokens=int(params.get("max_tokens", 1000)),
            parameters=params,
            messages=messages,
            tools=tools,
            response_format=params.get("response_format"),
            stream=bool(params.get("stream", False)),
            workspace_id=request.execution_context.workspace_id,
        )
        res = self._adapter.generate(llm_req)
        if not res.success:
            err = res.error_message or "Fallo del adaptador LLM."
            if "timeout" in err.lower() or "timed out" in err.lower():
                raise LLMTimeoutException(err)
            raise LLMClientException(err)
        return res

    def execute(self, request: AgentTaskRequest) -> CapabilityResult:
        prompt = request.parameters.get("prompt", "")
        if not prompt and not request.parameters.get("messages"):
            return CapabilityResult(
                success=False,
                output_text="",
                error_message="El parámetro 'prompt' es obligatorio.",
            )

        # Validación Fail-Closed previa: si el circuito está OPEN, no invocar la llamada remota
        if self._circuit_breaker.state == CircuitState.OPEN:
            return CapabilityResult(
                success=False,
                output_text="",
                error_message="CircuitBreaker en estado OPEN. Solicitud rechazada.",
            )

        try:
            if self._adapter is not None:
                llm_res = self._circuit_breaker.execute(lambda: self._invoke_adapter(request, prompt))
                usage = dict(llm_res.usage_tokens or {})
                total_tokens = (
                    usage.get("total_tokens")
                    or (usage.get("prompt_tokens", 0) + usage.get("completion_tokens", 0))
                    or (usage.get("input_tokens", 0) + usage.get("output_tokens", 0))
                    or usage.get("eval_count", 0)
                    or len(llm_res.text_output)
                )
                return CapabilityResult(
                    success=True,
                    output_text=llm_res.text_output,
                    data={
                        "tokens_used": total_tokens,
                        "usage_tokens": usage,
                        "model_name": llm_res.model_name,
                        "provider_name": llm_res.provider_name,
                        "cost_usd": getattr(llm_res, "estimated_cost_usd", getattr(llm_res, "cost_usd", 0.0)),
                        "tool_calls": [
                            {
                                "call_id": tc.call_id,
                                "tool_name": getattr(tc, "name", getattr(tc, "tool_name", "")),
                                "arguments": dict(tc.arguments),
                            }
                            for tc in getattr(llm_res, "tool_calls", ())
                        ],
                    },
                )

            response_text = self._circuit_breaker.execute(lambda: self._client.generate(prompt))
            return CapabilityResult(
                success=True,
                output_text=response_text,
                data={"tokens_used": len(response_text)},
            )
        except CircuitBreakerOpenException:
            return CapabilityResult(
                success=False,
                output_text="",
                error_message="CircuitBreaker en estado OPEN. Solicitud rechazada.",
            )
        except LLMTimeoutException as e:
            return CapabilityResult(
                success=False,
                output_text="",
                error_message=f"Timeout del LLM: {str(e)}",
            )
        except LLMClientException as e:
            return CapabilityResult(
                success=False,
                output_text="",
                error_message=f"Fallo del cliente LLM: {str(e)}",
            )
        except Exception as e:
            return CapabilityResult(
                success=False,
                output_text="",
                error_message=f"Error interno inesperado en LLMCapability: {str(e)}",
            )
