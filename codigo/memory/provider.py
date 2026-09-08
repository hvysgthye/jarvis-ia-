from abc import ABC, abstractmethod
from typing import Dict, List, Optional
from .contracts import LifecycleState, MemoryItem, MemoryType

class BaseStorageProvider(ABC):
    @abstractmethod
    def save(self, item: MemoryItem) -> None:
        pass

    @abstractmethod
    def get_by_id(self, workspace_id: str, memory_id: str) -> Optional[MemoryItem]:
        pass

    @abstractmethod
    def list_by_workspace(self, workspace_id: str, memory_types: Optional[List[MemoryType]] = None) -> List[MemoryItem]:
        pass

    @abstractmethod
    def update_lifecycle(self, workspace_id: str, memory_id: str, state: LifecycleState) -> None:
        pass

class InMemoryStorageProvider(BaseStorageProvider):
    def __init__(self):
        self._store: Dict[str, Dict[str, MemoryItem]] = {}

    def _ensure_workspace(self, workspace_id: str):
        if workspace_id not in self._store:
            self._store[workspace_id] = {}

    def save(self, item: MemoryItem) -> None:
        self._ensure_workspace(item.workspace_id)
        self._store[item.workspace_id][item.memory_id] = item

    def get_by_id(self, workspace_id: str, memory_id: str) -> Optional[MemoryItem]:
        if workspace_id in self._store:
            return self._store[workspace_id].get(memory_id)
        return None

    def list_by_workspace(self, workspace_id: str, memory_types: Optional[List[MemoryType]] = None) -> List[MemoryItem]:
        if workspace_id not in self._store:
            return []
        items = list(self._store[workspace_id].values())
        if memory_types:
            items = [item for item in items if item.memory_type in memory_types]
        # Filter out deleted by default when listing
        return [i for i in items if i.lifecycle_state != LifecycleState.DELETED]

    def update_lifecycle(self, workspace_id: str, memory_id: str, state: LifecycleState) -> None:
        item = self.get_by_id(workspace_id, memory_id)
        if item:
            # Create a new instance because it's frozen
            new_item = MemoryItem(
                memory_id=item.memory_id,
                workspace_id=item.workspace_id,
                memory_type=item.memory_type,
                content=item.content,
                lifecycle_state=state,
                tags=item.tags,
                metadata=item.metadata,
                timestamp=item.timestamp
            )
            self._store[workspace_id][memory_id] = new_item
