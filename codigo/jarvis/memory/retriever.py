import sqlite3
from typing import Dict, List, Optional, Tuple
import uuid

from .consolidator import MemoryConsolidator
from .contracts import (
    MemoryItem,
    MemoryQuery,
    MemoryQueryResult,
    PrivacyClassification,
    ValidationStatus,
)
from .provider import BaseStorageProvider


class ContextRetriever:
    def __init__(
        self,
        provider: BaseStorageProvider,
        consolidator: Optional[MemoryConsolidator] = None,
    ):
        self._provider = provider
        self._consolidator = consolidator

    def _load_sql_governance_map(
        self, workspace_id: str, memory_ids: List[str]
    ) -> Dict[str, Tuple[Optional[str], Optional[PrivacyClassification], Optional[ValidationStatus]]]:
        if not memory_ids:
            return {}
        db_path = getattr(self._provider, "db_path", None)
        if not db_path:
            return {}

        lock = getattr(self._provider, "_lock", None)
        get_conn = getattr(self._provider, "_get_conn", None)
        rows = []
        try:
            if lock is not None and callable(get_conn):
                with lock:
                    conn = get_conn()
                    has_table = conn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'memory_record_keys'"
                    ).fetchone()
                    if not has_table:
                        return {}
                    placeholders = ",".join("?" for _ in memory_ids)
                    rows = conn.execute(
                        f"""
                        SELECT memory_id, user_id, privacy_classification, validation_status
                        FROM memory_record_keys
                        WHERE workspace_id = ? AND memory_id IN ({placeholders})
                        """,
                        (workspace_id, *memory_ids),
                    ).fetchall()
            else:
                from .sqlite_utils import open_sqlite

                conn = open_sqlite(db_path, timeout=15.0)
                try:
                    has_table = conn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'memory_record_keys'"
                    ).fetchone()
                    if not has_table:
                        return {}
                    placeholders = ",".join("?" for _ in memory_ids)
                    rows = conn.execute(
                        f"""
                        SELECT memory_id, user_id, privacy_classification, validation_status
                        FROM memory_record_keys
                        WHERE workspace_id = ? AND memory_id IN ({placeholders})
                        """,
                        (workspace_id, *memory_ids),
                    ).fetchall()
                finally:
                    conn.close()
        except sqlite3.Error:
            return {}

        gov_map: Dict[
            str, Tuple[Optional[str], Optional[PrivacyClassification], Optional[ValidationStatus]]
        ] = {}
        for mem_id, uid, priv_raw, status_raw in rows:
            priv_val: Optional[PrivacyClassification] = None
            status_val: Optional[ValidationStatus] = None
            try:
                if priv_raw:
                    priv_val = PrivacyClassification(str(priv_raw))
            except ValueError:
                priv_val = None
            try:
                if status_raw:
                    status_val = ValidationStatus(str(status_raw))
            except ValueError:
                status_val = None
            gov_map[str(mem_id)] = (str(uid) if uid else None, priv_val, status_val)
        return gov_map

    def _resolve_item_governance(
        self,
        item: MemoryItem,
        sql_map: Dict[
            str, Tuple[Optional[str], Optional[PrivacyClassification], Optional[ValidationStatus]]
        ],
    ) -> Tuple[Optional[str], PrivacyClassification, ValidationStatus]:
        if self._consolidator is not None:
            meta = self._consolidator.get_governance_meta(item.workspace_id, item.memory_id)
            if meta is not None:
                return meta.user_id, meta.privacy_classification, meta.validation_status

        if item.memory_id in sql_map:
            uid, priv, status = sql_map[item.memory_id]
            return (
                uid,
                priv or PrivacyClassification.PRIVATE,
                status or ValidationStatus.PROVISIONAL,
            )

        raw_uid = item.metadata.get("user_id") if item.metadata else None
        raw_priv = item.metadata.get("privacy_classification") if item.metadata else None
        raw_status = item.metadata.get("validation_status") if item.metadata else None

        priv_val = PrivacyClassification.PRIVATE
        if isinstance(raw_priv, PrivacyClassification):
            priv_val = raw_priv
        elif isinstance(raw_priv, str):
            try:
                priv_val = PrivacyClassification(raw_priv)
            except ValueError:
                priv_val = PrivacyClassification.PRIVATE

        status_val = ValidationStatus.PROVISIONAL
        if isinstance(raw_status, ValidationStatus):
            status_val = raw_status
        elif isinstance(raw_status, str):
            try:
                status_val = ValidationStatus(raw_status)
            except ValueError:
                status_val = ValidationStatus.PROVISIONAL

        return (str(raw_uid) if raw_uid is not None else None), priv_val, status_val

    def _apply_governance_filters(
        self,
        items: List[MemoryItem],
        *,
        workspace_id: str,
        user_id: Optional[str],
        allowed_privacy: Optional[Tuple[PrivacyClassification, ...]],
        exclude_statuses: Tuple[ValidationStatus, ...],
        include_local_only: bool,
    ) -> List[MemoryItem]:
        if not items:
            return []
        sql_map = self._load_sql_governance_map(workspace_id, [it.memory_id for it in items])
        filtered: List[MemoryItem] = []
        for item in items:
            item_uid, item_privacy, item_status = self._resolve_item_governance(item, sql_map)

            if not include_local_only and item_privacy == PrivacyClassification.LOCAL_ONLY:
                continue
            if allowed_privacy is not None and item_privacy not in allowed_privacy:
                continue
            if exclude_statuses and item_status in exclude_statuses:
                continue
            if user_id is not None and item_privacy != PrivacyClassification.WORKSPACE:
                effective_owner = item_uid if item_uid is not None else "default_user"
                if effective_owner != user_id:
                    continue

            filtered.append(item)
        return filtered

    def retrieve(
        self,
        query: MemoryQuery,
        *,
        user_id: Optional[str] = None,
        allowed_privacy: Optional[Tuple[PrivacyClassification, ...]] = None,
        exclude_statuses: Optional[Tuple[ValidationStatus, ...]] = None,
        include_local_only: Optional[bool] = None,
    ) -> MemoryQueryResult:
        from .vector_provider import VectorStorageProvider

        eff_user_id = user_id if user_id is not None else query.user_id
        eff_allowed_privacy = (
            allowed_privacy if allowed_privacy is not None else query.allowed_privacy
        )
        eff_exclude_statuses = (
            exclude_statuses if exclude_statuses is not None else query.exclude_statuses
        )
        eff_include_local_only = (
            include_local_only if include_local_only is not None else query.include_local_only
        )

        if isinstance(self._provider, VectorStorageProvider) and query.query_text:
            fetch_limit = max(query.limit * 5, 40)
            if hasattr(self._provider, "search_hybrid"):
                items = self._provider.search_hybrid(
                    workspace_id=query.workspace_id,
                    query_text=query.query_text,
                    limit=fetch_limit,
                    threshold=0.001,
                    memory_types=query.memory_types,
                )
            else:
                items = self._provider.search_similar(
                    workspace_id=query.workspace_id,
                    query_text=query.query_text,
                    limit=fetch_limit,
                    threshold=0.001,
                    memory_types=query.memory_types,
                )

            if query.tags:
                items = [item for item in items if any(t in item.tags for t in query.tags)]

            items = self._apply_governance_filters(
                items,
                workspace_id=query.workspace_id,
                user_id=eff_user_id,
                allowed_privacy=eff_allowed_privacy,
                exclude_statuses=eff_exclude_statuses,
                include_local_only=eff_include_local_only,
            )

            return MemoryQueryResult(
                query_id=f"qry_{uuid.uuid4().hex}",
                items=tuple(items[: query.limit]),
            )

        items = self._provider.list_by_workspace(query.workspace_id, query.memory_types)

        relevant_items = []
        for item in items:
            if not query.query_text or any(
                word.lower() in item.content.lower() for word in query.query_text.split()
            ):
                if not query.tags or any(t in item.tags for t in query.tags):
                    relevant_items.append(item)

        relevant_items = self._apply_governance_filters(
            relevant_items,
            workspace_id=query.workspace_id,
            user_id=eff_user_id,
            allowed_privacy=eff_allowed_privacy,
            exclude_statuses=eff_exclude_statuses,
            include_local_only=eff_include_local_only,
        )

        relevant_items.sort(key=lambda x: x.timestamp, reverse=True)
        limited = tuple(relevant_items[: query.limit])

        return MemoryQueryResult(
            query_id=f"qry_{uuid.uuid4().hex}",
            items=limited,
        )
