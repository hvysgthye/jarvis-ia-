# GATE-013 — Matriz Oficial de Compuertas G11–G15 (Fase 13)

**Código:** GATE-013  
**Nombre:** Matriz Oficial de Compuertas G11–G15 (Fase 13)  
**Versión:** 1.0.0  
**Estado:** Certificada — G11, G12, G13, G14 y G15 en PASS (`5/5` certificadas)  
**Clasificación:** Contrato de Gobernanza y Certificación  
**Ubicación:** `documentacion/09_FASE_13/`  
**Última actualización:** Diciembre 2026

---

> *"Un contrato de certificación diseñado antes del código impide mover la portería cuando aparecen los fallos reales."*

---

# 1. Contexto, Alcance y Separación de Productos

- **Base certificada previa:** Fase 12 (`v0.12.0-phase12-certified`, commit `35b0fed`, `G01–G10` en `PASS` según [GATE-012.md](../08_FASE_12/GATE-012.md)).
- **Estado actual de Fase 13:** **Fase 13 completamente certificada (`5/5` compuertas `G11–G15` en `PASS`; `ADR-012`, `ADR-024`, `ADR-025`, `ADR-026` y `ADR-027` implementados y certificados)**.
- **Frontera JARVIS Modular vs JARVIS Desktop:** todas las compuertas `G11–G15` certifican capacidades del núcleo **JARVIS Modular** (runtime local, transporte sync E2EE, cockpit web modular y daemon de autonomía). **JARVIS Desktop** permanece desacoplado como cliente externo consumidor de `/v1/intelligence/*` y del protocolo E2EE.
- **Política sobre umbrales sin línea base:** las métricas deterministas de seguridad/integridad fijan umbrales estrictos (`0` fugas, `0` ciclos DAG, `0` mutaciones sin `ADR-002`). Las métricas de latencia real, throughput o carga en hardware real se registran explícitamente como **`Pendiente de medición`** junto con el benchmark requerido para establecer su línea base.

---

# 2. Resumen Ejecutivo de Compuertas (`G11–G15`)

| Compuerta | Etapa | Dominio / ADR Asociado | Estado Actual | Aprobador |
| :--- | :--- | :--- | :---: | :--- |
| **G11** | 13.0 | Diseño arquitectónico y contratos (`ADR-024..027`, `GATE-013`) | **PASS** | Arquitecto (Usuario) |
| **G12** | 13.1 | Runtime local-first y modelos reales ([ADR-024](../02_ADR/ADR-024.MD)) | **PASS** | Arquitecto + CI / Host Local |
| **G13** | 13.2 | Transporte Sync E2EE multi-dispositivo ([ADR-025](../02_ADR/ADR-025.MD)) | **PASS** | Arquitecto + CI |
| **G14** | 13.3 | Cockpit visual oscuro, trazabilidad y aprobaciones ([ADR-026](../02_ADR/ADR-026.MD)) | **PASS** | Arquitecto + CI Frontend/API |
| **G15** | 13.4 | Daemon persistente de autonomía y resiliencia ([ADR-027](../02_ADR/ADR-027.MD)) | **PASS** | Arquitecto + CI / Caos |

---

# 3. Especificación Detallada de Compuertas

---

## Compuerta G11 — Aprobación del Diseño y Contratos de Fase 13.0

1. **Objetivo:** Validar que la arquitectura documental de Fase 13 (`ADR-024` a `ADR-027` y `GATE-013`) es coherente con `CONST-001`, [CONST-002](../01_CONSTITUCION/CONST_002-Proposito_Fundacional.md), `ADR-001`–`ADR-023`, no duplica capas existentes y fija criterios verificables antes de escribir código.
2. **Alcance:** Documentos `documentacion/02_ADR/ADR-024.MD` a `ADR-027.MD`, `documentacion/02_ADR/INDEX_ADR.md` y `documentacion/09_FASE_13/GATE-013.md` en la rama `phase-13-development`.
3. **Requisitos obligatorios:**
   - Existencia de los 5 documentos en sus rutas oficiales y sincronización con [INDEX_ADR.md](../02_ADR/INDEX_ADR.md).
   - Distinción explícita entre decisiones aprobadas (Fase 12), propuestas (Fase 13.0) y cuestiones pendientes.
   - 0 modificaciones en código ejecutable, dependencias, infraestructura o configuraciones de runtime.
   - Separación documentada entre JARVIS Modular y JARVIS Desktop.
