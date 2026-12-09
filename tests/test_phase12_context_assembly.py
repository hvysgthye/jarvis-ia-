"""
Pruebas de Ensamblaje de Contexto Gobernado en ContextManager (Etapa 12.2-B / ADR-015 / ADR-018).
"""

import pytest

from jarvis.core.context_manager import ContextManager
from jarvis.core.contracts import CoreRequest, IntentType, ParsedIntent
from jarvis.core.exceptions import ContextResolutionException
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.memory.consolidator import MemoryConsolidator
from jarvis.memory.contracts import (
    MemoryGovernanceMeta,
    MemoryItem,
    MemoryProvenance,
    MemoryType,
    PrivacyClassification,
    ValidationStatus,
)
from jarvis.memory.embedding import DeterministicEmbeddingProvider
from jarvis.memory.engine import MemoryEngine
from jarvis.memory.migrations import MemorySchemaMigrator
from jarvis.memory.persistent_vector_provider import PersistentVectorProvider
from jarvis.workspaces import (
    EpistemicStance,
    IdentityContextStore,
    ProjectContext,
    UserCognitiveProfile,
)


def _dummy_intent() -> ParsedIntent:
    return ParsedIntent(
        intent_type=IntentType.QUERY,
        confidence=0.95,
        target_capability="llm",
    )


def _seed_memory(
    engine: MemoryEngine,
    *,
    memory_id: str,
    workspace_id: str,
    user_id: str,
    content: str,
    privacy: PrivacyClassification,
    status: ValidationStatus = ValidationStatus.VERIFIED,
    memory_type: MemoryType = MemoryType.SEMANTIC,
) -> None:
    engine.save_confirmed_item(
        MemoryItem(
            memory_id=memory_id,
            workspace_id=workspace_id,
            memory_type=memory_type,
            content=content,
            tags=(user_id, privacy.value.lower()),
            metadata={
                "user_id": user_id,
                "privacy_classification": privacy.value,
                "validation_status": status.value,
            },
            timestamp=1700000000.0,
        )
    )
    engine.consolidator.register_governance_meta(
        MemoryGovernanceMeta(
            memory_id=memory_id,
            workspace_id=workspace_id,
            user_id=user_id,
            provenance=MemoryProvenance.USER_EXPLICIT,
            privacy_classification=privacy,
            validation_status=status,
            updated_at=1700000000.0,
        )
    )


