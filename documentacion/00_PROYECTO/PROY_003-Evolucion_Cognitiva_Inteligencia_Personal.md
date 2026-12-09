# PROY-003 — Evolución Cognitiva e Inteligencia Personal (Fase 12)

**Código:** PROY-003  
**Nombre:** Evolución Cognitiva e Inteligencia Personal (Fase 12)  
**Versión:** 1.0.0  
**Estado:** Aprobado  
**Clasificación:** Documento Arquitectónico Fundacional  
**Ubicación:** `documentacion/00_PROYECTO/`  
**Última actualización:** Diciembre 2026

---

> *"Pasar de un sistema que responde peticiones a una inteligencia personal que recuerda, razona con rigor y evoluciona sin romper sus cimientos."*

---

# 1. Alcance de Fase 12

La **Fase 12** transforma la base operativa consolidada en las Fases A–11 (API, EventBus, SQLite WAL, ARB-19, `ModelRouter`, Skills, MCP, Omnichannel y Stark HUD) en una **arquitectura cognitiva de inteligencia personal soberana y local-first**, alineada con `CONST-002`.

El alcance comprende:
- Consolidación del modelo epistémico (`FACT` / `INFERENCE` / `PROPOSAL`) y postura `constructive_challenger` en el ciclo cognitivo.
- Especialización de memoria personal de largo plazo, perfil de usuario y continuidad contextual multi-sesión.
- Planificación adaptativa, evaluación crítica interna y aprendizaje gobernado con confirmación explícita (`ADR-002`).
- Integración segura hacia canales personales y exposición controlada en la interfaz HUD/API, preservando DAG de `0` ciclos e inmutabilidad (`@dataclass(frozen=True)`).

---

# 2. Topología DAG de los 8 Dominios

Las dependencias entre los 8 dominios arquitectónicos de Fase 12 forman un **Grafo Acíclico Dirigido (DAG)** estricto (`0` ciclos SCC):

```text
  [1. Contratos & Epistemología]  (base inmutable @dataclass(frozen=True))
               ▲
               │
  [2. Persistencia & Memoria]     (ADR-010, SQLite WAL, FTS5 + Vectores)
               ▲
               │
  [3. Seguridad & Gobernanza]     (RBAC, aislamiento workspace, ADR-002)
               ▲
               │
  [4. Adaptadores & ModelRouter]  (Gemini, Ollama, failover, CircuitBreaker)
               ▲
               │
  [5. Cognición & Razonamiento]   (constructive_challenger, FACT/INFERENCE/PROPOSAL)
               ▲
               │
  [6. Agentes, Skills & MCP]      (ReAct loop, herramientas gobernadas)
               ▲
               │
  [7. Core & Orquestación]        (Lifecycle, planificación adaptativa, misiones)
               ▲
               │
  [8. Gateway, Canales & HUD]     (FastAPI, WebSocket, CLI, WhatsApp, Stark HUD)
```

**Regla de oro:** Ningún dominio inferior puede importar de un dominio superior; toda comunicación ascendente o transversal ocurre mediante contratos inmutables y el `SystemEventBus`.

---

# 3. Plan de Ejecución: Ola 1 y Ola 2

## Ola 1 — Cimientos Cognitivos y Epistémicos (Etapas 12.0–12.2)

- **Etapa 12.0 — Higiene, CI y Marco Constitucional:** Endurecimiento de `ci.yml`, ramas oficiales y formalización de `CONST-002` y `PROY-003`.
- **Etapa 12.1 — Contratos Epistémicos y Memoria Personal:** Tipado inmutable de `FACT` / `INFERENCE` / `PROPOSAL`, consolidación de memoria episódica/semántica y trazabilidad de fuentes por workspace.
- **Etapa 12.2 — Motor Cognitivo `constructive_challenger`:** Integración de postura crítica, validación de supuestos y síntesis de contexto activo sin degradar latencia ni romper compatibilidad.

> **Punto de Control (Checkpoint Ola 1 -> Ola 2):** No se inicia la Ola 2 hasta aprobar la verificación integral de `12.0–12.2` (`ConstitutionValidator`, DAG `0` ciclos, cobertura ≥ 85%, `ruff` limpio y pruebas de regresión en verde).

## Ola 2 — Autonomía Gobernada, Integración y Cierre (Etapas 12.3–12.6)