4. **Métricas y umbrales cuantitativos:**
   - Documentos obligatorios completos: **`5 / 5`** (`100%`).
   - Enlaces internos o referencias cruzadas rotas: **`0`**.
   - Archivos ejecutables/código modificados en Etapa 13.0: **`0`**.
   - Contradicciones no resueltas con `ADR-001..023`: **`0`**.
5. **Entorno de referencia:** Repositorio local `C:\JARVIS\JARVIS IA`, rama `phase-13-development` creada desde `master` (`35b0fed`, `v0.12.0-phase12-certified`).
6. **Procedimiento de prueba reproducible:**
   1. Verificar `git rev-parse --short master` == `35b0fed`.
   2. Verificar `git diff --name-only master..HEAD` contiene exclusivamente rutas bajo `documentacion/`.
   3. Revisar integridad de enlaces relativos, metadatos, semántica `PASS`/`FAIL`/`BLOCKED` en `ADR-024`, límites SAS en `ADR-025`, no-bypass de autorización en `ADR-026`, no-autoaprobación en `ADR-027` y las 10 secciones en `G11–G15`.
7. **Evidencia exigida:** Commit documental limpio en `phase-13-development`, salida de `git diff --stat master..HEAD`, checklist de validación documental y acta/aprobación del Arquitecto.
8. **Criterios de aprobación:** Todas las métricas en umbral (`5/5` docs, `0` código modificado, `0` contradicciones) y aprobación explícita del Arquitecto.
9. **Criterios de rechazo:** Cualquier cambio en código Python/TS/configuración, marcar un ADR de Fase 13 como implementado, declarar certificada una compuerta sin pruebas, o inventar umbrales de rendimiento sin línea base.
10. **Dependencias y bloqueos:** Depende de `v0.12.0-phase12-certified` (`G01–G10` en `PASS`). Bloquea el inicio de implementación de las Etapas `13.1–13.4`.

---

## Compuerta G12 — Runtime Local-First y Modelos Reales ([ADR-024](../02_ADR/ADR-024.MD))

1. **Objetivo:** Certificar la inferencia real local-first con **Ollama** y **`llama.cpp`**, el enrutamiento `FAST_DIRECT` vs `DELIBERATIVE_7_PHASE`, el streaming SSE extremo a extremo con cancelación/backpressure y la prohibición absoluta de fallback externo silencioso.
2. **Alcance:** Adaptadores en `codigo/jarvis/adapters/` (reutilizando `OpenAICompatibleAdapter`), descubrimiento de modelos locales, `IntelligenceGateway` (`/v1/intelligence/chat` y endpoint SSE) e integración con `AdaptiveCognitiveRouter` y `SharedMissionBudget`.
3. **Requisitos obligatorios:**
   - Integración funcional con Ollama y `llama-server` sobre loopback (`127.0.0.1` / `localhost` / `::1`) sin dependencias SDK propietarias (`openai`/`anthropic`).
   - Selección diferenciada de modelo ligero (`FAST_DIRECT`) vs modelo de razonamiento (`DELIBERATIVE_7_PHASE`).
   - Streaming SSE extremo a extremo con propagación de cancelación al desconectarse el cliente y control de backpressure.
   - Diferenciación auditable de estados **`PASS`**, **`FAIL`** y **`BLOCKED`** ante ausencia de modelo/runtime local.
   - Prohibición *fail-closed* de fallback externo silencioso en `LOCAL_ONLY` y `offline_mode=True`.
