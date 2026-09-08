"""
Adaptador de API de OpenAI / Compatibles (OpenAIAdapter) mediante ADR-004.

Responsabilidades:
- Implementar la comunicación con API HTTP compatibles con OpenAI.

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


class OpenAIAdapter(BaseLLMAdapter):
    """Adaptador para API de OpenAI (ADR-004)."""

    def __init__(self, api_key: Optional[str] = None, default_model: str = "gpt-4o-mini"):
        super().__init__(provider_name="openai_api", default_model=default_model)
        self._api_key = api_key if api_key is not None else os.environ.get("OPENAI_API_KEY", "")

    def generate(self, request: LLMRequest) -> LLMResponse:
        if not self._api_key:
            return LLMResponse(
                text_output="",
                model_name=self.default_model,
                provider_name=self.provider_name,
                success=False,
                error_message="OPENAI_API_KEY no configurada."
            )

        endpoint = "https://api.openai.com/v1/chat/completions"
        messages = []
        if request.system_instruction:
            messages.append({"role": "system", "content": request.system_instruction})
        messages.append({"role": "user", "content": request.prompt})

        payload = {
            "model": request.parameters.get("model", self.default_model),
            "messages": messages,
            "temperature": request.temperature,
            "max_tokens": request.max_tokens
        }

        try:
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                endpoint,
                data=data,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {self._api_key}"
                }
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                res_data = json.loads(resp.read().decode("utf-8"))
                output_text = res_data["choices"][0]["message"]["content"]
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
                error_message=f"Fallo de comunicación con OpenAI API: {str(e)}"
            )
