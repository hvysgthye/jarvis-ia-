"""
Adaptador de Modelos Locales Ollama (OllamaAdapter) mediante ADR-004.

Responsabilidades:
- Implementar la comunicación HTTP con modelos locales servidos por Ollama.

Dependencias Permitidas:
- json, urllib.request y typing nativos de Python.
- .base, .contracts.
"""

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional
from .base import BaseLLMAdapter
from .contracts import LLMRequest, LLMResponse


class OllamaAdapter(BaseLLMAdapter):
    """Adaptador para interactuar con Ollama local (ADR-004)."""

    _TRANSIENT_HTTP_CODES = {408, 429, 500, 502, 503, 504}

    def __init__(
        self,
        host_url: Optional[str] = None,
        default_model: str = "llama3",
        max_retries: int = 2,
        retry_delay: float = 0.1,
        raise_on_error: bool = False,
    ):
        super().__init__(provider_name="ollama_local", default_model=default_model)
        resolved_url = (
            host_url
            if host_url is not None
            else os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")
        )
        parsed = urllib.parse.urlparse(resolved_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(
                f"URL de Ollama inválida (se requiere esquema http o https): {resolved_url}"
            )
        self._host_url = resolved_url.rstrip("/")
        self._max_retries = max(0, int(max_retries))
        self._retry_delay = max(0.0, float(retry_delay))
        self._raise_on_error = bool(raise_on_error)

    def generate(self, request: LLMRequest) -> LLMResponse:
        endpoint = f"{self._host_url}/api/generate"
        model_name = request.parameters.get("model", self.default_model)
        payload = {
            "model": model_name,
            "prompt": request.prompt,
            "stream": False,
            "options": {
                "temperature": request.temperature
            }
        }
        if request.system_instruction:
            payload["system"] = request.system_instruction

        data = json.dumps(payload).encode("utf-8")
        last_error: Optional[Exception] = None

        for attempt in range(self._max_retries + 1):
            try:
                req = urllib.request.Request(
                    endpoint,
                    data=data,
                    headers={"Content-Type": "application/json"},
                )
                with urllib.request.urlopen(req, timeout=15) as resp:
                    res_data = json.loads(resp.read().decode("utf-8"))
                    output_text = res_data.get("response", "")
                    return LLMResponse(
                        text_output=output_text,
                        model_name=model_name,
                        provider_name=self.provider_name,
                        success=True,
                        usage_tokens={"eval_count": res_data.get("eval_count", 0)}
                    )
            except urllib.error.HTTPError as e:
                last_error = e
                if e.code not in self._TRANSIENT_HTTP_CODES:
                    break
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                last_error = e
            except Exception as e:
                last_error = e
                break

            if attempt < self._max_retries and self._retry_delay > 0:
                time.sleep(self._retry_delay * (attempt + 1))

        if self._raise_on_error:
            raise RuntimeError(f"Fallo definitivo tras reintentos con Ollama: {last_error}") from last_error

        return LLMResponse(
            text_output="",
            model_name=model_name,
            provider_name=self.provider_name,
            success=False,
            error_message=f"Fallo de comunicación con Ollama tras reintentos: {last_error}"
        )