4. **Métricas y umbrales cuantitativos:**
   - Fugas `LOCAL_ONLY` o llamadas externas silenciosas: **`0`** (`0.00%`).
   - Errores de fuga de memoria/sockets huérfanos tras cancelación de stream SSE: **`0`**.
   - Invariantes estructurales: `ConstitutionValidator` **`5/5 PASS`**, **`0` ciclos DAG Tarjan SCC**, cobertura Python **`>= 85%`** (línea base heredada de CI).
   - `TTFT` calibrado en `bench_local_runtime_v1` (20 corridas en caliente por perfil sobre AMD Ryzen 7 7735HS / 13.69 GB RAM + 2 GB Radeon iGPU UMA, Ollama `0.24.0`, `OLLAMA_KEEP_ALIVE=30s`, `OLLAMA_MAX_LOADED_MODELS=1`):
     - **`FAST_DIRECT` (`gemma3:4b-it-qat`, 4.3B `Q4_0`):** medido `P50 = 766.69 ms`, `P95 = 844.93 ms` → umbral calibrado **`TTFT P95 <= 1,200 ms`** (**PASS**).
     - **`DELIBERATIVE_7_PHASE` (`qwen3:8b`, 8.2B `Q4_K_M`):** medido `P50 = 1,002.62 ms`, `P95 = 1,058.30 ms` → umbral calibrado **`TTFT P95 <= 1,500 ms`** (**PASS**).
   - Throughput (`tokens/s`) y latencia E2E P95 calibrados en `bench_local_runtime_v1` (20 corridas en caliente por perfil):
     - **`FAST_DIRECT` (`gemma3:4b-it-qat`, `avg_chunks = 13.0`):** medido `P50 = 12.06 tok/s` (`mín = 11.41 tok/s`), `E2E P50 = 1,951.49 ms`, `E2E P95 = 2,053.91 ms` → umbrales calibrados **`>= 9.0 tok/s`** y **`E2E P95 <= 3,000 ms`** (**PASS**).
     - **`DELIBERATIVE_7_PHASE` (`qwen3:8b`, `avg_chunks = 46.0`):** medido `P50 = 8.03 tok/s` (`mín = 7.66 tok/s`), `E2E P50 = 6,809.97 ms`, `E2E P95 = 7,037.19 ms` → umbrales calibrados **`>= 6.0 tok/s`** y **`E2E P95 <= 9,500 ms`** (**PASS**).
   - **Estado certificado `G12`:** **`PASS`** (cancelación SSE real verificada tras 2 deltas con 0 hilos huérfanos, `LocalModelRuntimeProvider` + `/v1/intelligence/chat/stream` validados en `tests/test_phase13_local_runtime.py` y `tests/benchmarks/test_benchmark_local_runtime_g12.py`).
5. **Entorno de referencia:** Host local Windows/Linux con Ollama y/o `llama-server` en loopback + modelos ligeros y de razonamiento descargados; para CI sin GPU/modelos, suite determinista con `httpx.MockTransport` marcando explícitamente las pruebas de modelo real como **`BLOCKED`** (nunca `PASS`).
6. **Procedimiento de prueba reproducible:**
   1. Ejecutar pruebas unitarias y de contrato (`httpx.MockTransport`) para descubrimiento, SSE, cancelación, backpressure, errores 429/5xx y guardia `LOCAL_ONLY`.
   2. En host de referencia con Ollama y `llama.cpp` activos, ejecutar suite de integración real (`FAST_DIRECT` y `DELIBERATIVE_7_PHASE`), abortar un stream a mitad de generación y medir liberación de recursos + `TTFT`/`tokens/s`.
   3. Detener el servidor local con `LOCAL_ONLY` activo y verificar retorno explícito `BLOCKED` / `LOCAL_MODEL_UNAVAILABLE` con `0` peticiones externas.
7. **Evidencia exigida:** Reporte `pytest` de contratos y streaming, log de benchmark `bench_local_runtime_v1` con tabla de hardware y percentiles `TTFT`/`P95`, prueba de cancelación limpia y salida de `ruff` + `ConstitutionValidator`.
8. **Criterios de aprobación:** `100%` pruebas de contrato en `PASS`, pruebas reales en host de referencia en `PASS` (sin `FAIL`), `0` fugas externas, `0` ciclos DAG y línea base de `bench_local_runtime_v1` documentada.
9. **Criterios de rechazo:** Cualquier fallback externo silencioso, maquillar una ejecución `BLOCKED` como `PASS`, fugas de recursos al cancelar SSE, introducción de SDKs `openai`/`anthropic`, o violaciones AST/DAG.
10. **Dependencias y bloqueos:** Depende de aprobación de **G11** y disponibilidad de host de referencia con Ollama/`llama.cpp` y modelos locales descargados (si faltan modelos, la certificación real permanece en estado **`BLOCKED`**).

---

