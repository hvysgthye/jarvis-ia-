import uuid
from typing import List
from .contracts import MemoryQuery, MemoryQueryResult, MemoryItem
from .provider import BaseStorageProvider

class ContextRetriever:
    def __init__(self, provider: BaseStorageProvider):
        self._provider = provider

    def retrieve(self, query: MemoryQuery) -> MemoryQueryResult:
        from .vector_provider import VectorStorageProvider
        
        # Si el provider soporta busqueda semantica, la usamos
        if isinstance(self._provider, VectorStorageProvider) and query.query_text:
            # Default threshold if not specified could be extracted from query metadata if we add it,
            # but for now we hardcode a low threshold or 0 to match old behavior
            items = self._provider.search_similar(
                workspace_id=query.workspace_id,
                query_text=query.query_text,
                limit=query.limit,
                threshold=0.001, # Threshold muy basico para evitar ruido absoluto
                memory_types=query.memory_types
            )
            
            # Filtro adicional de tags
            if query.tags:
                items = [item for item in items if any(t in item.tags for t in query.tags)]
                
            return MemoryQueryResult(
                query_id=f"qry_{uuid.uuid4().hex[:8]}",
                items=tuple(items[:query.limit])
            )
            
        # Fallback a busqueda literal si no hay query_text o el provider es legacy
        items = self._provider.list_by_workspace(query.workspace_id, query.memory_types)
        
        relevant_items = []
        for item in items:
            if not query.query_text or any(word.lower() in item.content.lower() for word in query.query_text.split()):
                if not query.tags or any(t in item.tags for t in query.tags):
                    relevant_items.append(item)
                    
        relevant_items.sort(key=lambda x: x.timestamp, reverse=True)
        limited = tuple(relevant_items[:query.limit])
        
        return MemoryQueryResult(
            query_id=f"qry_{uuid.uuid4().hex[:8]}",
            items=limited
        )