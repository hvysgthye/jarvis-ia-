import uuid
import time
from typing import Any, Dict, Optional
from jarvis.events import SystemEvent, SystemEventBus
from .contracts import (
    EvaluationVerdict,
    LifecycleState,
    MemoryItem,
    MemoryQuery,
    MemoryQueryResult,
    MemoryType,
    PolicyEvaluationResult,
)
from .policy_engine import MemoryPolicyEngine
from .provider import BaseStorageProvider
from .vector_provider import VectorStorageProvider
from .embedding import DeterministicEmbeddingProvider
from .retriever import ContextRetriever
from .longterm.knowledge_graph import KnowledgeGraphManager

class MemoryEngine:
    def __init__(self, provider: Optional[BaseStorageProvider] = None, event_bus: Optional[SystemEventBus] = None):
        if provider is None:
            provider = VectorStorageProvider(DeterministicEmbeddingProvider())
        self._provider = provider
        self._policy_engine = MemoryPolicyEngine()
        self._retriever = ContextRetriever(self._provider)
        self._graph = KnowledgeGraphManager()
        self._event_bus = event_bus

    @property
    def graph(self):
        return self._graph

    def _publish_event(self, event_type: str, correlation_id: str, causation_id: Optional[str], payload: Dict[str, Any], workspace_id: str):
        if self._event_bus:
            event = SystemEvent(
                event_id=f"evt_{uuid.uuid4().hex[:8]}",
                timestamp=time.time(),
                correlation_id=correlation_id,
                causation_id=causation_id,
                aggregate_id="memory",
                aggregate_type="MemoryEngine",
                event_type=event_type,
                payload=payload,
                metadata={},
                workspace_id=workspace_id
            )
            self._event_bus.publish(event)

    def evaluate_and_store(self, workspace_id: str, content: str, proposed_type: Optional[MemoryType] = None, metadata: Optional[Dict[str, Any]] = None) -> PolicyEvaluationResult:
        eval_result = self._policy_engine.evaluate_candidate(
            workspace_id=workspace_id,
            content=content,
            proposed_type=proposed_type,
            metadata=metadata
        )

        if eval_result.verdict in (EvaluationVerdict.STORE_TEMPORAL, EvaluationVerdict.PROPOSE_PERMANENT):
            if not eval_result.requires_user_confirmation and eval_result.proposed_item:
                self._provider.save(eval_result.proposed_item)
                self._publish_event("MemoryWritten", correlation_id=eval_result.proposed_item.memory_id, causation_id=None, payload={"memory_id": eval_result.proposed_item.memory_id}, workspace_id=workspace_id)

        return eval_result

    def save_confirmed_item(self, item: MemoryItem) -> None:
        self._provider.save(item)

    def query_context(self, query: MemoryQuery) -> MemoryQueryResult:
        res = self._retriever.retrieve(query)
        self._publish_event("MemoryRead", correlation_id=query.query_text, causation_id=query.causation_id, payload={"query": query.query_text, "results_count": len(res.items)}, workspace_id=query.workspace_id)
        return res

    def forget(self, workspace_id: str, memory_id: str) -> None:
        self._provider.update_lifecycle(workspace_id, memory_id, LifecycleState.DELETED)
# --- ARB-19 COGNITIVE MEMORY ENGINE ---
from typing import List, Dict, Any, Optional
from jarvis.events.contracts import SystemEvent
from .models import CognitiveMemory, MemoryType, Lifecycle
from .store import IMemoryStore

class CognitiveMemoryEngine:
    def __init__(self, store: IMemoryStore):
        self._store = store

    def process_event(self, event: SystemEvent, sequence_number: int) -> None:
        payload = event.payload
        memory_id = payload.get("memory_id")
        if not memory_id:
            return # Not a valid cognitive memory event

        # Handle different lifecycle events
        if event.event_type == "CognitiveMemoryProposed":
            memory = CognitiveMemory(
                memory_id=memory_id,
                proposal_event_id=event.event_id,
                causation_id=event.causation_id or "",
                correlation_id=event.correlation_id,
                workspace_id=event.workspace_id,
                type=MemoryType(payload.get("type", "FACT")),
                lifecycle=Lifecycle.PROPOSED,
                content=payload.get("content", ""),
                timestamp=event.timestamp
            )
            self._store.upsert_projection(memory, sequence_number)

        elif event.event_type == "CognitiveMemoryActivated":
            self._store.update_lifecycle(memory_id, Lifecycle.ACTIVE, sequence_number)

        elif event.event_type == "CognitiveMemoryArchived":
            self._store.update_lifecycle(memory_id, Lifecycle.ARCHIVED, sequence_number)

        elif event.event_type == "CognitiveMemoryForgotten":
            self._store.update_lifecycle(memory_id, Lifecycle.FORGOTTEN, sequence_number)

    def replay_from_store(self, event_store: Any) -> None:
        '''
        Full rebuild/replay algorithm from EventStore.
        event_store must expose a method to get events after a sequence_number.
        '''
        last_seq = self._store.get_last_sequence_number()
        # In this Gate 1 stub, we assume event_store.get_events_after returns (sequence, SystemEvent)
        events = event_store.get_events_after(last_seq, event_types=[
            "CognitiveMemoryProposed", "CognitiveMemoryActivated",
            "CognitiveMemoryArchived", "CognitiveMemoryForgotten"
        ])

        for seq, evt in events:
            self.process_event(evt, seq)