## Compuerta G13 — Transporte Sync E2EE Multi-Dispositivo ([ADR-025](../02_ADR/ADR-025.MD))

1. **Objetivo:** Certificar la sincronización cifrada extremo a extremo multi-dispositivo sobre LAN, WebSocket y HTTP privado reutilizando `EncryptedSyncTransport`, con handshake SAS interactivo, reconciliación HLC, `SignedCRL` y cero fugas de datos `LOCAL_ONLY` o borrados.
2. **Alcance:** Capa de transporte de red (`SyncNetworkChannel`: LAN, WebSocket, HTTP privado), módulo HLC, persistencia de cursores/sobres en SQLite (`v2 -> v3` conforme a `ADR-023`), handshake SAS interactivo y reconciliación con `MemoryConsolidator` y `MemoryGovernanceController`.
3. **Requisitos obligatorios:**
   - Cifrado autenticado completo (`Ed25519` + `X25519` + `HKDF-SHA256` + `AES-256-GCM` + AAD canónico) en los tres transportes; SAS utilizado solo como verificación MitM de emparejamiento y nunca como sustituto del protocolo.
   - Exclusión estricta de `PrivacyClassification.LOCAL_ONLY` en red (`0` bytes en claro o cifrados de registros `LOCAL_ONLY`).
   - Protección verificada contra replay, tampering de cabeceras/ciphertext, downgrade de `epoch` y emisores en `SignedCRL`.
   - Reconciliación causal mediante HLC con convergencia determinista, marcación `CONTESTED` ante conflictos sin autoridad explícita y prioridad absoluta de tombstones (`ADR-016`).
   - Recuperación de nodos offline y restauración mediante `OfflineRecoveryKit` (`PBKDF2-HMAC-SHA256`, `600,000` iteraciones).
4. **Métricas y umbrales cuantitativos:**
   - Exposición de texto claro o registros `LOCAL_ONLY` en captura de red/sobres: **`0`**.
   - Tasa de aceptación de sobres alterados, repetidos o de dispositivos revocados (`SignedCRL`): **`0.00%`**.
   - `DeletedLeakRate` tras sincronización de tombstones y reconexión offline: **`0.00`** (heredado de `BENCH-012`).
   - Convergencia determinista entre nodos en pruebas multi-nodo con HLC: **`100%`**.
   - Latencia de sincronización delta E2E y throughput calibrados en `bench_e2ee_sync_v1` (lotes de 10, 100 y 1,000 deltas con Ed25519 + X25519/HKDF + AES-256-GCM + AAD canónico, 0/0 fugas de texto claro/`LOCAL_ONLY`):
     - **`LAN_DIRECT` (1,000 deltas):** medido `E2E = 15.42 ms`, `64,832.8 deltas/s` (`10` deltas: `0.72 ms`; `100` deltas: `2.48 ms`) → umbrales calibrados **`1,000 deltas E2E <= 50 ms`** y **`>= 10,000 deltas/s`** (**PASS**).
     - **`PRIVATE_WEBSOCKET` (1,000 deltas):** medido `E2E = 15.52 ms`, `64,450.4 deltas/s` (`10` deltas: `0.62 ms`; `100` deltas: `1.81 ms`) → umbrales calibrados **`1,000 deltas E2E <= 50 ms`** y **`>= 10,000 deltas/s`** (**PASS**).
     - **`PRIVATE_HTTP` (`/v1/sync/push`, 1,000 deltas):** medido `E2E = 25.33 ms`, `39,482.9 deltas/s` (`10` deltas: `9.26 ms`; `100` deltas: `8.97 ms`) → umbrales calibrados **`1,000 deltas E2E <= 100 ms`** y **`>= 10,000 deltas/s`** (**PASS**).
   - **Estado certificado `G13`:** **`PASS`** (validado en `tests/test_phase13_hlc_reconciliation.py` y `tests/benchmarks/test_benchmark_e2ee_sync_g13.py`; `ConstitutionValidator` 5/5 PASS y 0 ciclos DAG).
