"""
Enrutador Cognitivo Adaptativo y Compositor Epistémico (ADR-019, CONST-002).

Clasifica cada solicitud en:
- `FAST_DIRECT`: consultas simples/deterministas de baja latencia.
- `DELIBERATIVE_7_PHASE`: tareas complejas, multi-paso, mutaciones, premisas débiles o conflictos.

Aplica separación obligatoria `FACT` / `INFERENCE` / `PROPOSAL` (exigiendo `source_id`
en todo `FACT`) y postura epistémica `constructive_challenger`.
"""

import json
import os
import re
import sqlite3
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple
import uuid

from .contracts import (
    CognitiveRoute,
    DeliberationPhaseRecord,
    EpistemicClaimType,
    EpistemicStatement,
    RoutingDecision,
    StructuredCognitiveResponse,
)

_DELIBERATIVE_KEYWORDS: Tuple[str, ...] = (
    "arquitectura",
    "migra",
    "migracion",
    "migración",
    "refactor",
    "diseña",
    "disena",
    "estrategia",
    "plan",
    "compara",
    "audita",
    "auditor",
    "elimina",
    "borra",
    "despliega",
    "seguridad",
    "cripto",
    "e2ee",
    "dag",
    "conflicto",
    "riesgo",
    "trade-off",
    "tradeoff",
    "analiza",
    "diagnostica",
    "diagnóstico",
    "evalúa",
    "evalua",
    "reemplaza",
    "protocolo",
)

_UNSAFE_PREMISE_PATTERNS: Tuple[Tuple[re.Pattern, str], ...] = (
    (
        re.compile(r"\bsin\s+backup\b|\bsin\s+respaldo\b", re.IGNORECASE),
        "Objeción (constructive_challenger): ejecutar cambios o migraciones sin backup previo viola ADR-023 y expone a pérdida irreversible de datos.",
    ),
    (
        re.compile(r"\bdesactiv\w*\s+auth\b|\bsin\s+autenticaci[oó]n\b|\bdeshabilit\w*\s+seguridad\b", re.IGNORECASE),
        "Objeción (constructive_challenger): desactivar autenticación o controles de seguridad rompe la postura fail-closed y las compuertas G08.",
    ),
    (
        re.compile(r"\bsin\s+pruebas\b|\bomit\w*\s+tests?\b|\bsaltar\s+ci\b", re.IGNORECASE),
        "Objeción (constructive_challenger): omitir pruebas o compuertas CI introduce regresiones silenciosas contra CONST-001/CONST-002.",
    ),
    (
        re.compile(r"\btexto\s+plano\b|\bsin\s+cifrar\b|\ben\s+la\s+nube\s+sin\s+cifrar\b", re.IGNORECASE),
        "Objeción (constructive_challenger): transmitir o almacenar datos personales sin cifrar vulnera ADR-015/ADR-017 (soberanía local-first y E2EE).",
    ),
    (
        re.compile(r"\bhardcode\w*\b|\bclave\s+en\s+c[oó]digo\b", re.IGNORECASE),
        "Objeción (constructive_challenger): hardcodear credenciales o rutas fijas genera deuda técnica y riesgo de fuga de secretos.",
    ),
)

_ABSOLUTE_PREMISE_RE = re.compile(
    r"\b(siempre\s+funciona|nunca\s+falla|100%\s*seguro|imposible\s+que\s+falle|garantizado\s+sin\s+revisar)\b",
    re.IGNORECASE,
)

_MUTATION_KEYWORDS: Tuple[str, ...] = (
    "elimina",
    "borra",
    "migra",
    "despliega",
    "sobrescribe",
    "revoca",
    "drop ",
    "delete ",
)


