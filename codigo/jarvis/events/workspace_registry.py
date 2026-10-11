class WorkspaceRegistry:
    """Registro estricto de workspaces autorizados."""

    _authorized_workspaces = {"system"}

    @classmethod
    def register(cls, workspace_id: str) -> None:
        cls._authorized_workspaces.add(workspace_id)

    @classmethod
    def unregister(cls, workspace_id: str) -> None:
        """Elimina un workspace del registro.

        Invariantes:
        - 'system' no puede desregistrarse; la llamada es no-op silencioso.
        - Si el workspace no existe, la llamada es no-op (idempotente).
        """
        if workspace_id == "system":
            return
        cls._authorized_workspaces.discard(workspace_id)

    @classmethod
    def is_authorized(cls, workspace_id: str) -> bool:
        return workspace_id in cls._authorized_workspaces

    @classmethod
    def clear(cls) -> None:
        cls._authorized_workspaces = {"system"}