5. **Entorno de referencia:** Dos o más instancias aisladas de JARVIS Modular en puertos loopback distintos (CI) y en dos nodos físicos en LAN privada (certificación multi-dispositivo).
6. **Procedimiento de prueba reproducible:**
   1. Ejecutar emparejamiento interactivo con `EnrollmentToken` (TTL 300s) + verificación SAS (caso válido, SAS incorrecto y token expirado).
   2. Sincronizar lotes delta y tombstones vía LAN, WebSocket y HTTP privado; inspeccionar tramas capturadas verificando 0 texto plano y 0 `LOCAL_ONLY`.
   3. Inyectar conflictos concurrentes con desfase de reloj simulado (HLC) y verificar convergencia idéntica + generación de `ConflictRecord` (`CONTESTED`).
   4. Desconectar un nodo, revocar otro dispositivo (`SignedCRL`, `epoch -> epoch + 1`), reconectar ambos y verificar bloqueo del revocado + catch-up del nodo legítimo + restauración desde `OfflineRecoveryKit`.
7. **Evidencia exigida:** Suite `pytest` de transporte E2EE multi-nodo, traza de inspección de sobres capturados, pruebas de migración SQLite con rollback (`ADR-023`), reporte de benchmark `bench_e2ee_sync_v1` y `ConstitutionValidator` PASS.
8. **Criterios de aprobación:** `100%` pruebas criptográficas, HLC, CRL y offline/reconnect en `PASS`, `0` fugas `LOCAL_ONLY`, `DeletedLeakRate == 0.00` y `0` ciclos DAG.
9. **Criterios de rechazo:** Cualquier fuga de contenido en red, aceptación de replay/tampering/nodo revocado, resurrección de recuerdos borrados tras reconexión, o pérdida silenciosa de conflictos epistémicos.
10. **Dependencias y bloqueos:** Depende de **G11** y de la migración controlada de esquema SQLite para metadatos HLC (`ADR-023`). La prueba en dos dispositivos físicos requiere acceso a LAN privada (en CI se valida sobre loopback multi-proceso).

---

## Compuerta G14 — Cockpit Visual Oscuro, Trazabilidad y Aprobaciones ([ADR-026](../02_ADR/ADR-026.MD))

1. **Objetivo:** Certificar la interfaz web modular en dark mode integrada con `/v1/intelligence/*` para visualizar rutas cognitivas, etiquetas epistémicas, `SharedMissionBudget`, aprobaciones humanas `ADR-002` y auditoría de borrado sin debilitar ninguna política de seguridad del backend.
2. **Alcance:** Módulos del Cockpit en `frontend/src/`, cliente `frontend/src/lib/jarvisApi.ts` y endpoints `/v1/intelligence/*` en `codigo/jarvis/gateway/api.py`.
3. **Requisitos obligatorios:**
   - Renderizado en *dark mode* accesible (WCAG AA) de `FAST_DIRECT` y `DELIBERATIVE_7_PHASE` (incluyendo las 7 fases).
   - Renderizado diferenciado de `FACT` (con `source_id` obligatorio), `INFERENCE`, `PROPOSAL` y objeciones `constructive_challenger`.
   - Visualización en vivo de las 4 dimensiones de `SharedMissionBudget` y ramas abortadas.
   - Flujo completo de aprobación/rechazo `ADR-002` con registro auditable persistente de identidad, acción, alcance `(workspace_id, user_id)` y resultado.
   - Panel de auditoría de borrado físico (`DeletionVerificationReport`) sin exponer contenido eliminado ni secretos.
   - Protección *fail-closed* en todos los endpoints (autenticación, RBAC, `X-Workspace-ID`, anti-suplantación de `user_id`, `X-Idempotency-Key`, rate limiting).