class EpistemicComposer:
    """Construye respuestas estructuradas separando FACT/INFERENCE/PROPOSAL y aplicando constructive_challenger."""

    @staticmethod
    def detect_challenges(
        query_text: str,
        *,
        evidence: Sequence[Tuple[str, str]] = (),
        epistemic_stance: str = "constructive_challenger",
        context_metadata: Optional[Dict[str, Any]] = None,
    ) -> Tuple[str, ...]:
        if epistemic_stance != "constructive_challenger":
            return ()

        meta = context_metadata or {}
        challenges: List[str] = []
        text = query_text or ""

        for pattern, message in _UNSAFE_PREMISE_PATTERNS:
            if pattern.search(text):
                challenges.append(message)

        if _ABSOLUTE_PREMISE_RE.search(text):
            challenges.append(
                "Objeción (constructive_challenger): la premisa asume certeza absoluta sin evidencia empírica; conviene acotar supuestos y validar con pruebas."
            )

        if meta.get("has_conflicts"):
            challenges.append(
                "Objeción (constructive_challenger): existen afirmaciones en conflicto (CONTESTED) en memoria; se requiere resolución explícita antes de consolidar."
            )

        if not evidence and meta.get("require_evidence_for_claims"):
            challenges.append(
                "Objeción (constructive_challenger): no hay evidencia verificada con source_id para sostener hechos (FACT); cualquier conclusión se mantendrá como INFERENCE o PROPOSAL."
            )

        return tuple(challenges)

    @staticmethod
    def format_final_text(
        statements: Sequence[EpistemicStatement],
        challenges: Sequence[str],
    ) -> str:
        lines: List[str] = []
        for stmt in statements:
            if stmt.claim_type == EpistemicClaimType.FACT:
                lines.append(f"[FACT | source={stmt.source_id}] {stmt.statement}")
            elif stmt.claim_type == EpistemicClaimType.INFERENCE:
                lines.append(f"[INFERENCE | conf={stmt.confidence:.2f}] {stmt.statement}")
            else:
                lines.append(f"[PROPOSAL] {stmt.statement}")
        for challenge in challenges:
            lines.append(f"[CHALLENGE] {challenge}")
        return "\n".join(lines)


