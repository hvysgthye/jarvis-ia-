from dataclasses import dataclass
from enum import Enum
from typing import Tuple

class MemoryType(Enum):
    FACT = "FACT"
    PREFERENCE = "PREFERENCE"
    EXPERIENCE = "EXPERIENCE"
    LEARNED_PATTERN = "LEARNED_PATTERN"

class Lifecycle(Enum):
    PROPOSED = "PROPOSED"
    ACTIVE = "ACTIVE"
    ARCHIVED = "ARCHIVED"
    FORGOTTEN = "FORGOTTEN"

@dataclass(frozen=True)
class CognitiveMemory:
    memory_id: str
    proposal_event_id: str
    causation_id: str
    correlation_id: str
    workspace_id: str
    type: MemoryType
    lifecycle: Lifecycle
    content: str
    timestamp: float