4. **Métricas y umbrales cuantitativos:**
   - Bypass de autorización/autenticación o acceso cross-workspace desde UI/API: **`0`**.
   - Aprobaciones duplicadas aceptadas ante solicitudes repetidas (`X-Idempotency-Key` / replay): **`0`**.
   - Errores TypeScript (`npm run typecheck`) y build Next.js (`npm run build`): **`0`**.
   - Contraste visual accesible en modo oscuro: **`>= 4.5:1`** (texto normal, WCAG AA) → verificado **`14/14` pares** en `frontend/src/app/globals.css` (mínimo observado **`5.97:1`**, **PASS**).
   - Latencia de contratos del Cockpit y bundle de producción calibrados en `bench_cockpit_ui_v1` (20 corridas/endpoint con `JARVIS_AUTH_ENABLED=true` + build Next.js `14.2.18` con `First Load JS = 115 kB`, Route `/` = `27.4 kB`, 0 errores TS/build):
     - **`POST /v1/intelligence/chat/stream` (`FAST_DIRECT`):** `P50 = 43.34 ms`, `P95 = 46.08 ms` → umbral calibrado **`P95 <= 120 ms`** (**PASS**).
     - **`POST /v1/intelligence/chat/stream` (`DELIBERATIVE_7_PHASE`):** `P50 = 47.21 ms`, `P95 = 51.53 ms` → umbral calibrado **`P95 <= 150 ms`** (**PASS**).
     - **`GET /v1/intelligence/budget` / `/approvals` / `/deletions`:** `P95 = 8.88 ms / 8.11 ms / 7.85 ms` → umbral calibrado **`P95 <= 50 ms`** (**PASS**).
   - **Estado certificado `G14`:** **`PASS`** (`ADR-012` formalizado y aprobado; validado en `tests/test_phase13_cockpit_api.py`, `tests/benchmarks/test_benchmark_cockpit_g14.py`, `tsc --noEmit` y `next build`).
5. **Entorno de referencia:** Backend FastAPI con `JARVIS_AUTH_ENABLED=true` + Frontend Next.js (`Node 20`, build de producción) ejecutados en entorno local o CI.
6. **Procedimiento de prueba reproducible:**
   1. Ejecutar `npm ci`, `npm run typecheck` y `npm run build` en `frontend/`.
   2. Ejecutar pruebas API (`pytest` con `JARVIS_AUTH_ENABLED=true`) verificando `401`/`403` sin token, con rol insuficiente, con `X-Workspace-ID` no autorizado o `X-User-ID` cruzado, y deduplicación de aprobaciones repetidas.
   3. Ejecutar flujo E2E de Cockpit (consulta `FAST_DIRECT`, consulta `DELIBERATIVE_7_PHASE`, inspección de `FACT`/`INFERENCE`/`PROPOSAL`, aprobación `ADR-002`, consulta de `SharedMissionBudget` y vista de `DeletionVerificationReport`).
   4. Validar ausencia de secretos/tokens en respuestas HTTP y logs de consola del navegador.
7. **Evidencia exigida:** Salida en verde de `npm run typecheck` y `npm run build`, reporte `pytest` con `JARVIS_AUTH_ENABLED=true`, evidencia E2E de los 5 paneles del Cockpit, auditoría de contraste WCAG AA y reporte `bench_cockpit_ui_v1`.
8. **Criterios de aprobación:** `0` errores de build/tipos, `100%` pruebas de autorización/anti-replay en `PASS`, trazabilidad completa verificada en UI y 0 fugas de datos borrados/secretos.
9. **Criterios de rechazo:** Cualquier endpoint `/v1/intelligence/*` accesible sin autorización cuando `JARVIS_AUTH_ENABLED=true`, decisiones `ADR-002` resueltas solo en cliente, visualización de `FACT` sin `source_id`, o exposición de contenido borrado en la vista de auditoría.
10. **Dependencias y bloqueos:** Depende de **G11** y de armonizar o resolver formalmente el estado pendiente de `ADR-012` (autenticación Bearer HTTP/WS) para el contrato de sesión del Cockpit; consume streaming de **G12** y cola durable de aprobaciones de **G15** (puede probarse por etapas contra contratos estables del Gateway).

---

## Compuerta G15 — Daemon Persistente de Autonomía y Resiliencia ([ADR-027](../02_ADR/ADR-027.MD))

