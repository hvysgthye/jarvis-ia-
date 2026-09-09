"""
Adaptador de Modelos Locales Ollama (OllamaAdapter) mediante ADR-004.

Responsabilidades:
- Implementar la comunicación HTTP con modelos locales servidos por Ollama.

Dependencias Permitidas:
- json, urllib.request y typing nativos de Python.
- .base, .contracts.
"""

import json
import urllib.request
from typing import Any, Dict, Optional
from .base import BaseLLMAdapter
from .contracts import LLMRequest, LLMResponse


class OllamaAdapter(BaseLLMAdapter):
    """Adaptador para interactuar con Ollama local (ADR-004)."""

    def __init__(self, host_url: str = "http://localhost:11434", default_model: str = "llama3"):
        super().__init__(provider_name="ollama_local", default_model=default_model)
        self._host_url = host_url

    def generate(self, request: LLMRequest) -> LLMResponse:
        endpoint = f"{self._host_url}/api/generate"
        payload = {
            "model": request.parameters.get("model", self.default_model),
            "prompt": request.prompt,
            "stream": False,
            "options": {
                "temperature": request.temperature
            }
        }
        if request.system_instruction:
            payload["system"] = request.system_instruction

        try:
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(endpoint, data=data, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                res_data = json.loads(resp.read().decode("utf-8"))
                output_text = res_data.get("response", "")
                return LLMResponse(
                    text_output=output_text,
                    model_name=payload["model"],
                    provider_name=self.provider_name,
                    success=True,
                    usage_tokens={"eval_count": res_data.get("eval_count", 0)}
                )
        except Exception as e:
            return LLMResponse(
                text_output="",
                model_name=payload["model"],
                provider_name=self.provider_name,
                success=False,
                error_message=f"Fallo de comunicación con Ollama: {str(e)}"
            )