def test_01_full_context_assembly_with_identity_project_and_governed_memory(tmp_path):
    db_path = str(tmp_path / "ctx_assembly.db")
    ws = "ws_ctx_alpha"
    WorkspaceRegistry.register(ws)

    provider = PersistentVectorProvider(
        embedding_provider=DeterministicEmbeddingProvider(),
        db_path=db_path,
    )
    MemorySchemaMigrator(db_path=db_path).migrate()
    memory_engine = MemoryEngine(provider=provider, consolidator=MemoryConsolidator(db_path=db_path))

    identity_store = IdentityContextStore()
    identity_store.upsert_profile(
        ws,
        "hector",
        UserCognitiveProfile(
            workspace_id=ws,
            user_id="hector",
            display_name="Héctor",
            epistemic_stance=EpistemicStance.CONSTRUCTIVE_CHALLENGER,
            core_values=("soberanía local-first",),
        ),
    )
    identity_store.register_project_context(
        ws,
        "hector",
        ProjectContext(
            project_id="proj_jarvis_12",
            workspace_id=ws,
            user_id="hector",
            name="JARVIS Fase 12",
            mission_summary="Evolución cognitiva soberana",
            current_phase="12.2-B",
            key_invariants=("ADR-018", "DAG 0 ciclos"),
        ),
        set_active=True,
    )

    try:
        _seed_memory(
            memory_engine,
            memory_id="mem_hector_private",
            workspace_id=ws,
            user_id="hector",
            content="Arquitectura cognitiva soberana clave local hector",
            privacy=PrivacyClassification.PRIVATE,
        )
        _seed_memory(
            memory_engine,
            memory_id="mem_hector_local_only",
            workspace_id=ws,
            user_id="hector",
            content="Secreto localonly arquitectura cognitiva soberana solo disco",
            privacy=PrivacyClassification.LOCAL_ONLY,
        )
        _seed_memory(
            memory_engine,
            memory_id="mem_shared_ws",
            workspace_id=ws,
            user_id="bob",
            content="Manual compartido arquitectura cognitiva soberana equipo",
            privacy=PrivacyClassification.WORKSPACE,
        )
        _seed_memory(
            memory_engine,
            memory_id="mem_bob_private",
            workspace_id=ws,
            user_id="bob",
            content="Diario privado bob arquitectura cognitiva soberana confidencial",
            privacy=PrivacyClassification.PRIVATE,
        )

        ctx_mgr = ContextManager(identity_store=identity_store, memory_engine=memory_engine)
        req = CoreRequest(
            request_id="req_001",
            workspace_id=ws,
            user_id="hector",
            message="arquitectura cognitiva soberana",
        )
        ctx = ctx_mgr.resolve_context(req, _dummy_intent())

        assert ctx.workspace_id == ws
        assert ctx.user_id == "hector"
        assert ctx.identity_envelope is not None
        assert ctx.identity_envelope.active_project.project_id == "proj_jarvis_12"
        assert ctx.session_metadata["epistemic_stance"] == "constructive_challenger"
        assert ctx.session_metadata["active_project_id"] == "proj_jarvis_12"
        assert ctx.privacy_scope == "LOCAL_ONLY"

        # Incluye memoria privada de hector, LOCAL_ONLY de hector y compartida WORKSPACE, pero NUNCA privada de bob
        assert "mem_hector_private" in ctx.governed_memory_ids
        assert "mem_hector_local_only" in ctx.governed_memory_ids
        assert "mem_shared_ws" in ctx.governed_memory_ids
        assert "mem_bob_private" not in ctx.governed_memory_ids

        joined = "\n".join(ctx.active_memory_snippets)
        assert "<identity_context>" in joined
        assert "JARVIS Fase 12" in joined
        assert "Diario privado bob" not in joined

        # Verificar que with_metadata preserva los campos nuevos de Fase 12
        updated = ctx.with_metadata(extra_flag=True)
        assert updated.identity_envelope == ctx.identity_envelope
        assert updated.governed_memory_ids == ctx.governed_memory_ids
        assert updated.privacy_scope == ctx.privacy_scope
        assert updated.session_metadata["extra_flag"] is True
    finally:
        memory_engine.close()


