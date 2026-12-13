"""
Contratos Inmutables de Seguridad Enterprise (codigo/security/).
Fase III — Programa A.
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List


class Role(Enum):
    ADMIN = "ADMIN"
    APPROVER = "APPROVER"
    AUDITOR = "AUDITOR"
    DEVELOPER = "DEVELOPER"
    OPERATOR = "OPERATOR"
    GUEST = "GUEST"
    SYSTEM = "SYSTEM"


@dataclass(frozen=True)
class UserIdentity:
    """Representación de una identidad autenticada."""
    user_id: str
    username: str
    role: Role
    permissions: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SecurityEvent:
    """Evento de auditoría de seguridad firmado inmutable."""
    event_id: str
    event_type: str  # e.g. "FailedLogin", "UnauthorizedToolAccess", "WorkspaceViolation", "PermissionDenied"
    user_id: str
    workspace_id: str
    details: Dict[str, Any] = field(default_factory=dict)
    integrity_hash: str = ""
    timestamp: float = 0.0


@dataclass(frozen=True)
class SecurityReport:
    """Reporte consolidado de auditoría de seguridad."""
    report_id: str
    total_events: int
    failed_logins: int
    unauthorized_accesses: int
    events: List[SecurityEvent] = field(default_factory=list)
    timestamp: float = 0.0
