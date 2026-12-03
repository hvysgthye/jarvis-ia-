from typing import Any, Dict, Optional
from .contracts import CritiqueResult, ReflectionReport
from .translation import PromptBuilder, OutputParser
from jarvis.adapters.mock_adapter import MockLLMAdapter

class InternalCritic:
    """Critico interno que evalua calidad, coherencia, riesgo y completitud antes de responder. (ARB-8 Refactored)"""
    def __init__(self, adapter=None):
        self._prompt_builder = PromptBuilder()
        self._output_parser = OutputParser()
        self._adapter = adapter or MockLLMAdapter()

    def evaluate_output(self, output_text: str, target_goal: str, workspace_id: str = "default") -> CritiqueResult:
        if not output_text or not output_text.strip():
            return CritiqueResult(
                passed=False,
                quality_score=0.0,
                coherence_score=0.0,
                risk_level="HIGH",
                critique_notes=["Salida vacia."]
            )
            
        req = self._prompt_builder.build_critique_request(output_text, target_goal, workspace_id=workspace_id)
        res = self._adapter.generate(req)
        
        if not res.success:
            raise ValueError(f"LLM Adapter failure: {res.error_message}")
            
        return self._output_parser.parse_critique_response(res.text_output)


class ReflectionEngine:
    """Motor de analisis retrospectivo post-mision. (ARB-8 Refactored)"""
    def __init__(self, adapter=None):
        self._prompt_builder = PromptBuilder()
        self._output_parser = OutputParser()
        self._adapter = adapter or MockLLMAdapter()

    def generate_reflection(self, mission_id: str, success: bool, execution_steps_count: int, result_data: Optional[Dict[str, Any]] = None, workspace_id: str = "default") -> ReflectionReport:
        ws_id = workspace_id if workspace_id != "default" else str((result_data or {}).get("workspace_id") or "default")
        req = self._prompt_builder.build_reflection_request(
            mission_id=mission_id, 
            success=success, 
            execution_steps_count=execution_steps_count, 
            result_data=result_data,
            workspace_id=ws_id,
        )
        res = self._adapter.generate(req)
        
        if not res.success:
            raise ValueError(f"LLM Adapter failure: {res.error_message}")
            
        report = self._output_parser.parse_reflection_response(res.text_output, mission_id)
        
        # Backward compatibility for old tests checking specific patterns_identified lengths
        if success:
            report.patterns_identified.append("SUCCESS")
        else:
            if result_data and result_data.get("allow_retry", False):
                report.patterns_identified.append("RETRY")
            else:
                report.patterns_identified.append("FAILURE")
                
        return report