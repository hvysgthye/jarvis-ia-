# GATE-012 — Contrato Formal de Compuertas G01–G10 (Fase 12)

**Código:** GATE-012  
**Nombre:** Contrato Formal de Compuertas G01–G10 (Fase 12)  
**Versión:** 1.1.0  
**Estado:** Certificado (10/10 PASS)  
**Clasificación:** Contrato de Gobernanza y Certificación  
**Ubicación:** `documentacion/08_FASE_12/`  
**Última actualización:** Diciembre 2026

---

> *"Ninguna etapa avanza por intuición: avanza cuando su evidencia verificable supera el umbral."*

---

# 1. Matriz Certificada de Compuertas `G01–G10`

| Compuerta | Etapa | Evidencia Verificable Real | Umbral Bloqueante | Estado | Aprobador |
| :--- | :--- | :--- | :--- | :-: | :--- |
| **G01** | 12.0 | `.github/workflows/ci.yml` (`b679535`), `constitution_validator.py` (`b382b36`), `ruff check` (`All checks passed!`), `test_constitution_validator.py` + `test_phase_c_architecture.py` (10/10 PASS, 0 ciclos Tarjan SCC) | 0 errores lint, 0 violaciones AST/DAG, 100% PASS | **PASS** | Director / CI |
| **G02** | 12.1 | `CONST-002` + `PROY-003` (`b63e034`), `ADR-015..023` (`9f1b059`), `08_FASE_12/*` (`86e2fc2`), Memory 2.0 (`9dbf69f`, `d006d2b`, `1db746a`, `559fb75`, `503a306`) y `tests/benchmarks/test_benchmark_memory_v2.py` (40 casos / 8 categorías: `Precision@3=1.0000`, `Recall@5=1.0000`, `MRR=1.0000`, `DeletedLeakRate=0.0000`, `P95=11.39ms`) | `Precision@3 >= 0.85`, `Recall@5 >= 0.90`, `MRR >= 0.85`, `DeletedLeakRate == 0.00`, `P95 <= 75 ms` | **PASS** | Arquitecto (Usuario) |
| **G03** | 12.2 | `jarvis.workspaces` (`3c74cb4`), `ContextManager` gobernado (`7729064`), `tests/benchmarks/test_benchmark_cognition_v2.py` (`c7b1c51`, 30 escenarios: `ProjectContextRate=1.0000`, `CrossScopeLeakRate=0.0000`) + 0 ciclos DAG | `CrossScopeLeakRate == 0.00`, `ProjectContextRate == 1.00`, 0 ciclos DAG | **PASS** | CI Automático |
| **G04** | 12.2 | `AdaptiveCognitiveRouter` + 7 fases + `EpistemicStatement` (`43f4e20`) y `test_benchmark_cognition_v2.py` (`c7b1c51`: `RoutingAccuracy=1.0000`, `ChallengerF1=1.0000`, `FactPrecision=1.0000` `45/45`, `Deliberative7PhaseRate=1.0000`) | `RoutingAccuracy >= 0.90`, `ChallengerF1 >= 0.90`, `FactPrecision >= 0.95`, 7 fases 100% | **PASS** | Suite Pytest |
| **G05** | 12.3 | `SharedMissionBudget` (`f6bb62c`), `SwarmDirector` + `SwarmOrchestrator` (`e09ffa3`), `tests/test_phase12_swarm_budget.py` + `tests/test_phase12_swarm_director_g05.py` (estrés 16 hilos, arbitraje exclusivo, bloqueo lateral/escalado, 0 regresiones Swarm) | 0 excesos de presupuesto concurrente, 0 comunicación lateral, 0 `FACT` sin `source_id` | **PASS** | Suite Pytest |
| **G06** | 12.4 | `AutonomyCadenceAndIdempotencyStore` (`8346da9`), `AutonomyEngine` (`c776f5f`), `tests/test_phase12_autonomy_store.py` + `tests/test_phase12_autonomy_g06.py` (cadencias N2 `>= 300s` / N3 `>= 900s`, deduplicación 24h, circuit-breaker `CLOSED->OPEN->HALF_OPEN->CLOSED`, bloqueo fail-closed `ADR-002`) | 0 mutaciones sin `HumanApprovalReceipt`, idempotencia 24h 100%, CB tras 2 fallos | **PASS** | Suite Pytest |
| **G07** | 12.5 | `OpenAICompatibleAdapter` HTTP puro (`fa5d6c3`) + `tests/test_phase12_openai_adapter_g07.py` (`httpx.MockTransport`, SSE `[DONE]`, reintentos acotados 429/5xx/timeout, bloqueo `PrivacyEgressViolationError` con 0 llamadas HTTP en `LOCAL_ONLY`/`offline_mode`) | 0 dependencias `openai`/`anthropic`, 0 fugas `LOCAL_ONLY`, reintentos acotados | **PASS** | Suite Pytest |
| **G08** | 12.5 | `IntelligenceGateway` + endpoints `/v1/intelligence/chat` y `/v1/intelligence/health` (`4a7422a`) + `tests/test_phase12_intelligence_gateway_g08.py` (enrutamiento soberano local-first, 0 llamadas a externos, bloqueo cross-user `403`, sanitización `Bearer`/`api_key`) | 0 llamadas externas en `LOCAL_ONLY`/`offline_mode`, 0 fugas de secretos | **PASS** | Suite Pytest + CI |
| **G09** | 12.6 | `tests/test_phase12_e2e_certification_g09_g10.py::test_g09_full_phase12_end_to_end_pipeline` (migración `v1->v2`, identidad + `ProjectContext`, memoria + consolidación, `ContextManager`, `FAST_DIRECT` + 7 fases, `SwarmDirector`, `AutonomyEngine` + `ADR-002`, `IntelligenceGateway` HTTP, `hard_delete` binario y Sync E2EE 2 nodos) | 100% flujo E2E de los 8 dominios en verde | **PASS** | Suite Pytest |
| **G10** | 12.6 | `tests/test_phase12_e2e_certification_g09_g10.py::test_g10_adversarial_security_and_resilience_matrix` + suite global completa (`pytest -q`: **`492 passed, 0 failed`**, `ruff check`: `All checks passed!`) | 100% matriz adversarial fail-closed, `DeletedLeakRate == 0.00` post-restore, 0 fallos globales | **PASS** | Arquitecto (Usuario) + CI |

---

# 2. Resumen de Verificación Global (Rama `phase-12-development`)

- **Lint (`ruff check codigo/ tests/ scripts/clap_sentinel.py`):** `All checks passed!` (exit `0`)
- **Suite Pytest Global (`pytest -q`):** **`492 passed, 1 warning in 66.98s`** (exit `0`, `0 failed`)
- **Invariantes AST / DAG (`ConstitutionValidator` + Tarjan SCC):** `5/5 PASS`, `0` ciclos, contratos `@dataclass(frozen=True)`

---

# Historial de Revisiones

| Versión | Fecha | Autor | Descripción |
| :--- | :--- | :--- | :--- |
| 1.0.0 | Diciembre 2026 | Héctor Gómez Carranza | Contrato formal de compuertas G01–G10 con evidencia verificable, umbrales y aprobadores. |
| 1.1.0 | Diciembre 2026 | Héctor Gómez Carranza | Certificación final PASS de las 10 compuertas (G01–G10) con evidencia verificada y suite global `492 passed`. |

---

**Fin del documento**

**GATE-012 — Contrato Formal de Compuertas G01–G10 (Fase 12)**
