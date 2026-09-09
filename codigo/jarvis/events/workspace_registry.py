class WorkspaceRegistry:
    """Registro estricto de workspaces autorizados."""
    
    _authorized_workspaces = {"system"}
    
    @classmethod
    def register(cls, workspace_id: str) -> None:
        cls._authorized_workspaces.add(workspace_id)
        
    @classmethod
    def is_authorized(cls, workspace_id: str) -> bool:
        return workspace_id in cls._authorized_workspaces
    
    @classmethod
    def clear(cls) -> None:
        cls._authorized_workspaces = {"system"}
