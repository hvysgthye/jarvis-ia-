import uuid
from .contracts import MemoryQuery, MemoryQueryResult
from .provider import BaseStorageProvider


class ContextRetriever:
    def __init__(self, provider: BaseStorageProvider):
        self._provider = provider

    def retrieve(self, query: MemoryQuery) -> MemoryQueryResult:
        from .vector_provider import VectorStorageProvider

        if isinstance(self._provider, VectorStorageProvider) and query.query_text:
            if hasattr(self._provider, "search_hybrid"):
                items = self._provider.search_hybrid(
                    workspace_id=query.workspace_id,
                    query_text=query.query_text,
                    limit=query.limit,
                    threshold=0.001,
                    memory_types=query.memory_types,
                )
            else:
                items = self._provider.search_similar(
                    workspace_id=query.workspace_id,
                    query_text=query.query_text,
                    limit=query.limit,
                    threshold=0.001,
                    memory_types=query.memory_types,
                )

            if query.tags:
                items = [item for item in items if any(t in item.tags for t in query.tags)]

            return MemoryQueryResult(
                query_id=f"qry_{uuid.uuid4().hex[:8]}",
                items=tuple(items[:query.limit]),
            )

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
            items=limited,
        )