def test_02_privacy_filtering_and_cross_workspace_user_isolation(tmp_path):
    db_path = str(tmp_path / "ctx_privacy.db")
    ws_a = "ws_iso_a"
    ws_b = "ws_iso_b"
    WorkspaceRegistry.register(ws_a)
    WorkspaceRegistry.register(ws_b)

    provider = PersistentVectorProvider(
        embedding_provider=DeterministicEmbeddingProvider(),
        db_path=db_path,
    )
    MemorySchemaMigrator(db_path=db_path).migrate()
    memory_engine = MemoryEngine(provider=provider, consolidator=MemoryConsolidator(db_path=db_path))

    identity_store = IdentityContextStore()
    identity_store.upsert_profile(
        ws_a,
        "alice",
        UserCognitiveProfile(workspace_id=ws_a, user_id="alice", display_name="Alice"),
    )
    identity_store.upsert_profile(
        ws_b,
        "alice",
        UserCognitiveProfile(workspace_id=ws_b, user_id="alice", display_name="Alice WS-B"),
    )

    try:
        _seed_memory(
            memory_engine,
            memory_id="m_local",
            workspace_id=ws_a,
            user_id="alice",
            content="Token satelite confidencial localonly",
            privacy=PrivacyClassification.LOCAL_ONLY,
        )
        _seed_memory(
            memory_engine,
            memory_id="m_priv",
            workspace_id=ws_a,
            user_id="alice",
            content="Nota satelite privada alice",
            privacy=PrivacyClassification.PRIVATE,
        )
        _seed_memory(
            memory_id="m_ws",
            engine=memory_engine,
            workspace_id=ws_a,
            user_id="alice",
            content="Guia satelite compartida workspace",
            privacy=PrivacyClassification.WORKSPACE,
        )
        _seed_memory(
            memory_engine,
            memory_id="m_other_ws",
            workspace_id=ws_b,
            user_id="alice",
            content="Guia satelite exclusiva workspace beta",
            privacy=PrivacyClassification.WORKSPACE,
        )

        ctx_mgr = ContextManager(identity_store=identity_store, memory_engine=memory_engine)

        # 1. remote_llm=True excluye automáticamente LOCAL_ONLY
        req_remote = CoreRequest(
            request_id="req_remote",
            workspace_id=ws_a,
            user_id="alice",
            message="satelite",
            metadata={"remote_llm": True},
        )
        ctx_remote = ctx_mgr.resolve_context(req_remote, _dummy_intent())
        assert ctx_remote.privacy_scope == "PRIVATE"
        assert "m_local" not in ctx_remote.governed_memory_ids
        assert "m_priv" in ctx_remote.governed_memory_ids
        assert "m_ws" in ctx_remote.governed_memory_ids
        assert "m_other_ws" not in ctx_remote.governed_memory_ids

        # 2. Restricción explícita a WORKSPACE excluye tanto LOCAL_ONLY como PRIVATE
        req_ws_only = CoreRequest(
            request_id="req_ws_only",
            workspace_id=ws_a,
            user_id="alice",
            message="satelite",
            metadata={"allowed_privacy": ["WORKSPACE"]},
        )
        ctx_ws_only = ctx_mgr.resolve_context(req_ws_only, _dummy_intent())
        assert ctx_ws_only.privacy_scope == "WORKSPACE"
        assert ctx_ws_only.governed_memory_ids == ("m_ws",)

        # 3. Otro workspace (ws_b) solo ve memoria e identidad de ws_b
        req_ws_b = CoreRequest(
            request_id="req_ws_b",
            workspace_id=ws_b,
            user_id="alice",
            message="satelite",
        )
        ctx_b = ctx_mgr.resolve_context(req_ws_b, _dummy_intent())
        assert ctx_b.identity_envelope.profile.display_name == "Alice WS-B"
        assert ctx_b.governed_memory_ids == ("m_other_ws",)
    finally:
        memory_engine.close()


def test_03_fail_closed_invalid_identifiers_and_legacy_compatibility():
    ctx_mgr = ContextManager()

    # Legacy compatibility sin identity_store ni memory_engine
    req_legacy = CoreRequest(
        request_id="req_legacy",
        workspace_id="ws_legacy",
        message="hola jarvis",
    )
    ctx = ctx_mgr.resolve_context(req_legacy, _dummy_intent())
    assert ctx.workspace_id == "ws_legacy"
    assert ctx.user_id == "default_user"
    assert ctx.identity_envelope is None
    assert ctx.governed_memory_ids == ()
    assert "Active Workspace: ws_legacy" in ctx.active_memory_snippets

    # Fail-closed ante workspace_id / user_id inválidos o con caracteres de control
    invalid_requests = [
        CoreRequest(request_id="r1", workspace_id="", user_id="u1", message="hi"),
        CoreRequest(request_id="r2", workspace_id="   ", user_id="u1", message="hi"),
        CoreRequest(request_id="r3", workspace_id="ws_ok", user_id="", message="hi"),
        CoreRequest(request_id="r4", workspace_id="ws_ok", user_id="   ", message="hi"),
        CoreRequest(request_id="r5", workspace_id="ws_ok", user_id=None, message="hi"),  # type: ignore[arg-type]
        CoreRequest(request_id="r6", workspace_id="ws\ninjected", user_id="u1", message="hi"),
        CoreRequest(request_id="r7", workspace_id="ws_ok", user_id="u1\r\ninjected", message="hi"),
    ]
    for bad_req in invalid_requests:
        with pytest.raises(ContextResolutionException):
            ctx_mgr.resolve_context(bad_req, _dummy_intent())
