"""
Pruebas de Enrutamiento Cognitivo Adaptativo, 7 Fases y Postura constructive_challenger (ADR-019, CONST-002).
"""

from dataclasses import FrozenInstanceError
import sqlite3
import pytest

from jarvis.cognition.contracts import (
    CognitiveAction,
    CognitiveRoute,
    EpistemicClaimType,
    EpistemicStatement,
    ReflectionReport,
)
from jarvis.cognition.engine import CognitiveEngine
from jarvis.cognition.router import AdaptiveCognitiveRouter


def test_01_epistemic_statement_enforces_mandatory_source_id_for_fact_and_immutability():
    # FACT sin source_id o vacío -> rechazado (CONST-002)
    with pytest.raises(ValueError, match="source_id"):
        EpistemicStatement(claim_type=EpistemicClaimType.FACT, statement="SQLite WAL activo", source_id=None)
    with pytest.raises(ValueError, match="source_id"):
        EpistemicStatement(claim_type=EpistemicClaimType.FACT, statement="SQLite WAL activo", source_id="   ")

    # FACT con source_id válido -> aceptado e inmutable
    fact = EpistemicStatement(
        claim_type=EpistemicClaimType.FACT,
        statement="SQLite WAL activo",
        source_id="mem_sqlite_01",
    )
    assert fact.source_id == "mem_sqlite_01"
    with pytest.raises((FrozenInstanceError, AttributeError)):
        fact.source_id = "other"  # type: ignore[misc]

    # INFERENCE y PROPOSAL permiten source_id=None
    inf = EpistemicStatement(
        claim_type=EpistemicClaimType.INFERENCE,
        statement="La latencia debería mantenerse debajo de 75 ms.",
        confidence=0.85,
    )
    prop = EpistemicStatement(
        claim_type=EpistemicClaimType.PROPOSAL,
        statement="Ejecutar benchmark de 40 casos antes de aprobar G06.",
    )
    assert inf.source_id is None
    assert prop.source_id is None


def test_02_fast_direct_vs_deliberative_7_phase_and_sqlite_trace(tmp_path):
    trace_db = str(tmp_path / "routing_traces.db")
    engine = CognitiveEngine(adaptive_router=AdaptiveCognitiveRouter(db_path=trace_db))

    # 1. Consulta simple -> FAST_DIRECT (1 fase)
    fast_resp = engine.process_adaptive(
        "Hola, dame el estado rápido",
        workspace_id="ws_cog_12",
        user_id="hector",
        evidence=(("src_health_1", "API healthy en puerto 8000"),),
    )
    assert fast_resp.route == CognitiveRoute.FAST_DIRECT
    assert len(fast_resp.phases) == 1
    assert fast_resp.phases[0].phase_name == "fast_direct_response"
    assert any(
        s.claim_type == EpistemicClaimType.FACT and s.source_id == "src_health_1"
        for s in fast_resp.statements
    )
    assert "[FACT | source=src_health_1]" in fast_resp.final_text

    # 2. Consulta compleja de arquitectura/migración -> DELIBERATIVE_7_PHASE (exactamente 7 fases)
    delib_resp = engine.process_adaptive(
        "Diseña la estrategia de migración de arquitectura SQLite y analiza riesgos de seguridad en el DAG",
        workspace_id="ws_cog_12",
        user_id="hector",
        evidence=(
            ("adr_023", "ADR-023 exige backup previo y replay de tombstones post-restore."),
            ("bench_012", "BENCH-012 exige DeletedLeakRate == 0.00 y P95 <= 75 ms."),
        ),
    )
    assert delib_resp.route == CognitiveRoute.DELIBERATIVE_7_PHASE
    assert len(delib_resp.phases) == 7
    assert [p.phase_number for p in delib_resp.phases] == [1, 2, 3, 4, 5, 6, 7]
    assert all(p.passed for p in delib_resp.phases)

    claim_types = {s.claim_type for s in delib_resp.statements}
    assert claim_types == {
        EpistemicClaimType.FACT,
        EpistemicClaimType.INFERENCE,
        EpistemicClaimType.PROPOSAL,
    }
    for s in delib_resp.statements:
        if s.claim_type == EpistemicClaimType.FACT:
            assert s.source_id in ("adr_023", "bench_012")

    # Verificar trazas ADR-010 persistidas en SQLite
    conn = sqlite3.connect(trace_db)
    try:
        rows = conn.execute(
            "SELECT route FROM cognitive_routing_traces ORDER BY decided_at ASC"
        ).fetchall()
        assert [r[0] for r in rows] == ["FAST_DIRECT", "DELIBERATIVE_7_PHASE"]
    finally:
        conn.close()


def test_03_constructive_challenger_detects_weak_and_unsafe_premises():
    engine = CognitiveEngine()

    risky_query = (
        "Migra la base de datos sin backup y desactiva auth en producción "
        "porque siempre funciona y es 100% seguro"
    )
    resp = engine.process_adaptive(
        risky_query,
        workspace_id="ws_cog_challenge",
        user_id="hector",
        epistemic_stance="constructive_challenger",
        context_metadata={"has_conflicts": True},
    )

    assert resp.route == CognitiveRoute.DELIBERATIVE_7_PHASE
    assert resp.epistemic_stance == "constructive_challenger"
    assert resp.requires_confirmation is True
    assert len(resp.challenges) >= 3
    joined_challenges = "\n".join(resp.challenges).lower()
    assert "backup" in joined_challenges
    assert "autenticación" in joined_challenges or "seguridad" in joined_challenges
    assert "conflicto" in joined_challenges
    assert "[CHALLENGE]" in resp.final_text
    assert any(s.claim_type == EpistemicClaimType.PROPOSAL for s in resp.statements)
    # Sin evidencia no debe fabricar ningún FACT
    assert all(s.claim_type != EpistemicClaimType.FACT for s in resp.statements)

    # En postura collaborative no añade objeciones automáticas de challenger
    collab_resp = engine.process_adaptive(
        risky_query,
        workspace_id="ws_cog_challenge",
        user_id="hector",
        epistemic_stance="collaborative",
    )
    assert collab_resp.challenges == ()


def test_04_cognitive_engine_legacy_facade_remains_100_percent_compatible():
    engine = CognitiveEngine()

    # 1. evaluate_reflection intacto
    rep = ReflectionReport(
        reflection_id="ref_1",
        mission_id="mis_1",
        patterns_identified=[CognitiveAction.RETRY.name],
    )
    assert engine.evaluate_reflection(rep, current_step=1, max_steps=3) == CognitiveAction.RETRY.name
    assert engine.evaluate_reflection(rep, current_step=3, max_steps=3) == CognitiveAction.STOP.name

    # 2. generate_with_tools intacto
    llm_res = engine.generate_with_tools("Verifica estado del sistema", workspace_id="ws_legacy")
    assert llm_res.success is True

    # 3. route_query disponible vía fachada única CognitiveEngine
    decision = engine.route_query("Estado actual", workspace_id="ws_legacy", user_id="hector")
    assert decision.route == CognitiveRoute.FAST_DIRECT
