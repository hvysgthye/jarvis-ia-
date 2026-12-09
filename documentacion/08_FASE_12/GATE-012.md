# GATE-012 — Contrato Formal de Compuertas G01–G10 (Fase 12)

**Código:** GATE-012  
**Nombre:** Contrato Formal de Compuertas G01–G10 (Fase 12)  
**Versión:** 1.0.0  
**Estado:** Aprobado  
**Clasificación:** Contrato de Gobernanza y Certificación  
**Ubicación:** `documentacion/08_FASE_12/`  
**Última actualización:** Diciembre 2026

---

> *"Ninguna etapa avanza por intuición: avanza cuando su evidencia verificable supera el umbral."*

---

# 1. Contrato de Compuertas `G01–G10`

| Compuerta | Etapa | Evidencia Verificable | Umbral Bloqueante | Aprobador |
| :--- | :--- | :--- | :--- | :--- |
| **G01** | 12.0 | `ci.yml` endurecido, `ruff check`, `test_constitution_validator.py`, `test_phase_c_architecture.py` | 0 errores lint, 0 violaciones AST/DAG, 100% PASS | Director / CI |
| **G02** | 12.0 | `CONST-002`, `PROY-003`, `ADR-015..023`, `INDEX_ADR.md`, `08_FASE_12/*` | 100% documentos completos y coherentes | Arquitecto (Usuario) |
| **G03** | 12.0–12.6 | `ConstitutionValidator('codigo/jarvis')` + análisis SCC | `0` ciclos DAG, contratos `@dataclass(frozen=True)` | CI Automático |
| **G04** | 12.1 | Tests unitarios de contratos `FACT` / `INFERENCE` / `PROPOSAL` y `(workspace_id, user_id)` | 100% PASS, 0 fugas cross-tenant | Suite Pytest |
| **G05** | 12.1 | Tests de Memoria 2.0, `MIGRATION-012` (`v1->v2` + rollback) y `ADR-016` | `DeletedLeakRate == 0.00`, `integrity_check == ok` | Suite Pytest |
| **G06** | Fin 12.2 | Checkpoint Ola 1: `BENCH-012` + suite completa + cobertura | `Precision@3 >= 0.85`, `Recall@5 >= 0.90`, `MRR >= 0.85`, `P95 <= 75 ms`, `FACT >= 0.95`, cov `>= 85%` | Arquitecto (Usuario) |
| **G07** | 12.3–12.4 | Tests de `ModelRouter`, `SharedMissionBudget`, `Autonomy Engine` y `ADR-002` | 0 mutaciones sin confirmación, idempotencia 100% | Suite Pytest |
| **G08** | 12.5 | Suite de seguridad (`JARVIS_AUTH_ENABLED=true`) + guardia `LOCAL_ONLY` + `KEY-012` | 100% PASS, 0 fugas de secretos/datos `LOCAL_ONLY` | Suite Pytest + CI |
| **G09** | 12.5 | `npm run typecheck`, `npm run build`, `node --check server.js` y E2E omnichannel | 0 errores TS/build/sintaxis, E2E PASS | CI Frontend |
| **G10** | 12.6 | `docker-smoke` (3 servicios), persistencia tras reinicio, backup + `replay_tombstones_post_restore()` | 3/3 servicios healthy, `DeletedLeakRate == 0.00`, cov `>= 85%` | Arquitecto (Usuario) + CI |

---

# Historial de Revisiones

| Versión | Fecha | Autor | Descripción |
| :--- | :--- | :--- | :--- |
| 1.0.0 | Diciembre 2026 | Héctor Gómez Carranza | Contrato formal de compuertas G01–G10 con evidencia verificable, umbrales y aprobadores. |

---

**Fin del documento**

**GATE-012 — Contrato Formal de Compuertas G01–G10 (Fase 12)**