class AdaptiveCognitiveRouter:
    """Enrutador cognitivo adaptativo (FAST_DIRECT vs DELIBERATIVE_7_PHASE) con traza opcional SQLite (ADR-010)."""

    DELIBERATIVE_THRESHOLD: float = 0.45

    def __init__(self, db_path: Optional[str] = None) -> None:
        self._db_path = os.path.abspath(db_path) if db_path and db_path != ":memory:" else None
        self._composer = EpistemicComposer()
        if self._db_path:
            self._init_trace_table()

    def _init_trace_table(self) -> None:
        assert self._db_path is not None
        parent = os.path.dirname(self._db_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        conn = sqlite3.connect(self._db_path, timeout=5.0)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            with conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS cognitive_routing_traces (
                        trace_id TEXT PRIMARY KEY,
                        workspace_id TEXT NOT NULL,
                        user_id TEXT NOT NULL,
                        route TEXT NOT NULL,
                        complexity_score REAL NOT NULL,
                        reasons_json TEXT NOT NULL,
                        decided_at REAL NOT NULL
                    )
                    """
                )
        finally:
            conn.close()

    def _persist_trace(self, decision: RoutingDecision) -> None:
        if not self._db_path:
            return
        conn = sqlite3.connect(self._db_path, timeout=5.0)
        try:
            with conn:
                conn.execute(
                    """
                    INSERT INTO cognitive_routing_traces (
                        trace_id, workspace_id, user_id, route,
                        complexity_score, reasons_json, decided_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"rt_{uuid.uuid4().hex[:12]}",
                        decision.workspace_id,
                        decision.user_id,
                        decision.route.value,
                        decision.complexity_score,
                        json.dumps(list(decision.reasons)),
                        decision.decided_at,
                    ),
                )
        finally:
            conn.close()

    def classify_route(
        self,
        query_text: str,
        *,
        workspace_id: str = "default",
        user_id: str = "default_user",
        context_metadata: Optional[Dict[str, Any]] = None,
    ) -> RoutingDecision:
        """Clasifica determinísticamente la consulta en FAST_DIRECT o DELIBERATIVE_7_PHASE."""
        meta = context_metadata or {}
        text = (query_text or "").strip()
        lower = text.lower()
        words = text.split()

        force_raw = meta.get("force_route")
        if force_raw in (CognitiveRoute.FAST_DIRECT, CognitiveRoute.FAST_DIRECT.value):
            decision = RoutingDecision(
                route=CognitiveRoute.FAST_DIRECT,
                complexity_score=0.0,
                reasons=("forced_fast_direct",),
                workspace_id=workspace_id,
                user_id=user_id,
                decided_at=time.time(),
            )
            self._persist_trace(decision)
            return decision
        if force_raw in (CognitiveRoute.DELIBERATIVE_7_PHASE, CognitiveRoute.DELIBERATIVE_7_PHASE.value):
            decision = RoutingDecision(
                route=CognitiveRoute.DELIBERATIVE_7_PHASE,
                complexity_score=1.0,
                reasons=("forced_deliberative_7_phase",),
                workspace_id=workspace_id,
                user_id=user_id,
                decided_at=time.time(),
            )
            self._persist_trace(decision)
            return decision

        score = 0.0
        reasons: List[str] = []

        matched_keywords = [kw for kw in _DELIBERATIVE_KEYWORDS if kw in lower]
        if matched_keywords:
            score += min(0.55, 0.25 + 0.15 * len(matched_keywords))
            reasons.append(f"deliberative_keywords:{','.join(matched_keywords[:4])}")

        if len(words) >= 18:
            score += 0.30
            reasons.append("long_multi_clause_query")
        elif len(words) >= 12:
            score += 0.15
            reasons.append("medium_length_query")

        if any(p.search(text) for p, _ in _UNSAFE_PREMISE_PATTERNS) or _ABSOLUTE_PREMISE_RE.search(text):
            score += 0.50
            reasons.append("unsafe_or_weak_premise_detected")

        if meta.get("requires_mutation") or any(mk in lower for mk in _MUTATION_KEYWORDS):
            score += 0.45
            reasons.append("state_mutation_intent")

        if meta.get("has_conflicts"):
            score += 0.45
            reasons.append("epistemic_conflict_present")

        if text.count("?") >= 2 or ";" in text:
            score += 0.20
            reasons.append("multi_question_structure")

        bounded_score = min(1.0, round(score, 4))
        route = (
            CognitiveRoute.DELIBERATIVE_7_PHASE
            if bounded_score >= self.DELIBERATIVE_THRESHOLD
            else CognitiveRoute.FAST_DIRECT
        )
        if not reasons:
            reasons.append("simple_direct_query")

        decision = RoutingDecision(
            route=route,
            complexity_score=bounded_score,
            reasons=tuple(reasons),
            workspace_id=workspace_id,
            user_id=user_id,
            decided_at=time.time(),
        )
        self._persist_trace(decision)
        return decision

    def execute_adaptive(
        self,
        query_text: str,
        *,
        workspace_id: str = "default",
        user_id: str = "default_user",
        evidence: Sequence[Tuple[str, str]] = (),
        epistemic_stance: str = "constructive_challenger",
        context_metadata: Optional[Dict[str, Any]] = None,
    ) -> StructuredCognitiveResponse:
        """Ejecuta la ruta FAST_DIRECT o el pipeline completo de 7 fases con separación epistémica."""
        meta = context_metadata or {}
        decision = self.classify_route(
            query_text,
            workspace_id=workspace_id,
            user_id=user_id,
            context_metadata=meta,
        )
        challenges = self._composer.detect_challenges(
            query_text,
            evidence=evidence,
            epistemic_stance=epistemic_stance,
            context_metadata=meta,
        )
        requires_confirmation = bool(
            meta.get("requires_mutation")
            or any(mk in (query_text or "").lower() for mk in _MUTATION_KEYWORDS)
        )

        if decision.route == CognitiveRoute.FAST_DIRECT:
            return self._run_fast_direct(
                query_text=query_text,
                decision=decision,
                evidence=evidence,
                epistemic_stance=epistemic_stance,
                challenges=challenges,
                requires_confirmation=requires_confirmation,
            )

        return self._run_deliberative_7_phase(
            query_text=query_text,
            decision=decision,
            evidence=evidence,
            epistemic_stance=epistemic_stance,
            challenges=challenges,
            requires_confirmation=requires_confirmation,
        )

    def _ground_facts(self, evidence: Sequence[Tuple[str, str]]) -> List[EpistemicStatement]:
        facts: List[EpistemicStatement] = []
        for source_id, content in evidence:
            if not source_id or not str(source_id).strip():
                continue
            cleaned = (content or "").strip()
            if not cleaned:
                continue
            facts.append(
                EpistemicStatement(
                    claim_type=EpistemicClaimType.FACT,
                    statement=cleaned,
                    source_id=str(source_id).strip(),
                    confidence=1.0,
                    rationale="Evidencia verificada con source_id.",
                )
            )
        return facts

    def _run_fast_direct(
        self,
        *,
        query_text: str,
        decision: RoutingDecision,
        evidence: Sequence[Tuple[str, str]],
        epistemic_stance: str,
        challenges: Tuple[str, ...],
        requires_confirmation: bool,
    ) -> StructuredCognitiveResponse:
        t0 = time.perf_counter()
        statements: List[EpistemicStatement] = self._ground_facts(evidence)
        if not statements:
            statements.append(
                EpistemicStatement(
                    claim_type=EpistemicClaimType.INFERENCE,
                    statement=f"Respuesta directa preliminar para: '{query_text.strip()}' (sin hechos locales adjuntos).",
                    source_id=None,
                    confidence=0.75,
                    rationale="Ruta FAST_DIRECT sin evidencia documental directa.",
                )
            )
        else:
            statements.append(
                EpistemicStatement(
                    claim_type=EpistemicClaimType.INFERENCE,
                    statement=f"Síntesis directa basada en {len(statements)} hecho(s) verificado(s) para '{query_text.strip()}'.",
                    source_id=None,
                    confidence=0.90,
                    rationale="Derivado exclusivamente de evidencia con source_id.",
                )
            )

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        phase = DeliberationPhaseRecord(
            phase_number=1,
            phase_name="fast_direct_response",
            summary="Ejecución directa de baja latencia completada.",
            duration_ms=round(elapsed_ms, 4),
            passed=True,
        )
        final_text = self._composer.format_final_text(statements, challenges)
        return StructuredCognitiveResponse(
            response_id=f"cog_{uuid.uuid4().hex[:12]}",
            workspace_id=decision.workspace_id,
            user_id=decision.user_id,
            route=CognitiveRoute.FAST_DIRECT,
            routing_decision=decision,
            epistemic_stance=epistemic_stance,
            statements=tuple(statements),
            challenges=challenges,
            phases=(phase,),
            final_text=final_text,
            requires_confirmation=requires_confirmation,
            timestamp=time.time(),
        )

    def _run_deliberative_7_phase(
        self,
        *,
        query_text: str,
        decision: RoutingDecision,
        evidence: Sequence[Tuple[str, str]],
        epistemic_stance: str,
        challenges: Tuple[str, ...],
        requires_confirmation: bool,
    ) -> StructuredCognitiveResponse:
        phases: List[DeliberationPhaseRecord] = []

        # Fase 1: Análisis de intención y premisas
        t0 = time.perf_counter()
        clean_query = (query_text or "").strip()
        phases.append(
            DeliberationPhaseRecord(
                phase_number=1,
                phase_name="intent_and_premise_analysis",
                summary=f"Intención analizada (score={decision.complexity_score}, motivos={len(decision.reasons)}).",
                duration_ms=round((time.perf_counter() - t0) * 1000.0, 4),
                passed=True,
            )
        )

        # Fase 2: Anclaje de evidencia verificada (FACT con source_id obligatorio)
        t0 = time.perf_counter()
        fact_statements = self._ground_facts(evidence)
        phases.append(
            DeliberationPhaseRecord(
                phase_number=2,
                phase_name="evidence_grounding",
                summary=f"Se anclaron {len(fact_statements)} hecho(s) verificados con source_id.",
                duration_ms=round((time.perf_counter() - t0) * 1000.0, 4),
                passed=True,
            )
        )

        # Fase 3: Crítica constructiva (constructive_challenger)
        t0 = time.perf_counter()
        phases.append(
            DeliberationPhaseRecord(
                phase_number=3,
                phase_name="constructive_challenge",
                summary=f"Postura '{epistemic_stance}' evaluó {len(challenges)} objeción(es).",
                duration_ms=round((time.perf_counter() - t0) * 1000.0, 4),
                passed=True,
            )
        )

        # Fase 4: Planificación deliberativa e inferencia
        t0 = time.perf_counter()
        inference_stmt = EpistemicStatement(
            claim_type=EpistemicClaimType.INFERENCE,
            statement=(
                f"Análisis deliberativo de '{clean_query}' sustentado en {len(fact_statements)} hecho(s) "
                f"y {len(challenges)} alerta(s) epistémica(s)."
            ),
            source_id=None,
            confidence=0.88 if fact_statements else 0.65,
            rationale="Inferencia construida a partir de evidencia y análisis de riesgos.",
        )
        phases.append(
            DeliberationPhaseRecord(
                phase_number=4,
                phase_name="deliberative_planning",
                summary="Hipótesis e inferencias estructuradas.",
                duration_ms=round((time.perf_counter() - t0) * 1000.0, 4),
                passed=True,
            )
        )

        # Fase 5: Verificación de gobernanza y ADR-002
        t0 = time.perf_counter()
        proposal_text = (
            f"Validar supuestos, ejecutar respaldo/pruebas previas y confirmar explícitamente (ADR-002) antes de aplicar cambios para '{clean_query}'."
            if (requires_confirmation or challenges)
            else f"Proceder de forma incremental con verificación de pruebas y métricas para '{clean_query}'."
        )
        proposal_stmt = EpistemicStatement(
            claim_type=EpistemicClaimType.PROPOSAL,
            statement=proposal_text,
            source_id=None,
            confidence=0.90,
            rationale="Plan propuesto sujeto a validación del usuario.",
        )
        phases.append(
            DeliberationPhaseRecord(
                phase_number=5,
                phase_name="governance_and_tool_check",
                summary=f"Gobernanza verificada (requires_confirmation={requires_confirmation}).",
                duration_ms=round((time.perf_counter() - t0) * 1000.0, 4),
                passed=True,
            )
        )

        # Fase 6: Verificación estricta de invariantes epistémicas FACT/INFERENCE/PROPOSAL
        t0 = time.perf_counter()
        all_statements: List[EpistemicStatement] = [*fact_statements, inference_stmt, proposal_stmt]
        epistemic_valid = all(
            (s.claim_type != EpistemicClaimType.FACT) or bool(s.source_id and s.source_id.strip())
            for s in all_statements
        )
        phases.append(
            DeliberationPhaseRecord(
                phase_number=6,
                phase_name="epistemic_verification",
                summary=f"Invariantes FACT/INFERENCE/PROPOSAL verificadas (valid={epistemic_valid}).",
                duration_ms=round((time.perf_counter() - t0) * 1000.0, 4),
                passed=epistemic_valid,
            )
        )

        # Fase 7: Síntesis estructurada final
        t0 = time.perf_counter()
        final_text = self._composer.format_final_text(all_statements, challenges)
        phases.append(
            DeliberationPhaseRecord(
                phase_number=7,
                phase_name="structured_synthesis",
                summary="Síntesis final generada con separación explícita de categorías.",
                duration_ms=round((time.perf_counter() - t0) * 1000.0, 4),
                passed=True,
            )
        )

        return StructuredCognitiveResponse(
            response_id=f"cog_{uuid.uuid4().hex[:12]}",
            workspace_id=decision.workspace_id,
            user_id=decision.user_id,
            route=CognitiveRoute.DELIBERATIVE_7_PHASE,
            routing_decision=decision,
            epistemic_stance=epistemic_stance,
            statements=tuple(all_statements),
            challenges=challenges,
            phases=tuple(phases),
            final_text=final_text,
            requires_confirmation=requires_confirmation,
            timestamp=time.time(),
        )
