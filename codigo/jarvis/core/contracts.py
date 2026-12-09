from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Dict, List, Mapping, Optional, Tuple
from enum import Enum, auto

class CoreStatus(Enum):
    SUCCESS = auto()
    ERROR = auto()
    REQUIRES_USER_CONFIRMATION = auto()

class IntentType(Enum):
    QUERY = auto()
    ACTION = auto()
    CONVERSATION = auto()
    ACTION_EXECUTION = auto()
    MEMORY_STORE = auto()
    WORKSPACE_SWITCH = auto()

@dataclass(frozen=True)
class ParsedIntent:
    intent_type: IntentType
    confidence: float
    target_capability: str = "default_capability"
    requires_confirmation: bool = False
    entities: Dict[str, Any] = field(default_factory=dict)
    parameters: Dict[str, Any] = field(default_factory=dict)

@dataclass(frozen=True)
class ExecutionPlan:
    steps: List[Any] = field(default_factory=list)
    strategy: str = "default"
    plan_id: str = "plan_default"
    intent: Optional[ParsedIntent] = None
    assigned_target: str = "default"

@dataclass(frozen=True)
class ExecutionResult:
    success: bool
    execution_id: str = "exec_default"
    output_text: str = ""
    data: Dict[str, Any] = field(default_factory=dict)

@dataclass(frozen=True)
class EnrichedContext:
    workspace_id: str
    user_id: str
    active_memory_snippets: Tuple[str, ...] = field(default_factory=tuple)
    session_metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))
    identity_envelope: Optional[Any] = None
    governed_memory_ids: Tuple[str, ...] = field(default_factory=tuple)
    privacy_scope: str = "LOCAL_ONLY"

    def __post_init__(self) -> None:
        snippets = tuple(self.active_memory_snippets) if self.active_memory_snippets else ()
        meta = MappingProxyType(dict(self.session_metadata)) if self.session_metadata else MappingProxyType({})
        mem_ids = tuple(self.governed_memory_ids) if self.governed_memory_ids else ()
        object.__setattr__(self, "active_memory_snippets", snippets)
        object.__setattr__(self, "session_metadata", meta)
        object.__setattr__(self, "governed_memory_ids", mem_ids)

    def with_metadata(self, **updates: Any) -> "EnrichedContext":
        merged = dict(self.session_metadata)
        merged.update(updates)
        return EnrichedContext(
            workspace_id=self.workspace_id,
            user_id=self.user_id,
            active_memory_snippets=self.active_memory_snippets,
            session_metadata=merged,
            identity_envelope=self.identity_envelope,
            governed_memory_ids=self.governed_memory_ids,
            privacy_scope=self.privacy_scope,
        )

@dataclass(frozen=True)
class CoreErrorDetails:
    code: str
    message: str
    details: Dict[str, Any] = field(default_factory=dict)

@dataclass(frozen=True)
class CoreRequest:
    message: str
    workspace_id: str
    request_id: str = "req_default"
    channel_id: str = "cli"
    user_id: str = "default_user"
    metadata: Dict[str, Any] = field(default_factory=dict)
    timestamp: float = 0.0

@dataclass(frozen=True)
class CoreResponse:
    status: CoreStatus
    request_id: str = "req_default"
    execution_id: str = "exec_default"
    text_output: str = ""
    data: Dict[str, Any] = field(default_factory=dict)
    confirmation_reason: Optional[str] = None
    error: Optional[CoreErrorDetails] = None
    timestamp: float = 0.0
