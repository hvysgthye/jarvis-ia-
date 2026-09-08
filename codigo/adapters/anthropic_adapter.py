"""
Adaptador de API de Anthropic / Claude (AnthropicAdapter) mediante ADR-004.

Responsabilidades:
- Implementar la comunicación con la API de Anthropic Claude.

Dependencias Permitidas:
- json, urllib.request, os y typing.
- .base, .contracts.
"""

import os
import json
import urllib.request
from typing import Any, Dict, Optional
from .base import BaseLLMAdapter
from .contracts import LLMRequest, LLMResponse


class AnthropicAdapter(BaseLLMAdapter):
    """Adaptador para API de Anthropic Claude (ADR-004)."""

    def __init__(self, api_key: Optional[str] = None, default_model: str = "claude-3-5-sonnet-20241022"):
        super().__init__(provider_name="anthropic_api", default_model=default_model)
        self._api_key = api_key if api_key is not None else os.environ.get("ANTHROPIC_API_KEY", "")

    def generate(self, request: LLMRequest) -> LLMResponse:
        if not self._api_key:
            return LLMResponse(
                text_output="",
                model_name=self.default_model,
                provider_name=self.provider_name,
                success=False,
                error_message="ANTHROPIC_API_KEY no configurada."
            )

        endpoint = "https://api.anthropic.com/v1/messages"
        payload = {
            "model": request.parameters.get("model", self.default_model),
            "max_tokens": request.max_tokens,
            "messages": [{"role": "user", "content": request.prompt}]
        }
        if request.system_instruction:
            payload["system"] = request.system_instruction

        try:
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                endpoint,
                data=data,
                headers={
                    "Content-Type": "application/json",
                    "x-api-key": self._api_key,
                    "anthropic-version": "2023-06-01"
                }
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                res_data = json.loads(resp.read().decode("utf-8"))
                output_text = res_data["content"][0]["text"]
                usage = res_data.get("usage", {})
                return LLMResponse(
                    text_output=output_text,
                    model_name=payload["model"],
                    provider_name=self.provider_name,
                    success=True,
                    usage_tokens=usage
                )
        except Exception as e:
            return LLMResponse(
                text_output="",
                model_name=payload["model"],
                provider_name=self.provider_name,
                success=False,
                error_message=f"Fallo de comunicación con Anthropic API: {str(e)}"
            )
