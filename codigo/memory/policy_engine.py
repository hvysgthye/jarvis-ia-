import time
import uuid
import re
from typing import Any, Dict, Optional
from types import MappingProxyType
from .contracts import (
    EvaluationVerdict,
    LifecycleState,
    MemoryItem,
    MemoryType,
    PolicyEvaluationResult,
)

class MemoryPolicyEngine:
    PERMANENT_KEYWORDS = ["recordar siempre", "aprender", "memorizar", "preferencia permanente", "decisin oficial"]

    def evaluate_candidate(
        self,
        workspace_id: str,
        content: str,
        proposed_type: Optional[MemoryType] = None,
        metadata: Optional[Dict[str, Any]] = None
    ) -> PolicyEvaluationResult:
        if not content or not content.strip():
            return PolicyEvaluationResult(
                verdict=EvaluationVerdict.DISCARD,
                reason="El contenido propuesto estǭ vaco o no es vǭlido."
            )

        content_clean = content.strip()
        
        # Secret Isolation (ADR-004)
        if re.search(r'(?i)(password|secret|api_key|token|bearer)\s*[:=]', content_clean):
            return PolicyEvaluationResult(
                verdict=EvaluationVerdict.DISCARD,
                reason="Violacin de poltica: se detectaron credenciales o secretos en el contenido."
            )
            
        memory_id = f"mem_{uuid.uuid4().hex[:8]}"

        requires_perm_ack = any(
            re.search(rf"\b{kw}\b", content_clean.lower()) for kw in self.PERMANENT_KEYWORDS
        ) or (proposed_type == MemoryType.PERMANENT)

        safe_metadata = MappingProxyType(metadata.copy() if metadata else {})

        if requires_perm_ack:
            item = MemoryItem(
                memory_id=memory_id,
                workspace_id=workspace_id,
                memory_type=MemoryType.PERMANENT,
                content=content_clean,
                lifecycle_state=LifecycleState.ACTIVE,
                metadata=safe_metadata,
                timestamp=time.time()
            )
            return PolicyEvaluationResult(
                verdict=EvaluationVerdict.PROPOSE_PERMANENT,
                reason="Requiere autorizacin previa del usuario.",
                requires_user_confirmation=True,
                proposed_item=item
            )

        item = MemoryItem(
            memory_id=memory_id,
            workspace_id=workspace_id,
            memory_type=proposed_type or MemoryType.TEMPORAL,
            content=content_clean,
            lifecycle_state=LifecycleState.ACTIVE,
            metadata=safe_metadata,
            timestamp=time.time()
        )
        return PolicyEvaluationResult(
            verdict=EvaluationVerdict.STORE_TEMPORAL,
            reason="Clasificado como memoria temporal.",
            requires_user_confirmation=False,
            proposed_item=item
        )