1. **Objetivo:** Certificar el runner persistente del `AutonomyEngine`, la cola durable de aprobaciones pendientes (`ADR-002`), la recuperación tras reinicio y apagado ordenado, la prevención de duplicados y la resiliencia bajo pruebas de caos.
2. **Alcance:** `AutonomyDaemonRunner` en `codigo/jarvis/runtime/`, persistencia SQLite WAL (`autonomy_pending_approvals`, `autonomy_circuit_state`, `autonomy_inflight_tasks`, `autonomy_cadence_state`, `autonomy_idempotency`), métricas de latencia real y batería de pruebas de caos.
3. **Requisitos obligatorios:**
   - Ciclo de vida gobernado (`INIT -> BOOTSTRAP_RECOVERY -> RUNNING -> DRAINING -> STOPPED`) y exclusión mutua de instancia única.
   - Cola durable de aprobaciones pendientes en SQLite WAL que **nunca convierte entradas `PENDING` en autorizaciones automáticas** tras reinicio o expiración.
   - Persistencia y recuperación exacta del estado de cadencia (`>= 300s` N2, `>= 900s` N3) y del circuit-breaker (`CLOSED -> OPEN -> HALF_OPEN -> CLOSED`) tras reinicio.
   - Manejo seguro de tareas interrumpidas (`is_mutating=True` nunca se re-ejecuta automáticamente; pasa a `INTERRUPTED_NEEDS_REVIEW`).
   - Apagado ordenado ante `SIGTERM`/`SIGINT` sin corrupción de SQLite (`PRAGMA integrity_check == ok`).
   - Batería reproducible de pruebas de caos (caída abrupta, contención WAL, partición de red, tormenta de ticks duplicados, reinicio con aprobaciones pendientes).
4. **Métricas y umbrales cuantitativos:**
   - Aprobaciones pendientes convertidas automáticamente en autorizaciones tras reinicio/timeout: **`0`**.
   - Ejecuciones duplicadas bajo tormenta de ticks o reinicios en ventana de 24h: **`0`**.
   - Tareas mutantes interrumpidas re-ejecutadas sin revisión humana: **`0`**.
   - Integridad SQLite tras cada prueba de caos (`PRAGMA integrity_check`): **`100% ok`**.
   - Latencia real de tick, recuperación y drenaje calibradas en `bench_autonomy_daemon_v1` (sobre SQLite WAL real en disco + los 5 escenarios de caos, incluyendo `proc.kill()` real durante tick mutante):
     - **`tick_duration_ms` (30 corridas sostenidas):** medido `P50 = 34.15 ms`, `P95 = 36.03 ms`, `P99 = 37.67 ms` → umbral calibrado **`P99 <= 100 ms`** (**PASS**).
     - **`recovery_duration_ms` (10 ciclos `BOOTSTRAP_RECOVERY`):** medido `P50 = 25.96 ms`, `P95 = 27.50 ms` → umbral calibrado **`P95 <= 100 ms`** (**PASS**).
     - **`drain_duration_ms` (10 ciclos `DRAINING -> STOPPED`):** medido `P50 = 16.29 ms`, `P95 = 18.22 ms` → umbral calibrado **`P95 <= 100 ms`** (**PASS**).
   - **Estado certificado `G15`:** **`PASS`** (validado en `tests/test_phase13_autonomy_daemon.py` y `tests/benchmarks/test_benchmark_autonomy_daemon_g15.py`; `PRAGMA integrity_check == ok` 100%, `ConstitutionValidator` 5/5 PASS y 0 ciclos DAG).
5. **Entorno de referencia:** Proceso Python dedicado en Windows/Linux con SQLite WAL en disco local, reloj controlable para pruebas de cadencia/caos y entorno de red simulable/aislable.
6. **Procedimiento de prueba reproducible:**
   1. Arrancar `AutonomyDaemonRunner` en modo N2/N3, encolar acciones no mutantes y mutantes (sin recibo `ADR-002`) y verificar bloqueo durable en `autonomy_pending_approvals`.
   2. Provocar terminación abrupta (`SIGKILL` / corte de subproceso) durante un tick activo y reiniciar el daemon.
   3. Verificar que: a) el estado `OPEN` del circuit-breaker y el último tick se conservan, b) ninguna aprobación `PENDING` se auto-aprueba, c) ninguna tarea mutante interrumpida se re-ejecuta, d) `PRAGMA integrity_check == ok`.
   4. Simular partición de red / error de backend (2 fallos consecutivos -> `OPEN` -> enfriamiento -> `HALF_OPEN` -> recuperación -> `CLOSED`).
   5. Enviar señal de apagado ordenado (`SIGTERM`/`SIGINT`) y verificar transición a `DRAINING -> STOPPED`, liberación del lock y reporte de métricas de latencia real.
