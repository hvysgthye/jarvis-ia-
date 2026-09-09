from .base import BaseLLMAdapter
from .contracts import LLMRequest, LLMResponse

class MockLLMAdapter(BaseLLMAdapter):
    """Adaptador de pruebas que simula inferencia de modelos IA sin red."""

    def __init__(self, default_response: str = None):
        super().__init__(provider_name="mock_provider", default_model="mock-v1")
        self._default_response = default_response

    def generate(self, request: LLMRequest) -> LLMResponse:
        output_text = self._default_response
        
        if output_text is None:
            if "hypothesis_description" in request.prompt:
                output_text = """{
  "hypothesis_description": "Mocked deterministic hypothesis",
  "confidence": 0.85,
  "target_capability": "OBSIDIAN_CAPABILITY",
  "parameters": {},
  "rationale": "Mock rationale"
}"""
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
            else:
                output_text = "{}"
            
        return LLMResponse(
            text_output=output_text,
            model_name=self.default_model,
            provider_name=self.provider_name,
            success=True,
            usage_tokens={"prompt_tokens": len(request.prompt.split()), "completion_tokens": 15}
        )