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
    CONTEXTUAL = "CONTEXTUAL"

class LifecycleState(Enum):
    ACTIVE = "ACTIVE"
    ARCHIVED = "ARCHIVED"
    DELETED = "DELETED"

class EvaluationVerdict(Enum):
    DISCARD = "DISCARD"
    STORE_TEMPORAL = "STORE_TEMPORAL"
    PROPOSE_PERMANENT = "PROPOSE_PERMANENT"


class MemoryProvenance(Enum):
    USER_EXPLICIT = "USER_EXPLICIT"
    CONVERSATION_INFERRED = "CONVERSATION_INFERRED"
    SYSTEM_OBSERVED = "SYSTEM_OBSERVED"
    EXTERNAL_IMPORTED = "EXTERNAL_IMPORTED"
    SYNC_REPLICA = "SYNC_REPLICA"


class PrivacyClassification(Enum):
    LOCAL_ONLY = "LOCAL_ONLY"
    PRIVATE = "PRIVATE"
    WORKSPACE = "WORKSPACE"


class ValidationStatus(Enum):
    VERIFIED = "VERIFIED"
    PROVISIONAL = "PROVISIONAL"
    CONTESTED = "CONTESTED"
    SUPERSEDED = "SUPERSEDED"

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
    user_id: Optional[str] = None
    allowed_privacy: Optional[Tuple[PrivacyClassification, ...]] = None
    exclude_statuses: Tuple[ValidationStatus, ...] = (ValidationStatus.SUPERSEDED,)
    include_local_only: bool = True

@dataclass(frozen=True)
class MemoryQueryResult:
    query_id: str
    items: Tuple[MemoryItem, ...]


@dataclass(frozen=True)
class MemoryGovernanceMeta:
    memory_id: str
    workspace_id: str
    user_id: str = "default_user"
    provenance: MemoryProvenance = MemoryProvenance.USER_EXPLICIT
    privacy_classification: PrivacyClassification = PrivacyClassification.PRIVATE
    validation_status: ValidationStatus = ValidationStatus.PROVISIONAL
    dek_epoch: int = 1
    retention_days: Optional[int] = None
    expires_at: Optional[float] = None
    updated_at: float = 0.0


@dataclass(frozen=True)
class DeletionVerificationReport:
    memory_id: str
    workspace_id: str
    dek_rotated_or_destroyed: bool
    secure_delete_enabled: bool
    fts5_purged: bool
    wal_checkpoint_truncated: bool
    tombstone_emitted: bool
    tombstone_epoch: int
    deleted_at: float
    verified_clean: bool


@dataclass(frozen=True)
class SyncEnvelopeBatch:
    batch_id: str
    workspace_id: str
    sender_device_id: str
    epoch: int
    seq_start: int
    seq_end: int
    canonical_aad: bytes
    nonce: bytes
    ciphertext: bytes
    gcm_tag: bytes
    ed25519_signature: bytes
    envelope_type: str = "delta"
    timestamp_utc: float = 0.0


@dataclass(frozen=True)
class DeviceCertificateRegistration:
    device_id: str
    workspace_id: str
    user_id: str
    ed25519_public_key: bytes
    x25519_public_key: bytes
    sas_code: str
    sas_verified: bool = False
    epoch: int = 1
    revoked: bool = False
    registered_at: float = 0.0
    revoked_at: Optional[float] = None
