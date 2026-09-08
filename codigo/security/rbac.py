"""
Control de Acceso Basado en Roles (RBAC) para JARVIS AI.
Fase III — Programa A.
"""

from typing import List, Optional
from .contracts import Role, UserIdentity


class RBACManager:
    """Verificador de autorizaciones y permisos de herramientas."""

    DEFAULT_ROLE_PERMISSIONS = {
        Role.ADMIN: ["read", "write", "execute", "admin", "*"],
        Role.DEVELOPER: ["read", "write", "execute"],
        Role.OPERATOR: ["read", "execute"],
        Role.GUEST: ["read"],
        Role.SYSTEM: ["*"]
    }

    def has_permission(self, identity: UserIdentity, required_permission: str) -> bool:
        if not identity:
            return False

        # Admin o System poseen todos los permisos
        if identity.role in (Role.ADMIN, Role.SYSTEM) or "*" in identity.permissions:
            return True

        role_perms = self.DEFAULT_ROLE_PERMISSIONS.get(identity.role, [])
        if "*" in role_perms or required_permission in role_perms or required_permission in identity.permissions:
            return True

        return False