- **Etapa 12.3 — Planificación Adaptativa y Crítica Interna:** Refinamiento de planes multi-paso y detección de contradicciones antes de ejecutar herramientas.
- **Etapa 12.4 — Aprendizaje y Evolución Gobernada:** Captura de preferencias/patrones con confirmación explícita (`ADR-002`) y reversibilidad en SQLite.
- **Etapa 12.5 — Exposición Omnichannel y Stark HUD:** Visualización clara de `FACT`/`INFERENCE`/`PROPOSAL`, estado cognitivo y controles de aprobación en UI/API.
- **Etapa 12.6 — Hardening 24/7 y Certificación Final:** Pruebas E2E, humo Docker Compose, benchmarks de estabilidad y cierre de compuertas de Fase 12.

---

# 4. Los 6 Refuerzos Técnicos Críticos

1. **Aislamiento Epistémico Estricto:** Separación en contrato y serialización de `FACT`, `INFERENCE` y `PROPOSAL` para impedir alucinaciones promovidas a hechos.
2. **Inmutabilidad Total en Fronteras:** Uso obligatorio de `@dataclass(frozen=True)` en eventos, mensajes cognitivos y resultados de herramientas.
3. **Verificación Automática de DAG (0 Ciclos):** Validación AST continua en CI para bloquear cualquier dependencia circular entre los 8 dominios.
4. **Resiliencia Multi-Modelo Local-First:** Failover determinista en `ModelRouter` priorizando ejecución local (Ollama) o proveedor configurado bajo `CircuitBreaker` y timeouts acotados.
5. **Gobernanza y Confirmación (`ADR-002`):** Ninguna mutación persistente de memoria identitaria o acción externa de alto impacto se aplica sin aprobación trazable.
6. **Observabilidad y Recuperación Determinista:** Logs estructurados sin exposición de secretos, métricas por workspace y reanudación segura mediante checkpoints SQLite WAL (`ADR-013` / `ADR-014`).

---

# 5. Matriz de Compuertas (`G01–G10`)

| Compuerta | Nombre | Criterio de Aprobación | Momento |
| :--- | :--- | :--- | :--- |
| **G01** | Higiene CI & Rama | `ci.yml` endurecido (`permissions`, `concurrency`), rama `phase-12-development` limpia. | Etapa 12.0 |
| **G02** | Marco Documental | `CONST-002` y `PROY-003` aprobados y consistentes con `CONST-001` / `PROY-002`. | Etapa 12.0 |
| **G03** | Invariantes AST & DAG | `ConstitutionValidator` PASS, `0` ciclos SCC, contratos `@dataclass(frozen=True)`. | Continuo (Ola 1–2) |
| **G04** | Contratos Epistémicos | Validación unitaria y de serialización de `FACT` / `INFERENCE` / `PROPOSAL`. | Etapa 12.1 |
| **G05** | Memoria Soberana | Persistencia SQLite WAL + recuperación híbrida aislada por `workspace_id`. | Etapa 12.1 |
| **G06** | Checkpoint Ola 1 | Suite completa en verde (cobertura ≥ 85%), `ruff` 0 errores antes de pasar a Ola 2. | Fin Etapa 12.2 |
| **G07** | Autonomía & `ADR-002` | Confirmación explícita obligatoria en mutaciones críticas y aprendizaje gobernado. | Etapas 12.3–12.4 |
| **G08** | Seguridad & Auth | Suite con `JARVIS_AUTH_ENABLED=true` 100% PASS, sin fugas de credenciales. | Etapa 12.5 |
| **G09** | Frontend & Omnichannel | `npm run typecheck`, `npm run build`, bridge `node --check` y E2E en verde. | Etapa 12.5 |
| **G10** | Cierre 24/7 Fase 12 | `docker-smoke` (3 servicios), persistencia tras reinicio y backup íntegro PASS. | Etapa 12.6 |

---

# Historial de Revisiones

| Versión | Fecha | Autor | Descripción |
| :--- | :--- | :--- | :--- |
| 1.0.0 | Diciembre 2026 | Héctor Gómez Carranza | Especificación inicial de Fase 12: alcance, DAG de 8 dominios, Ola 1/Ola 2, 6 refuerzos técnicos y matriz de compuertas G01–G10. |

---

**Fin del documento**

**PROY-003 — Evolución Cognitiva e Inteligencia Personal (Fase 12)**
