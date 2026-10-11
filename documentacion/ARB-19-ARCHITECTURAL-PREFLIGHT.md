# ARB-19 — ARCHITECTURAL PREFLIGHT & GATE 1 PLAN

**Phase:** Implementation (Gate 1)
**Status:** CODING AUTHORIZED
**Target Baseline:** `5c75418531cb816beb356bd03b2c5747a39be9bc`

---

# PARTE 1: ARCHITECTURAL PREFLIGHT

## 1. Mission
Diseñar y establecer la arquitectura de **Memoria Persistente Cognitiva** de JARVIS AI. Construir una capa de memoria durable, recuperable, gobernada y trazable que permita a los Agentes, Swarms y el CoreEngine retener contexto relevante entre sesiones, respetando invariablemente los aislamientos de Workspace y las directrices de Gobernanza. ARB-19 es una línea de trabajo independiente.

## 2. Problem Statement
El problema central es: *¿Cómo puede JARVIS conservar y recuperar conocimiento derivado de experiencias anteriores sin convertir MemoryStore en una segunda fuente de verdad, romper Workspace Isolation, permitir acceso directo de agentes al almacenamiento o crear un bypass de Governance?*

## 3. Current Architecture Baseline
* **Commit Inmutable:** `5c75418531cb816beb356bd03b2c5747a39be9bc`
* Componentes validados: EventStore, SystemEventBus, Cognitive Swarm (ARB-17), GovernanceEngine (ARB-18), Observability (ARB-16).

## 4. Source of Truth
Debe mantenerse la regla arquitectónica fundamental:
* **EventStore = Autoridad histórica de qué ocurrió.**
* **MemoryStore = Read Model / Proyección derivada de qué aprendimos.**
El MemoryStore **NO puede inventar estado de dominio**. Todo estado observable de memoria debe poder reconstruirse al 100% desde el EventStore.

## 5. Identity Model Base
Queda inequívocamente definida la siguiente semántica obligatoria:
* `memory_id`: Identidad estable de la entidad `CognitiveMemory` durante todo su lifecycle.
* `proposal_event_id`: Identidad del evento `CognitiveMemoryProposed` y **clave de idempotencia** estricta de proyección.
* `causation_id`: Evento causal directo que provocó la síntesis. **NO** debe utilizarse nunca como identidad de memoria.
* `correlation_id`: Misión / contexto global.
* `event_sequence_number`: Posición del evento dentro del stream proyectado.
* `projection checkpoint`: Último evento cuya proyección fue confirmada correctamente.

## 6. Execution Context & Security Boundaries
Los identificadores de seguridad (`workspace_id`, `correlation_id`, `trace_id`) deben derivarse exclusivamente del **Execution Context / Mission Context** controlado de manera centralizada por el Core/Orchestrator. Queda PROHIBIDO utilizar primitivas de infraestructura (thread, asyncio task) como contratos de seguridad.

## 7. Governance Authority
ARB-19 NO crea una segunda capa de Governance. ARB-18 permanece como la única autoridad.
Flujo conceptual inviolable:
`MemorySynthesisRequested -> GovernanceEngine -> EventStore -> MemoryEngine -> CognitiveMemoryStore`

## 8. Quota Semantics
La cuota de memoria pertenece enteramente al `GovernanceEngine`. Scope: `correlation_id` (la misión). NO se reinicia por SwarmDebate o Agent. Condición de rechazo: El intento de propuesta `N + 1` se **rechaza antes de la persistencia normal**.

## 9. Context Injection & Retrieval Strategy
La recuperación de memoria será orquestada por Core/Orchestrator. El Agente **NUNCA** consulta directamente el MemoryStore. Las memorias recuperadas se tratarán siempre como **Past Memories (Datos Derivados No Confiables)**, y de ninguna manera como **Privileged Instructions**.
Estrategia inicial determinista: FTS5 / BM25 + recency.

## 10. Provenance
El linaje de un registro es matemáticamente rastreable:
`memory_id -> proposal_event_id -> causation_id -> correlation_id`.
Los metadatos de seguridad son responsabilidad indelegable del Sistema.

## 11. Lifecycle, Forgotten vs Full Recovery
* **Estados del Retrieval:** `PROPOSED`, `ACTIVE`, `ARCHIVED`, `FORGOTTEN`.
* **Forget Individual:** El evento `CognitiveMemoryForgotten` provoca lógicamente el estado `FORGOTTEN`.
* **Full Read Model Recovery:** Si la DB desaparece, se reconstruye desde `EventStore`. El replay reprocesará hasta el evento y el estado será `FORGOTTEN` nuevamente.

## 12. Gate Dependency
Implementación progresiva estrictamente lineal.
* **Gate 1:** Memory Model & Storage
* **Gate 2:** Governance & Isolation
* **Gate 3:** Lifecycle & Safe Exposure
* **Gate 4:** Cognitive Swarm Integration

## 13. ADRs
* **ADR-019-001:** SQLite separado como Read Model.
* **ADR-019-002:** Context Injection vía Orchestrator.

---

# PARTE 2: GATE 1 IMPLEMENTATION PLAN

