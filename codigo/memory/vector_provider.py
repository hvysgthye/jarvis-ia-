from typing import Dict, List, Optional, Tuple
from .contracts import LifecycleState, MemoryItem, MemoryType
from .provider import BaseStorageProvider
from .embedding import EmbeddingProvider

class VectorStorageProvider(BaseStorageProvider):
    """
    Proveedor de almacenamiento que soporta recuperacion semantica,
    respetando el aislamiento estricto por workspace (F7-E, F7-F).
    """
    def __init__(self, embedding_provider: EmbeddingProvider):
        self._embedding_provider = embedding_provider
        # workspace_id -> { memory_id -> (MemoryItem, embedding) }
        self._store: Dict[str, Dict[str, Tuple[MemoryItem, List[float]]]] = {}

    def _ensure_workspace(self, workspace_id: str):
        if workspace_id not in self._store:
            self._store[workspace_id] = {}

    def save(self, item: MemoryItem) -> None:
        self._ensure_workspace(item.workspace_id)
        # Obtenemos embedding del contenido
        emb = self._embedding_provider.get_embedding(item.content)
        self._store[item.workspace_id][item.memory_id] = (item, emb)

    def get_by_id(self, workspace_id: str, memory_id: str) -> Optional[MemoryItem]:
        if workspace_id in self._store and memory_id in self._store[workspace_id]:
            return self._store[workspace_id][memory_id][0]
        return None

    def list_by_workspace(self, workspace_id: str, memory_types: Optional[List[MemoryType]] = None) -> List[MemoryItem]:
        if workspace_id not in self._store:
            return []
        items = [tup[0] for tup in self._store[workspace_id].values()]
        if memory_types:
            items = [item for item in items if item.memory_type in memory_types]
        return [i for i in items if i.lifecycle_state != LifecycleState.DELETED]

    def update_lifecycle(self, workspace_id: str, memory_id: str, state: LifecycleState) -> None:
        if workspace_id in self._store and memory_id in self._store[workspace_id]:
            item, emb = self._store[workspace_id][memory_id]
            # Replace frozen item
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
            self._store[workspace_id][memory_id] = (new_item, emb)

    def search_similar(
        self, 
        workspace_id: str, 
        query_text: str, 
        limit: int = 5, 
        threshold: float = 0.0,
        memory_types: Optional[List[MemoryType]] = None
    ) -> List[MemoryItem]:
        """
        Recuperacion semantica ESTRICTAMENTE AISLADA al workspace_id.
        """
        # Isolation barrer at storage level (F7-F)
        if workspace_id not in self._store:
            return []
            
        query_emb = self._embedding_provider.get_embedding(query_text)
        
        results = []
        for mem_id, (item, item_emb) in self._store[workspace_id].items():
            if item.lifecycle_state == LifecycleState.DELETED:
                continue
            if memory_types and item.memory_type not in memory_types:
                continue
                
            similarity = self._cosine_similarity(query_emb, item_emb)
            if similarity >= threshold:
                results.append((similarity, item))
                
        # Sort by similarity desc, then timestamp desc
        results.sort(key=lambda x: (x[0], x[1].timestamp), reverse=True)
        
        return [res[1] for res in results[:limit]]

    def _cosine_similarity(self, v1: List[float], v2: List[float]) -> float:
        import math
        dot = sum(a * b for a, b in zip(v1, v2))
        norm_a = math.sqrt(sum(a * a for a in v1))
        norm_b = math.sqrt(sum(b * b for b in v2))
        if norm_a == 0 or norm_b == 0:
            return 0.0
        return dot / (norm_a * norm_b)