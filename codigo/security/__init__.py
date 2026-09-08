"""
Subpaquete de Seguridad Enterprise (codigo/security/).
Fase III — Programa A.
"""

from .contracts import Role, UserIdentity, SecurityEvent, SecurityReport
from .identity import CredentialStore, IdentityProvider, SessionManager, AuthenticationManager
from .rbac import RBACManager
from .secrets import SecretProvider, EnvironmentSecretProvider, EncryptedSecretProvider
from .signature import EventSigner

__all__ = [
    "Role",
    "UserIdentity",
    "SecurityEvent",
    "SecurityReport",
    "CredentialStore",
    "IdentityProvider",
    "SessionManager",
    "AuthenticationManager",
    "RBACManager",
    "SecretProvider",
    "EnvironmentSecretProvider",
    "EncryptedSecretProvider",
    "EventSigner",
]