## 1. Gate 1 Objective & Async Scope Clarification
Establecer el modelo de dominio inmutable (`CognitiveMemory`) y la infraestructura de persistencia materializada (`CognitiveMemoryStore`).
**Aclaración de Alcance (Precision 6):** Gate 1 se limita a establecer persistencia, atomicidad, idempotencia, replay y checkpoint de forma sincrónica/directa para las pruebas. La integración reactiva/asíncrona completa permanece diferida para Gates posteriores.

## 2. Architecture Constraints (Scope Lock)
* EventStore = Source of Truth.
* MemoryStore = Projection. NO genera eventos, NO autoriza operaciones.
* Agent NO accede directamente.
* NO modificar ARB-18, ARB-17, Sanitation, ni Tests ajenos.

## 3. File Impact Forensics (Precision 10)
Antes de crear `codigo/jarvis/memory/engine.py` (o cualquier módulo de `memory/`), se verificará forensemente el estado real del repositorio. NO se asumirá que un archivo histórico puede simplemente duplicarse o reemplazarse. Cualquier colisión con módulos históricos se resolverá cuidadosamente sin sobrescrituras ciegas.

## 4. Domain Model & Canonical Content Representation (Blocker 5)
* **MemoryType:** `FACT`, `PREFERENCE`, `EXPERIENCE`, `LEARNED_PATTERN`.
* **Lifecycle:** `PROPOSED`, `ACTIVE`, `ARCHIVED`, `FORGOTTEN`.
* **Canonical Content Representation:** El campo `content` debe ser estrictamente `str`. No se aceptan dualidades `str | tuple`. Si el dominio futuro requiriese una colección, deberá normalizarse a un `str` canónico serializado, manteniendo una única representación equivalente garantizada.

## 5. Identity Model
Reafirmación: `memory_id` es la entidad, `proposal_event_id` es el evento y clave UPSERT. `causation_id` es sólo referencia causal. `event_sequence_number` mapea al log transaccional global.

## 6. SQLite Schema & Checkpoint Versioning (Precision 7)
Esquema base:
* `memories`: `memory_id` (PK), `proposal_event_id` (UNIQUE), `workspace_id` (INDEX), `type`, `lifecycle`, `content`, `timestamp`, etc.
* **Checkpoint Versioning:** La tabla `projection_checkpoint` definirá:
  * `projection_name` (PK)
  * `projection_version` (Integer, facilita evolución futura)
  * `last_sequence_number` (Integer)

## 7. Transaction Boundary & T9 Fault-Injection (Blocker 2)
La proyección transcurre en una única transacción atómica:
`BEGIN -> project event -> update checkpoint -> COMMIT` (O `ROLLBACK` en fallo).
**T9 Fault-Injection Strategy:**
NO se utilizará *monkeypatching* sobre `sqlite3.Cursor.execute`. El `CognitiveMemoryStore` expondrá un seam de test dedicado (ej. `_simulate_checkpoint_failure_for_test`). T9 invocará este seam provocando un `DatabaseError` durante el update del checkpoint. T9 verificará el estado resultante en BD, demostrando empíricamente que la memoria no cambió (rollback efectivo) y el checkpoint no avanzó.

## 8. Idempotency Contract (Blocker 1)
La cláusula `ON CONFLICT DO UPDATE` no es suficiente por sí sola. El contrato es:
1. Mismo `proposal_event_id` + payload semánticamente idéntico -> **Idempotent no-op**.
2. Mismo `proposal_event_id` + payload incompatible (ej. mismo proposal pero distinto content/memory_id) -> **Fail-closed / Inconsistency**. No modifica la fila existente; rechaza con error.
3. `proposal_event_id` jamás puede reutilizarse para cambiar un `memory_id`.

## 9. Replay Algorithm & Exact EventStore Sequence Semantics (Blocker 3)
1. Leer `last_sequence_number`.
2. Leer EventStore `WHERE seq > last_sequence_number`.
3. Por cada evento:
   * Evaluar tipo, instanciar dominio.
   * UPSERT atómico en DB.
**Event Sequence Semantics:** `last_sequence_number` representa EXCLUSIVAMENTE el último EventStore sequence procesado (ej. seq 1234). NO es un contador ordinal local de memorias.

## 10. FTS5 Final Contract
El índice de texto completo (FTS5) es un Read Model derivado, sincronizado a nivel de aplicación.
1. **Identidad y Relación:** El FTS5 usa su propio `rowid` (INTEGER). La relación se define mapeando el UUID mediante una columna `memory_id UNINDEXED` en `memories_fts`. Así, la fila en `memories` (identificada por `memory_id`) se relaciona biyectivamente a la fila FTS.
2. **Creación, Actualización y Reconstrucción:**
   * Tras insertar o actualizar en `memories`, se ejecuta `INSERT OR REPLACE INTO memories_fts (rowid, memory_id, content) VALUES ((SELECT rowid FROM memories_fts WHERE memory_id = ?), ?, ?)`.
   * En caso de reconstrucción (Replay), se procesa cada evento reconstruyendo ambos modelos sincrónicamente.
