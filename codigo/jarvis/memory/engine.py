import json
import sqlite3
import uuid
import time
from typing import Any, Dict, List, Optional, Tuple
from jarvis.events import SystemEvent, SystemEventBus
from .consolidator import MemoryConsolidator
from .contracts import (
    EvaluationVerdict,
    LifecycleState,
    MemoryItem,
    MemoryQuery,
    MemoryQueryResult,
    MemoryType,
    PolicyEvaluationResult,
    PrivacyClassification,
    ValidationStatus,
)
from .policy_engine import MemoryPolicyEngine
from .provider import BaseStorageProvider
from .vector_provider import VectorStorageProvider
from .embedding import DeterministicEmbeddingProvider
from .retriever import ContextRetriever
from .longterm.knowledge_graph import KnowledgeGraphManager
from .models import CognitiveMemory, Lifecycle, MemoryType as CognitiveMemoryType
from .store import IMemoryStore

class MemoryEngine:
    def __init__(
        self,
        provider: Optional[BaseStorageProvider] = None,
        event_bus: Optional[SystemEventBus] = None,
        consolidator: Optional[MemoryConsolidator] = None,
    ):
        if provider is None:
            provider = VectorStorageProvider(DeterministicEmbeddingProvider())
        self._provider = provider
        self._policy_engine = MemoryPolicyEngine()
        provider_db_path = getattr(self._provider, "db_path", None)
        self._consolidator = consolidator or MemoryConsolidator(db_path=provider_db_path)
        self._retriever = ContextRetriever(self._provider, consolidator=self._consolidator)
        self._graph = KnowledgeGraphManager()
        self._event_bus = event_bus

    @property
    def graph(self):
        return self._graph

    @property
    def consolidator(self) -> MemoryConsolidator:
        return self._consolidator

    def close(self) -> None:
        """Cierra de forma ordenada las conexiones del provider subyacente (p.ej. PersistentVectorProvider)."""
        close_fn = getattr(self._provider, "close", None)
        if callable(close_fn):
            close_fn()

    def shutdown(self) -> None:
        self.close()

    def _publish_event(self, event_type: str, correlation_id: str, causation_id: Optional[str], payload: Dict[str, Any], workspace_id: str):
        if self._event_bus:
            event = SystemEvent(
                event_id=f"evt_{uuid.uuid4().hex}",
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

    def query_context(
        self,
        query: MemoryQuery,
        *,
        user_id: Optional[str] = None,
        allowed_privacy: Optional[Tuple[PrivacyClassification, ...]] = None,
        exclude_statuses: Optional[Tuple[ValidationStatus, ...]] = None,
        include_local_only: Optional[bool] = None,
    ) -> MemoryQueryResult:
        res = self._retriever.retrieve(
            query,
            user_id=user_id,
            allowed_privacy=allowed_privacy,
            exclude_statuses=exclude_statuses,
            include_local_only=include_local_only,
        )
        self._publish_event(
            "MemoryRead",
            correlation_id=query.query_text,
            causation_id=query.causation_id,
            payload={"query": query.query_text, "results_count": len(res.items)},
            workspace_id=query.workspace_id,
        )
        return res

    def forget(self, workspace_id: str, memory_id: str) -> None:
        self._provider.update_lifecycle(workspace_id, memory_id, LifecycleState.DELETED)


# --- ARB-19 COGNITIVE MEMORY ENGINE ---
class CognitiveMemoryEngine:
    _COGNITIVE_EVENT_TYPES = (
        "CognitiveMemoryProposed",
        "CognitiveMemoryActivated",
        "CognitiveMemoryArchived",
        "CognitiveMemoryForgotten",
    )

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
                type=CognitiveMemoryType(payload.get("type", "FACT")),
                lifecycle=Lifecycle.PROPOSED,
                content=payload.get("content", ""),
                timestamp=event.timestamp
            )
            self._store.upsert_projection(memory, sequence_number)

        elif event.event_type == "CognitiveMemoryActivated":
            self._update_store_lifecycle(memory_id, Lifecycle.ACTIVE, sequence_number, event.workspace_id)

        elif event.event_type == "CognitiveMemoryArchived":
            self._update_store_lifecycle(memory_id, Lifecycle.ARCHIVED, sequence_number, event.workspace_id)

        elif event.event_type == "CognitiveMemoryForgotten":
            self._update_store_lifecycle(memory_id, Lifecycle.FORGOTTEN, sequence_number, event.workspace_id)

    def _update_store_lifecycle(
        self,
        memory_id: str,
        new_lifecycle: Lifecycle,
        sequence_number: int,
        workspace_id: Optional[str],
    ) -> None:
        from .store import CognitiveMemoryStore
        if isinstance(self._store, CognitiveMemoryStore):
            self._store.update_lifecycle(memory_id, new_lifecycle, sequence_number, workspace_id=workspace_id)
        else:
            self._store.update_lifecycle(memory_id, new_lifecycle, sequence_number)

    def replay_from_store(self, event_store: Any, workspace_id: Optional[str] = None) -> int:
        '''
        Full rebuild/replay algorithm from EventStore.
        Soporta stores con get_events_after, PersistentEventStore (SQLite db_path),
        e InMemoryEventStore (_events).
        '''
        last_seq = self._store.get_last_sequence_number()
        count = 0

        if hasattr(event_store, "get_events_after"):
            events = event_store.get_events_after(last_seq, event_types=list(self._COGNITIVE_EVENT_TYPES))
            for seq, evt in events:
                if workspace_id is not None and evt.workspace_id != workspace_id:
                    continue
                self.process_event(evt, seq)
                count += 1
            return count

        if hasattr(event_store, "db_path"):
            from .sqlite_utils import open_sqlite

            conn = open_sqlite(event_store.db_path, timeout=15.0)
            try:
                query = (
                    "SELECT rowid, event_id, workspace_id, causation_id, correlation_id, "
                    "aggregate_id, aggregate_type, event_type, timestamp, payload, metadata, version "
                    "FROM system_events "
                    "WHERE rowid > ? AND event_type IN ("
                    "'CognitiveMemoryProposed','CognitiveMemoryActivated',"
                    "'CognitiveMemoryArchived','CognitiveMemoryForgotten'"
                    ")"
                )
                params: List[Any] = [last_seq]
                if workspace_id is not None:
                    query += " AND workspace_id = ?"
                    params.append(workspace_id)
                query += " ORDER BY rowid ASC"
                rows = conn.execute(query, tuple(params)).fetchall()
            finally:
                conn.close()

            for row in rows:
                (
                    rowid, event_id, evt_ws_id, causation_id, correlation_id,
                    aggregate_id, aggregate_type, event_type, timestamp,
                    payload_raw, metadata_raw, version
                ) = row
                evt = SystemEvent(
                    event_id=event_id,
                    timestamp=timestamp,
                    correlation_id=correlation_id,
                    causation_id=causation_id,
                    aggregate_id=aggregate_id,
                    aggregate_type=aggregate_type,
                    event_type=event_type,
                    payload=json.loads(payload_raw),
                    metadata=json.loads(metadata_raw),
                    workspace_id=evt_ws_id,
                    version=version,
                )
                self.process_event(evt, rowid)
                count += 1
            return count

        if hasattr(event_store, "_events"):
            for rowid, evt in enumerate(event_store._events, start=1):
                if rowid <= last_seq:
                    continue
                if evt.event_type not in self._COGNITIVE_EVENT_TYPES:
                    continue
                if workspace_id is not None and evt.workspace_id != workspace_id:
                    continue
                self.process_event(evt, rowid)
                count += 1
            return count

        return 0