7. **Evidencia exigida:** Reporte `pytest` de ciclo de vida + batería de 5 escenarios de caos, verificación `PRAGMA integrity_check == ok`, reporte de métricas `bench_autonomy_daemon_v1` y salida limpia de `ruff` + `ConstitutionValidator` + `0` ciclos DAG.
8. **Criterios de aprobación:** `100%` pruebas funcionales y de caos en `PASS`, `0` auto-aprobaciones, `0` duplicados, `0` corrupción SQLite y métricas `bench_autonomy_daemon_v1` registradas.
9. **Criterios de rechazo:** Cualquier mutación ejecutada sin `HumanApprovalReceipt`, reinicio que borre estado `OPEN` del circuit-breaker o permita ticks prematuros, corrupción de base SQLite, lockfile huérfano irrecuperable, o fuga de hilos/procesos tras `SIGTERM`.
10. **Dependencias y bloqueos:** Depende de **G11** y de la migración SQLite `v2 -> v3` controlada (`ADR-023`). Sus registros de aprobaciones alimentan la bandeja del Cockpit (**G14**).

---

# 4. Impacto sobre ADR Existentes y Plan de Armonización Posterior

| ADR Existente | Relación con Fase 13 | Acción Requerida en Etapas Posteriores |
| :--- | :--- | :--- |
| **`ADR-004`** | Complementado por `ADR-024` | Ampliar contrato de proveedores con descubrimiento local y streaming SSE con cancelación (Etapa 13.1). |
| **`ADR-012`** | Dependencia abierta de `ADR-026` | Resolver formalmente el estado *Pendiente* de autenticación Bearer/sesión HTTP/WS antes de certificar `G14` (Etapa 13.3). |
| **`ADR-021`** | Complementado por `ADR-027` | Documentar persistencia del circuit-breaker y cola durable de aprobaciones (Etapa 13.4). |
| **`ADR-022`** | Complementado por `ADR-024` y `ADR-026` | Incorporar contratos de streaming SSE y sub-endpoints de auditoría/aprobaciones bajo `/v1/intelligence/*` (Etapas 13.1 / 13.3). |
| **`ADR-023`** | Complementado por `ADR-025` y `ADR-027` | Definir migración SQLite `v2 -> v3` (campos HLC y tablas del daemon) respetando backup previo, rollback y replay de tombstones (Etapas 13.2 / 13.4). |

---

# Historial de Revisiones

| Versión | Fecha | Autor | Descripción |
| :--- | :--- | :--- | :--- |
| 1.0.0 | Diciembre 2026 | Héctor Gómez Carranza | Definición inicial de la matriz de compuertas G11–G15 para Fase 13.0 (pendiente de revisión arquitectónica; 0/5 certificadas). |
| 1.0.1 | Diciembre 2026 | Héctor Gómez Carranza | Aprobación formal de compuerta G11 (1/5 certificadas) y de ADR-024; G12–G15 permanecen en PENDIENTE. |
| 1.0.2 | Diciembre 2026 | Héctor Gómez Carranza | Certificación formal de compuerta G12 en PASS (2/5 certificadas) con línea base real de 20 corridas en caliente (`bench_local_runtime_v1`) sobre `gemma3:4b-it-qat` y `qwen3:8b`. |
| 1.0.3 | Diciembre 2026 | Héctor Gómez Carranza | Certificación formal de compuerta G13 en PASS (3/5 certificadas) con línea base calibrada de `bench_e2ee_sync_v1` (LAN/WS/HTTP, 10/100/1,000 deltas); G14–G15 permanecen en PENDIENTE. |
| 1.0.4 | Diciembre 2026 | Héctor Gómez Carranza | Certificación formal de compuerta G14 en PASS (4/5 certificadas) tras formalizar ADR-012, construir los 5 módulos WCAG AA del Cockpit (`next build` 0 errores) y ejecutar `bench_cockpit_ui_v1`; G15 permanece en PENDIENTE. |
| 1.0.5 | Diciembre 2026 | Héctor Gómez Carranza | Certificación formal de compuerta G15 en PASS (`5/5` certificadas — Fase 13 completa) tras superar los 5 escenarios de caos (incluido `proc.kill()` real) y calibrar `bench_autonomy_daemon_v1`. |

---

**Fin del documento**

**GATE-013 — Matriz Oficial de Compuertas G11–G15 (Fase 13)**
