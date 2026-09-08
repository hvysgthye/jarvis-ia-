from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any, Dict, List, Optional, Tuple, Mapping
from types import MappingProxyType

class MemoryType(Enum):
    CONVERSATIONAL = "CONVERSATIONAL"
    TEMPORAL = "TEMPORAL"
    PERMANENT = "PERMANENT"
    PREFERENCE = "PREFERENCE"
    RESOURCE = "RESOURCE"
    SEMANTIC = "SEMANTIC"
    PROCEDURAL = "PROCEDURAL"
    EPISODIC = "EPISODIC"

class LifecycleState(Enum):
    ACTIVE = "ACTIVE"
    ARCHIVED = "ARCHIVED"
    DELETED = "DELETED"

class EvaluationVerdict(Enum):
    DISCARD = "DISCARD"
    STORE_TEMPORAL = "STORE_TEMPORAL"
    PROPOSE_PERMANENT = "PROPOSE_PERMANENT"

@dataclass(frozen=True)
class MemoryItem:
    memory_id: str
    workspace_id: str
    memory_type: MemoryType
    content: str
    lifecycle_state: LifecycleState = LifecycleState.ACTIVE
    tags: Tuple[str, ...] = field(default_factory=tuple)
    metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))
    timestamp: float = field(default=0.0)

@dataclass(frozen=True)
class KnowledgeNode:
    node_id: str
    workspace_id: str
    name: str
    category: str
    attributes: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

@dataclass(frozen=True)
class KnowledgeEdge:
    edge_id: str
    workspace_id: str
    source_node_id: str
    target_node_id: str
    relation_type: str
    weight: float = 1.0

@dataclass(frozen=True)
class PolicyEvaluationResult:
    verdict: EvaluationVerdict
    reason: str
    requires_user_confirmation: bool = False
    proposed_item: Optional[MemoryItem] = None

@dataclass(frozen=True)
class MemoryQuery:
    workspace_id: str
    query_text: str
    causation_id: Optional[str] = None
    memory_types: Optional[Tuple[MemoryType, ...]] = None
    tags: Optional[Tuple[str, ...]] = None
    limit: int = 10

@dataclass(frozen=True)
class MemoryQueryResult:
    query_id: str
    items: Tuple[MemoryItem, ...]
