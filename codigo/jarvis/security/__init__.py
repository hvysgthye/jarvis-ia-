"""
Subpaquete de Seguridad Enterprise (codigo/security/).
Fase III — Programa A.
"""

from .contracts import Role, UserIdentity, SecurityEvent, SecurityReport
from .google_oauth import GoogleOAuthManager
from .identity import CredentialStore, IdentityProvider, SessionManager, AuthenticationManager
from .rbac import RBACManager
from .secrets import (
    SecretProvider,
    EnvironmentSecretProvider,
    EncodedSecretProvider,
    FileBackedSecretProvider,
)
from .signature import EventSigner

__all__ = [
    "Role",
    "UserIdentity",
    "SecurityEvent",
    "SecurityReport",
    "GoogleOAuthManager",
    "CredentialStore",
    "IdentityProvider",
    "SessionManager",
    "AuthenticationManager",
    "RBACManager",
    "SecretProvider",
    "EnvironmentSecretProvider",
    "EncodedSecretProvider",
    "FileBackedSecretProvider",
    "EventSigner",
]
