from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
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
    active_memory_snippets: List[str] = field(default_factory=list)
    session_metadata: Dict[str, Any] = field(default_factory=dict)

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
