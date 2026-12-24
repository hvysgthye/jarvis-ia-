import json
import re
from .base import BaseLLMAdapter
from .contracts import LLMRequest, LLMResponse


class MockLLMAdapter(BaseLLMAdapter):
    """Adaptador de pruebas que simula inferencia de modelos IA sin red."""

    def __init__(self, default_response: str = None):
        super().__init__(provider_name="mock_provider", default_model="mock-v1")
        self._default_response = default_response

    def _extract_target_capability(self, prompt: str) -> str:
        marker = "Contexto:"
        idx = prompt.find(marker)
        if idx != -1:
            after = prompt[idx + len(marker):].lstrip()
            first_line = after.splitlines()[0].strip() if after else ""
            if first_line.startswith("{"):
                try:
                    ctx = json.loads(first_line)
                    if isinstance(ctx, dict):
                        for key in ("target", "default_target"):
                            val = ctx.get(key)
                            if isinstance(val, str) and val.strip():
                                return val.strip()
                except json.JSONDecodeError:
                    pass
            for key in ("target", "default_target"):
                match = re.search(rf'"{key}"\s*:\s*"([^"]+)"', after)
                if match and match.group(1).strip():
                    return match.group(1).strip()
        return "OBSIDIAN_CAPABILITY"

    def generate(self, request: LLMRequest) -> LLMResponse:
        output_text = self._default_response

        if output_text is None:
            if "hypothesis_description" in request.prompt:
                target_cap = self._extract_target_capability(request.prompt)
                output_text = json.dumps(
                    {
                        "hypothesis_description": "Mocked deterministic hypothesis",
                        "confidence": 0.85,
                        "target_capability": target_cap,
                        "parameters": {},
                        "rationale": "Mock rationale",
                    },
                    indent=2,
                )
            elif "what_worked" in request.prompt:
                improvements = ["Optimizar plan"]
                # Backward compatibility check for Reflection tests
                if "Steps: 10" in request.prompt or "Steps: 6" in request.prompt or "Steps: 7" in request.prompt or "Steps: 8" in request.prompt or "Steps: 9" in request.prompt:
                    improvements.append("Optimizar plan de pasos para reducir latencia.")

                worked = ["Ejecucion de pipeline completada."] if "Success: True" in request.prompt else []
                failed = ["Fallo"] if "Success: False" in request.prompt else []

                output_text = f"""{{
  "what_worked": {str(worked).replace("'", '"')},
  "what_failed": {str(failed).replace("'", '"')},
  "improvements_suggested": {str(improvements).replace("'", '"')},
  "patterns_identified": []
}}"""
            elif "quality_score" in request.prompt:
                output_text = """{
  "passed": true,
  "quality_score": 0.9,
  "coherence_score": 0.95,
  "risk_level": "LOW",
  "critique_notes": ["Evaluacion de coherencia completada con exito."]
}"""
            elif "pattern_type" in request.prompt:
                output_text = """{
  "pattern_type": "HIGH_SUCCESS_STRATEGY",
  "description": "Mocked deterministic execution pattern",
  "confidence": 0.9
}"""
            else:
                output_text = "{}"

        return LLMResponse(
            text_output=output_text,
            model_name=self.default_model,
            provider_name=self.provider_name,
            success=True,
            usage_tokens={"prompt_tokens": len(request.prompt.split()), "completion_tokens": 15}
        )