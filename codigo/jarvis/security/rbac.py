"""
Control de Acceso Basado en Roles (RBAC) para JARVIS AI.
Fase III — Programa A / Aislamiento Multi-Tenant de Workspaces Fase B (TASK-B2).
"""

from .contracts import Role, UserIdentity


class RBACManager:
    """Verificador de autorizaciones, permisos de herramientas y pertenencia a workspaces."""

    RESERVED_INTERNAL_WORKSPACES = frozenset({"system", "system_security"})

    DEFAULT_ROLE_PERMISSIONS = {
        Role.ADMIN: ["read", "write", "execute", "approve", "audit", "admin", "*"],
        Role.APPROVER: ["read", "approve"],
        Role.AUDITOR: ["read", "audit"],
        Role.DEVELOPER: ["read", "write", "execute"],
        Role.OPERATOR: ["read", "execute"],
        Role.GUEST: ["read"],
        Role.SYSTEM: ["*"],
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

    def can_access_workspace(
        self,
        identity: UserIdentity,
        workspace_id: str,
        external_api: bool = False,
    ) -> bool:
        if not identity or not workspace_id or not workspace_id.strip():
            return False

        ws = workspace_id.strip()
        if external_api and ws in self.RESERVED_INTERNAL_WORKSPACES:
            return False

        if identity.role == Role.SYSTEM:
            return True

        if identity.role == Role.ADMIN:
            return ws not in self.RESERVED_INTERNAL_WORKSPACES

        metadata = identity.metadata or {}
        allowed = metadata.get("workspaces")
        if allowed is None:
            allowed = metadata.get("allowed_workspaces")
        if not allowed:
            return False

        if isinstance(allowed, str):
            return ws == allowed.strip()
        if isinstance(allowed, (list, tuple, set, frozenset)):
            return ws in allowed
        return False