3. **Semántica de FORGOTTEN:**
   Si el lifecycle transita a `FORGOTTEN`:
   * **No recuperable:** Se elimina físicamente la fila del índice FTS (`DELETE FROM memories_fts WHERE memory_id = ?`).
   * **Permanece en memories:** La tabla `memories` conserva la fila con `lifecycle = 'FORGOTTEN'`.
   * **Permanece en EventStore:** El evento de olvido es inmutable en el historial.
   * **Reaparece como FORGOTTEN:** Durante un full replay, la memoria atraviesa sus estados y finaliza correctamente como `FORGOTTEN`, purgando nuevamente el FTS si había llegado a crearse en pasos previos del replay.
4. **Clarificación Histórica:** La eliminación del registro en FTS para el estado `FORGOTTEN` **NO significa** la eliminación de la memoria histórica; es puramente la desactivación de su recuperabilidad (Retrieval).
5. **Validación de Coherencia (T6 y T10):** Estos tests comprueban estrictamente que tras un proceso o replay, la tabla `memories`, el índice `memories_fts`, y el `projection_checkpoint` mantienen coherencia absoluta.

## 11. Corruption Policy Boundary (Precision 8)
* NO se implementa "SQLite corrupto -> borrar automáticamente".
* Gate 1 solamente garantiza que el Read Model **puede reconstruirse deliberadamente** invocando un full replay.

## 12. Canonical Replay State for T10 (Precision 9)
* NO se utilizará checksum del archivo físico SQLite.
* **Canonical Projection State:** Extracción de `SELECT * FROM memories ORDER BY memory_id ASC`, validación del estado vacío/sincronizado del FTS, y el checkpoint actual. Comparación profunda (`dict comparison`).

## 13. Updated Test Matrix (Gate 1 Focus)
* **T5:** Idempotency (identidad + payload idéntico).
* **T5b:** Idempotency Conflict (identidad + payload incompatible = fail-closed).
* **T6:** Full Read Model Recovery preservando coherencia de FTS y Memories.
* **T6b:** `FORGOTTEN` (Soft-delete) survives Full Replay (FTS se purga, Memories retiene estado).
* **T9:** Atomic Projection + Checkpoint vía Fault-Injection Seam (Demostrando Rollback real de BD).
* **T10:** Exact Replay Identity verificado mediante *Canonical State Extraction* global (Memories + FTS + Checkpoint).
* **T11:** Semantic Collision (Mismo contenido, distinto proposal = filas independientes).

## 14. Exact Implementation Sequence
1. Verificación forense real de impacto de archivos.
2. Implementar `memory/models.py`.
3. Modificar `events/models.py` (Adición de Eventos).
4. Implementar `memory/store.py` (SQLite Schema, Transactions, Idempotency, FTS5 sync, Fault-Injection).
5. Implementar `memory/engine.py` (Global Sequence Replay).
6. Implementar `tests/test_phase19_gate1_storage.py` (T5-T11).

---

---

# COUNCIL DECISION LOG - GATE 1

**Fecha:** 2026-10-03
**Estado de Gate 1:** ACEPTADO ARQUITECTÓNICAMENTE, CON REPLAY REAL PENDIENTE.
**Gate 2:** NO AUTORIZADO.

## 1. Evidencias de Implementación (Gate 1)
El Council acepta la implementación CQRS Storage del Gate 1 basándose en la siguiente evidencia comprobada:
* Regresión total ejecutada exitosamente de forma duplicada (344/344 PASS) demostrando retrocompatibilidad absoluta sin mutar el MemoryEngine histórico.
* 9 pruebas focalizadas (T5, T5b, T6, T6b, T6c, T6d, T9, T10, T11) que validan el ciclo de vida (PROPOSED → ACTIVE → ARCHIVED → FORGOTTEN), garantizando conservación de integridad (memory_id, proposal_event_id, content, etc.).
* Se probó y comprobó el bloqueo matemático de estado (e.g. FORGOTTEN → ACTIVE causa ValueError abortivo preservando el checkpoint).
* Sincronización atómica correcta con FTS5 (incluyendo purgado al transitar a FORGOTTEN) mediante operaciones deterministas sin dependencias de UUID en PK de FTS.

## 2. Limitación Documentada: Integración del Replay Real
El método
eplay_from_store() integrado en CognitiveMemoryEngine se mantiene exclusivamente como un **stub aislado y pendiente de integración**. Actualmente inyecta DummyEventStore en tests.
Se ha demostrado y documentado que PersistentEventStore no expone un cursor secuencial necesario para proyecciones (get_events_after).

## 3. Propuesta Arquitectónica Pendiente (No Implementada)
Queda registrada y pendiente de una futura revisión arquitectónica independiente la creación del contrato get_events_after_rowid(last_rowid: int) sobre el EventStore. Esta expansión es indispensable para posibilitar el Motor de Proyecciones CQRS hacia Gate 2/3, aprovechando el
owid nativo de SQLite sin corromper el contrato fundacional de ARB-18.
**ESTA EXPANSIÓN NO ESTÁ AUTORIZADA EN LA FASE ACTUAL.**
