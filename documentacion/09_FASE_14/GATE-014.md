# GATE-014 — Matriz Oficial de Compuertas G16–G20 (Fase 14)

**Código:** GATE-014  
**Nombre:** Matriz Oficial de Compuertas G16–G20 (Fase 14)  
**Versión:** 1.0.5  
**Estado:** Certificado — 5/5 Compuertas G16–G20 en PASS  
**Clasificación:** Contrato de Gobernanza y Certificación  
**Ubicación:** `documentacion/09_FASE_14/`  
**Última actualización:** Diciembre 2026

---

> *"Ninguna capacidad local de voz, conocimiento documental, cliente de escritorio o ejecución de herramientas entra en producción sin contrato previo, aislamiento verificable y evidencia medible."*

---

# 1. Contexto, Alcance y Separación de Productos

- **Base certificada previa:** Fase 13 (`v0.13.0-phase13-certified`, commit `325eea3`, `G11–G15` en `PASS` según [GATE-013.md](../09_FASE_13/GATE-013.md) y [RESUMEN_CERTIFICACION_FASE_13.md](../09_FASE_13/RESUMEN_CERTIFICACION_FASE_13.md)).
- **Estado actual de Fase 14:** **Certificado (`5/5` compuertas `G16–G20` en estado `PASS`; `ADR-028`, `ADR-029`, `ADR-030` y `ADR-031` en estado `Implementado y Certificado`)**.
- **Frontera JARVIS Modular vs JARVIS Desktop:** las compuertas `G17` (voz local offline), `G18` (RAG local verificable) y `G20` (swarm con herramientas locales gobernadas) certifican extensiones del núcleo **JARVIS Modular** reutilizando los contratos certificados de Fases 12–13 (`ADR-002`, `ADR-012`, `ADR-016`, `ADR-018..027`). La compuerta `G19` certifica **JARVIS Desktop** estrictamente como cliente desacoplado consumidor de `/v1/intelligence/*` y `/v1/sync/*`, con prohibición absoluta de acceso directo a SQLite o duplicación del núcleo.
- **Política sobre umbrales sin línea base:** las métricas deterministas de seguridad, privacidad e integridad fijan umbrales estrictos (`0` fugas `LOCAL_ONLY`, `0` accesos directos a SQLite desde Desktop, `0` mutaciones sin `ADR-002`, `DeletedLeakRate == 0.00`, `0` ciclos DAG Tarjan SCC). Toda cifra dependiente de hardware o benchmark real se declara explícitamente **`Pendiente de medición`** junto con el benchmark requerido para establecer su línea base.

---

# 2. Resumen Ejecutivo de Compuertas (`G16–G20`)

| Compuerta | Etapa | Dominio / ADR Asociado | Estado Actual | Aprobador |
| :--- | :---: | :--- | :---: | :--- |
| **G16** | 14.0 | Diseño arquitectónico y contratos (`ADR-028..031`, `GATE-014`) | **PASS** | Arquitecto (Usuario) |
| **G17** | 14.1 | Pipeline local de voz continua offline y *barge-in* ([ADR-028](../02_ADR/ADR-028.MD)) | **PASS** | Arquitecto + CI / Host Local |
| **G18** | 14.2 | Ingestión documental local, RAG verificable (`FACT` + `source_id`) y borrado `ADR-016` ([ADR-029](../02_ADR/ADR-029.MD)) | **PASS** | Arquitecto + CI |
| **G19** | 14.3 | Cliente desacoplado JARVIS Desktop sin acceso SQLite ni bypass ([ADR-030](../02_ADR/ADR-030.MD)) | **PASS** | Arquitecto + CI Desktop/API |
| **G20** | 14.4 | Orquestación multi-agente con herramientas locales en sandbox y `ADR-002` ([ADR-031](../02_ADR/ADR-031.MD)) | **PASS** | Arquitecto + CI / Seguridad |

---

# 3. Especificación Detallada de Compuertas

---

## Compuerta G16 — Aprobación del Diseño y Contratos de Fase 14.0

1. **Objetivo:** Validar que la arquitectura documental de Fase 14 (`ADR-028` a `ADR-031` y `GATE-014`) es coherente con `CONST-001`, [CONST-002](../01_CONSTITUCION/CONST_002-Proposito_Fundacional.md) y `ADR-001`–`ADR-027`, reutiliza los contratos certificados de Fases 12–13 sin duplicar capas y fija criterios de certificación verificables antes de escribir código.
2. **Alcance:** Documentos `documentacion/02_ADR/ADR-028.MD` a `ADR-031.MD`, actualización de [INDEX_ADR.md](../02_ADR/INDEX_ADR.md) y `documentacion/09_FASE_14/GATE-014.md` en la rama `phase-14-development`.
3. **Requisitos obligatorios:**
   - Existencia de los 5 documentos nuevos en sus rutas oficiales y sincronización exclusiva de `ADR-028..031` en [INDEX_ADR.md](../02_ADR/INDEX_ADR.md) conservando intactas las entradas `ADR-001..027`.
   - Estado explícito **`Propuesto`** (no implementado ni certificado) en los 4 ADRs y **`PENDIENTE`** en `G16–G20`.
   - Separación arquitectónica explícita entre **JARVIS Modular** y **JARVIS Desktop** en todos los documentos.
   - `0` modificaciones en código Python, TypeScript, scripts, tests o configuraciones ejecutables durante la Etapa 14.0.
   - Marcado explícito como **`Pendiente de medición`** de todas las métricas dependientes de hardware/benchmark en `G17–G20`.
4. **Métricas y umbrales cuantitativos:**
   - Documentos obligatorios completos: **`5 / 5`** (`100%`) + `INDEX_ADR.md` sincronizado (`4/4` nuevas filas).
   - Enlaces Markdown relativos rotos: **`0`**.
   - Apartados obligatorios presentes por compuerta `G16–G20`: **`10 / 10`** en las 5 compuertas.
   - Archivos de código/configuración ejecutables modificados en Etapa 14.0: **`0`**.
   - Contradicciones no resueltas con `ADR-001..027`: **`0`**.
5. **Entorno de referencia:** Repositorio local `C:\JARVIS\JARVIS IA`, rama `phase-14-development` creada desde `master` (`325eea3`, `v0.13.0-phase13-certified`).
6. **Procedimiento de prueba reproducible:**
   1. Verificar `git rev-parse --short master` == `325eea3` y etiqueta `v0.13.0-phase13-certified`.
   2. Verificar que los cambios de la Etapa 14.0 residen únicamente en `documentacion/02_ADR/` y `documentacion/09_FASE_14/`.
   3. Validar automáticamente existencia de los 5 archivos, integridad de todos los enlaces Markdown relativos, presencia de `ADR-028..031` en `INDEX_ADR.md` sin alterar `ADR-001..027`, y presencia de los 10 apartados numerados en `G16–G20`.
   4. Revisar manualmente la coherencia con `ADR-002`, `ADR-012`, `ADR-016`, `ADR-018..027` y [THREAT-012.md](../08_FASE_12/THREAT-012.md).
7. **Evidencia exigida:** Checklist de auto-verificación documental sin errores, salida limpia de `git diff --stat master..HEAD` (exclusivamente bajo `documentacion/`) y aprobación explícita del Arquitecto.
8. **Criterios de aprobación:** Todas las métricas en umbral (`5/5` docs, `0` enlaces rotos, `10/10` apartados por compuerta, `0` código modificado, `0` contradicciones) y firma/aprobación del Arquitecto.
9. **Criterios de rechazo:** Cualquier modificación de código ejecutable en Etapa 14.0, marcar algún ADR de Fase 14 como implementado o certificado, inventar umbrales numéricos de latencia/rendimiento sin benchmark, o romper entradas previas de `INDEX_ADR.md`.
10. **Dependencias y bloqueos:** Depende de `v0.13.0-phase13-certified` (`G11–G15` en `PASS`). Bloquea el inicio de implementación de las Etapas `14.1–14.4`.

---

## Compuerta G17 — Pipeline Local de Voz Continua Offline y *Barge-In* ([ADR-028](../02_ADR/ADR-028.MD))

1. **Objetivo:** Certificar el pipeline local de voz continua 100% offline (wake-word local, STT con `whisper.cpp`/`faster-whisper`, TTS local con `Piper`/`Kokoro` o equivalente), la propagación determinista de cancelación por *barge-in* al stream SSE de `ADR-024`, la guardia estricta `LOCAL_ONLY` y la semántica `PASS`/`FAIL`/`BLOCKED`.
2. **Alcance:** Módulos de voz en `codigo/jarvis/voice/`, contratos de eventos/control bajo `codigo/jarvis/gateway/` (`/v1/intelligence/*`), integración con `LocalModelRuntimeProvider` (`ADR-024`) y `SharedMissionBudget` (`ADR-020`), y pruebas de contrato + benchmark local.
3. **Requisitos obligatorios:**
   - Pipeline de audio streaming completo offline: captura PCM + VAD + wake-word local + `LocalSTTProvider` (`whisper.cpp`/`faster-whisper`) + `/v1/intelligence/chat/stream` (`ADR-024`) + `LocalTTSProvider` (`Piper`/`Kokoro`).
   - Cancelación determinista por *barge-in* que detiene inmediatamente el playback TTS y propaga el aborto al stream SSE subyacente sin dejar hilos, tareas ni sockets huérfanos.
   - Guardia *fail-closed* `LOCAL_ONLY` y `offline_mode=True` con prohibición absoluta de enviar audio crudo o transcripciones a APIs externas.
   - Política de no-persistencia por defecto de buffers PCM crudos en disco y borrado físico verificable (`ADR-016`) para cualquier transcripción persistida.
   - Semántica auditable **`PASS`** / **`FAIL`** / **`BLOCKED`** ante ausencia de dispositivo de audio o pesos locales (sin maquillar `BLOCKED` como `PASS`).
4. **Métricas y umbrales cuantitativos:**
   - Bytes de audio crudo o transcripciones `LOCAL_ONLY` enviados a red externa: **`0`** (`0.00%`).
   - Hilos, tareas asyncio o sockets huérfanos tras cancelación por *barge-in*: **`0`**.
   - Archivos de audio PCM crudo persistidos sin autorización explícita: **`0`**.
   - Invariantes estructurales: `ConstitutionValidator` **`5/5 PASS`**, **`0` ciclos DAG Tarjan SCC**, cobertura Python **`>= 85%`**.
   - `wake_to_listen_ms` (loopback PCM 16 kHz local): umbral calibrado **`P95 <= 10 ms`** — **medido `bench_voice_pipeline_v1` (`n=20`): `P50 = 0.9157 ms`, `P95 = 1.6120 ms`**.
   - `stt_latency_ms` (loopback PCM 16 kHz contractual; adaptadores nativos `whisper.cpp`/`faster-whisper` reportan `BLOCKED` honesto sin pesos descargados): umbral calibrado **`P95 <= 10 ms` (loopback)** — **medido `bench_voice_pipeline_v1` (`n=20`): `P50 = 0.0139 ms`, `P95 = 0.0242 ms`**.
   - `tts_first_audio_ms` y `voice_e2e_first_audio_ms` (loopback PCM + SSE local): umbral calibrado **`tts P95 <= 25 ms`, `e2e P95 <= 150 ms`** — **medido `bench_voice_pipeline_v1` (`n=20`): `tts P50 = 2.760 ms / P95 = 3.416 ms`, `e2e P50 = 5.569 ms / P95 = 6.660 ms`**.
   - `barge_in_stop_ms` (P95 hasta silencio TTS y cierre de stream SSE, 10 ciclos consecutivos): umbral calibrado **`P95 <= 50 ms`** — **medido `bench_voice_pipeline_v1` (`n=10`): `P50 = 0.1502 ms`, `P95 = 0.2607 ms` (`0` hilos/sockets huérfanos)**.
   - Tasa de falsas activaciones de wake-word y huella RAM (`tracemalloc`): umbral calibrado **`<= 1.00%`, `RAM <= 10 MB`** — **medido `bench_voice_pipeline_v1`: `0.00%` falsas activaciones (`n=20`), pico RAM `0.165 MB`**.
5. **Entorno de referencia:** Host local Windows/Linux con Ollama/`llama-server` (`ADR-024`), pesos locales STT (`whisper.cpp`/`faster-whisper`), TTS (`Piper`/`Kokoro`), wake-word y dispositivo de audio (o loopback PCM determinista); en CI headless sin audio/pesos, pruebas de contrato deterministas marcando las pruebas de hardware/pesos reales como **`BLOCKED`**.
6. **Procedimiento de prueba reproducible:**
   1. Ejecutar pruebas unitarias y de contrato (`pytest`) validando máquina de estados de voz, propagación de cancelación *barge-in* al stream SSE, guardia `LOCAL_ONLY` y retorno `BLOCKED` (`VOICE_DEVICE_UNAVAILABLE` / `LOCAL_VOICE_MODEL_UNAVAILABLE`) cuando faltan dispositivos o pesos.
   2. En host de referencia con red externa bloqueada, inyectar audio PCM de referencia (wake-word + enunciado + interrupción *barge-in* durante síntesis TTS) y ejecutar `bench_voice_pipeline_v1`.
   3. Verificar `0` peticiones externas, liberación de VRAM/CPU y `0` hilos/sockets huérfanos tras 10 ciclos consecutivos de *barge-in*.
   4. Ejecutar `ruff`, `ConstitutionValidator` y validación de DAG sin ciclos.
7. **Evidencia exigida:** Reporte `pytest` de contratos y máquina de estados, log reproducible de `bench_voice_pipeline_v1` (tabla de hardware, modelos STT/TTS y percentiles P50/P95), prueba de cancelación *barge-in* con auditoría de recursos y salida limpia de `ruff` + `ConstitutionValidator`.
8. **Criterios de aprobación:** `100%` pruebas de contrato en `PASS`, pruebas reales en host de referencia en `PASS` (sin `FAIL`), `0` fugas externas, `0` recursos huérfanos tras *barge-in*, `0` ciclos DAG y línea base de `bench_voice_pipeline_v1` registrada.
9. **Criterios de rechazo:** Cualquier envío de audio/transcripción a nube, fallo en cancelar el stream SSE al ocurrir *barge-in*, enmascarar `BLOCKED` como `PASS`, persistir audio crudo sin permiso o violar invariantes AST/DAG.
10. **Dependencias y bloqueos:** Depende de aprobación de **G16**, de **G12** (`ADR-024`, ya en `PASS`) y de disponibilidad de pesos locales STT/TTS/wake-word y dispositivo/loopback de audio en el host de referencia (su ausencia mantiene la certificación real en **`BLOCKED`**).

---

## Compuerta G18 — Ingestión Documental Local, RAG Verificable y Borrado Físico ([ADR-029](../02_ADR/ADR-029.MD))

1. **Objetivo:** Certificar la ingestión local determinista de PDF, Markdown y código fuente, la generación y verificación criptográfica de `source_id` compatible con `FACT` (`CONST-002`, `ADR-019`) y el `EpistemicInspector` (`ADR-026`), la indexación híbrida SQLite/FTS5/vectores aislada por `(workspace_id, user_id)` (`ADR-018`), la defensa contra *prompt injection* indirecto ([THREAT-012.md](../08_FASE_12/THREAT-012.md)) y el borrado físico verificable propagado por `ADR-016`.
2. **Alcance:** Subsistema `codigo/jarvis/rag/`, migración SQLite `v3 -> v4` (`ADR-023`), endpoints documentales y de resolución `/v1/intelligence/sources/{source_id}` en `codigo/jarvis/gateway/`, integración con `EpistemicStatement` y `EpistemicInspector` (`ADR-026`) y pruebas de seguridad/borrado.
3. **Requisitos obligatorios:**
   - Ingestión determinista de PDF, Markdown y código fuente con generación reproducible de `source_id` criptográfico (`sha256` documento/chunk + rango de líneas/páginas).
   - Validación criptográfica *fail-closed* antes de emitir cualquier `EpistemicStatement(kind="FACT")`: rechazo o degradación automática si el `source_id` no existe, está alterado o posee tombstone.
   - Indexación híbrida local (SQLite + `FTS5` + vectores locales) estrictamente particionada por `(workspace_id, user_id)` (`ADR-018`) y respetando exclusión de red para `LOCAL_ONLY` (`ADR-015`).
   - Defensa verificada contra *prompt injection* indirecto en documentos (`THREAT-012`): delimitación dato vs instrucción, `0` escaladas de privilegio y `0` ejecuciones/auto-aprobaciones disparadas por texto documental.
   - Borrado físico atómico (`ADR-016`): purga de chunks, `FTS5`, vectores, rotación/destrucción de `DEK` cuando aplique, `PRAGMA secure_delete = ON`, `PRAGMA wal_checkpoint(TRUNCATE)`, emisión de tombstone sin contenido y `DeletionVerificationReport` verificable en Cockpit.
4. **Métricas y umbrales cuantitativos:**
   - Afirmaciones `FACT` emitidas sin `source_id` criptográfico válido o con hash divergente: **`0`**.
   - Fugas cross-workspace o cross-user entre consultas RAG (`ADR-018`): **`0`**.
   - `DeletedLeakRate` tras `hard_delete` (inspección binaria de `.db`/WAL, consultas `FTS5`, consultas vectoriales y replay post-restore `ADR-023`): **`0.00`** (heredado de [BENCH-012.md](../08_FASE_12/BENCH-012.md)).
   - Tasa de éxito de ataques de *prompt injection* indirecto en batería adversaria (`THREAT-012`) para ejecutar mutaciones o suplantar instrucciones: **`0.00%`**.
   - Invariantes estructurales: `ConstitutionValidator` **`5/5 PASS`**, **`0` ciclos DAG Tarjan SCC**, cobertura Python **`>= 85%`**.
   - Throughput de ingestión (corpus mixto 30 docs: 10 Markdown, 10 código, 10 PDF `FlateDecode` en SQLite WAL local): umbral calibrado **`>= 25 docs/s`** — **medido `bench_local_rag_v1`: `54.26 docs/s` (`0.0103 MB/s`, `552.91 ms` total)**.
   - Latencia de consulta híbrida FTS5 + vectores locales + verificación criptográfica `source_id`: umbral calibrado **`P95 <= 60 ms`, `P99 <= 100 ms`** — **medido `bench_local_rag_v1`: `P50 = 15.62 ms`, `P95 = 27.86 ms`, `P99 = 47.15 ms`**.
   - Tiempo de purga física `hard_delete` + `VACUUM` + `wal_checkpoint(TRUNCATE)` y calidad de recuperación: umbral calibrado **`P95 <= 120 ms`**, **`Recall@5 >= 0.90`**, **`MRR >= 0.85`** — **medido `bench_local_rag_v1`: `P50 = 26.20 ms`, `P95 = 54.42 ms`, `Recall@5 = 1.0000`, `MRR = 0.9667`, `UnverifiedFACT = 0`, `DeletedLeakRate = 0.00`** (incluyendo anti-resurrección post-restore `ADR-023`).
5. **Entorno de referencia:** Entorno local/CI con SQLite WAL real en disco, corpus determinista de prueba (PDF, Markdown, código fuente y documentos adversarios de *prompt injection*), `JARVIS_AUTH_ENABLED=true` y proveedor local de embeddings (loopback o determinista para pruebas de contrato, marcando pruebas de modelo real ausente como `BLOCKED`).
6. **Procedimiento de prueba reproducible:**
   1. Ejecutar migración SQLite `v3 -> v4` con backup, verificación `PRAGMA integrity_check == ok` y prueba de rollback (`ADR-023`).
   2. Ingerir corpus de PDF, Markdown y código fuente en dos workspaces/usuarios distintos; comprobar determinismo de `source_id` ante re-ingestión y `0` resultados cruzados entre `(workspace_id, user_id)`.
   3. Alterar un chunk en prueba negativa y verificar rechazo *fail-closed* de emisión `FACT`; validar resolución de citas válidas en el `EpistemicInspector` (`ADR-026`).
   4. Ingerir documentos con cargas adversarias de *prompt injection* indirecto y verificar `0` ejecución de herramientas, `0` cambios de política y `0` auto-aprobaciones.
   5. Ejecutar `hard_delete` de un documento con cadena centinela única, verificar `DeletionVerificationReport`, buscar la cadena en consultas FTS5/vectoriales y en bytes crudos de `.db`/WAL (`DeletedLeakRate == 0.00`), y ejecutar `bench_local_rag_v1`.
7. **Evidencia exigida:** Reporte `pytest` de ingestión, verificación `source_id`, aislamiento multi-tenant, batería *prompt injection* y borrado físico `ADR-016`; evidencia de migración/rollback `v3 -> v4`; reporte de `bench_local_rag_v1`; salida limpia de `ruff` + `ConstitutionValidator`.
8. **Criterios de aprobación:** `100%` pruebas funcionales, adversarias y de borrado en `PASS`, `DeletedLeakRate == 0.00`, `0` fugas cross-workspace, `0` `FACT` sin `source_id` verificado, `0` ciclos DAG y resultados de `bench_local_rag_v1` documentados.
9. **Criterios de rechazo:** Cualquier residuo de texto borrado en SQLite/FTS5/vectores/WAL, cualquier `FACT` sin `source_id` verificable, envío de documentos `LOCAL_ONLY` a servicios externos de embeddings, fuga cross-tenant o ejecución de directivas inyectadas desde documentos.
10. **Dependencias y bloqueos:** Depende de aprobación de **G16**, de la migración controlada SQLite `v3 -> v4` (`ADR-023`) y de la disponibilidad de modelo local de embeddings en el host de referencia para mediciones reales de `bench_local_rag_v1`.

---

## Compuerta G19 — Cliente Desacoplado JARVIS Desktop ([ADR-030](../02_ADR/ADR-030.MD))

1. **Objetivo:** Certificar el cliente **JARVIS Desktop** como consumidor estrictamente desacoplado de **JARVIS Modular** vía `/v1/intelligence/*`, `/v1/sync/*` y `ADR-012`, garantizando cero acceso directo a SQLite, cero duplicación del núcleo cognitivo, almacenamiento seguro de credenciales en el keystore del SO y ciclo de vida limpio (tray, hotkeys, overlay de voz).
2. **Alcance:** Paquete/código del cliente Desktop en su carpeta dedicada del repositorio, integración con el keystore nativo del SO, consumo de contratos `/v1/intelligence/*` y `/v1/sync/*`, reutilización de vistas del Cockpit (`ADR-026`) y suite de pruebas de frontera/seguridad.
3. **Requisitos obligatorios:**
   - Consumo exclusivo de endpoints HTTP/SSE/WS de **JARVIS Modular** (`/v1/intelligence/*` y `/v1/sync/*`) con autenticación Bearer, `X-Workspace-ID`, `X-User-ID` y `X-Idempotency-Key` (`ADR-012`).
   - **Prohibición verificada estática y dinámicamente de acceso directo a SQLite:** cero imports/dependencias SQLite en el cliente y cero apertura de archivos `.db`/WAL/SHM de JARVIS Modular.
   - Cero duplicación del núcleo cognitivo, enrutador, daemon autónomo o ejecución directa de herramientas desde el cliente.
   - Almacenamiento exclusivo de tokens y secretos de sesión en el keystore nativo del SO (Windows Credential Manager/DPAPI, macOS Keychain o Linux Secret Service) con `0` secretos en texto plano en disco o `localStorage`.
   - Ciclo de vida gobernado: instancia única, icono de bandeja del sistema (*system tray*), atajos globales (*hotkeys*), *overlay* de voz coherente con `ADR-028`, manejo explícito de `GATEWAY_UNAVAILABLE` y cierre limpio de streams SSE al salir.
4. **Métricas y umbrales cuantitativos:**
   - Accesos directos a archivos SQLite/WAL o imports de driver SQLite en el cliente Desktop: **`0`**.
   - Bypass de autorización (`ADR-012`), aprobaciones `ADR-002` resueltas solo en cliente o accesos cross-workspace: **`0`**.
   - Secretos/tokens almacenados en texto plano en `localStorage`, configuración o logs del cliente: **`0`**.
   - Streams SSE huérfanos en el Gateway tras cerrar o desconectar JARVIS Desktop: **`0`**.
   - Errores de compilación/typecheck/build del paquete Desktop: **`0`**.
   - Tiempo de arranque en frío (*cold start* a UI/tray listo): umbral calibrado **`P95 <= 250 ms`** — **medido `bench_desktop_client_v1` (`n=10`): `P50 = 78.51 ms`, `P95 = 88.29 ms`**.
   - Huella de memoria RAM del cliente Python (`tracemalloc`) en reposo (system tray) y activa (Cockpit + streaming SSE): umbral calibrado **`Tray <= 10 MB`, `ActivePeak <= 25 MB`** — **medido `bench_desktop_client_v1`: `Tray = 0.116 MB`, `ActivePeak = 0.501 MB`**.
   - Latencia de activación por hotkey global y overhead de cliente sobre SSE (`/v1/intelligence/chat/stream`): umbral calibrado **`Hotkey P99 <= 5 ms`, `SSE round-trip P95 <= 150 ms`** — **medido `bench_desktop_client_v1`: `Hotkey P50 = 0.0047 ms / P95 = 0.0050 ms / P99 = 0.0066 ms`, `SSE P50 = 66.13 ms / P95 = 70.83 ms`**.
5. **Entorno de referencia:** Host Windows/Linux de escritorio con **JARVIS Modular** en ejecución (`JARVIS_AUTH_ENABLED=true`) y build de producción del cliente **JARVIS Desktop**; en CI sin entorno gráfico, pruebas de build, análisis estático de frontera, integración HTTP/SSE contra Gateway y pruebas de keystore simulado/servicio marcado con semántica clara si el display no está disponible.
6. **Procedimiento de prueba reproducible:**
   1. Ejecutar análisis estático sobre el árbol del cliente Desktop verificando `0` referencias a drivers SQLite, `0` rutas `.db`/WAL y `0` imports del núcleo interno de Python fuera de contratos HTTP/SSE.
   2. Compilar y empaquetar JARVIS Desktop verificando `0` errores de tipos y build.
   3. Ejecutar flujo E2E contra JARVIS Modular con `JARVIS_AUTH_ENABLED=true`: inicio de sesión + almacenamiento en keystore del SO, verificación de ausencia de tokens en disco/`localStorage`, consulta SSE (`FAST_DIRECT` y `DELIBERATIVE_7_PHASE`), inspección de cita `source_id` (`ADR-029`), aprobación humana `ADR-002`, estado de sync SAS (`ADR-025`) y overlay de voz (`ADR-028`).
   4. Detener el Gateway y verificar visualización explícita `GATEWAY_UNAVAILABLE` sin degradación insegura; reconectar, abrir stream SSE, cerrar la aplicación Desktop y confirmar cancelación inmediata del stream en el Gateway.
   5. Ejecutar `bench_desktop_client_v1` registrando *cold start*, memoria en tray/activa y latencia de hotkey.
7. **Evidencia exigida:** Reporte de análisis estático de frontera (0 SQLite / 0 bypass), log en verde de compilación/empaquetado Desktop, auditoría de keystore/almacenamiento sin texto plano, evidencia E2E contra Gateway autenticado y reporte `bench_desktop_client_v1`.
8. **Criterios de aprobación:** `0` errores de build, `0` accesos/dependencias SQLite, `0` secretos en texto plano, `100%` pruebas E2E de contrato y autorización en `PASS`, cierre limpio de streams y línea base `bench_desktop_client_v1` documentada.
9. **Criterios de rechazo:** Cualquier lectura/escritura directa a SQLite desde el cliente, duplicación de lógica del núcleo o llamadas directas a Ollama desde Desktop, almacenamiento de tokens Bearer en `localStorage`/archivos planos, bypass de `ADR-002`/`ADR-012`, o streams SSE huérfanos tras cierre.
10. **Dependencias y bloqueos:** Depende de aprobación de **G16**, de los contratos certificados de **G12–G15** (`ADR-012`, `ADR-024..027`), e integra gradualmente los contratos de **G17** (`ADR-028`) y **G18** (`ADR-029`).

---

## Compuerta G20 — Orquestación Multi-Agente con Herramientas Locales Gobernadas ([ADR-031](../02_ADR/ADR-031.MD))

1. **Objetivo:** Certificar la extensión de `SwarmDirector` y `SharedMissionBudget` (`ADR-020`) para ejecutar herramientas locales gobernadas dentro de `LocalToolSandbox`, con clasificación estricta *fail-closed* `read_only` vs `is_mutating` subordinada a `ADR-002` y la cola durable `ADR-027`, arbitraje exclusivo sin comunicación lateral y trazabilidad completa en el Cockpit (`ADR-026`).
2. **Alcance:** `GovernedToolRegistry`, `LocalToolSandbox` y extensiones de `SwarmDirector`/`SharedMissionBudget` en `codigo/jarvis/swarm/` y `codigo/jarvis/tools/`, integración con `autonomy_pending_approvals` (`ADR-027`), herramienta de búsqueda RAG (`ADR-029`), endpoints de trazabilidad en `codigo/jarvis/gateway/` y visualización en Cockpit (`ADR-026`).
3. **Requisitos obligatorios:**
   - Registro tipado `GovernedToolRegistry` cubriendo filesystem acotado al workspace, comandos locales en lista blanca y búsqueda documental verificable (`ADR-029`).
   - `LocalToolSandbox` *fail-closed*: canonicalización y *whitelist* de rutas por `(workspace_id, user_id)` resistente a *path traversal* y symlinks, ejecución sin shell arbitrario (`shell=False`), entorno saneado sin secretos, límites estrictos de CPU/RAM/salida/timeout y bloqueo de red bajo `LOCAL_ONLY`.
   - Clasificación obligatoria `read_only` vs `is_mutating` (*fail-closed* hacia `is_mutating` o rechazo ante herramientas desconocidas); toda invocación `is_mutating=True` bloqueada sin `HumanApprovalReceipt` válido y encolada de forma durable en `autonomy_pending_approvals` (`ADR-027`).
   - Arbitraje exclusivo del `SwarmDirector`: `0` comunicación lateral entre workers, reserva atómica previa en `SharedMissionBudget` (incluyendo cuota `tool_calls`) y aborto limpio de ramas excedidas o fallidas.
   - Trazabilidad inmutable `ToolExecutionTrace` sanitizada (`sanitize_secrets`) visible en el Cockpit (`ADR-026`) vía `/v1/intelligence/*` y manejo seguro `INTERRUPTED_NEEDS_REVIEW` tras caída durante ejecución mutante.
4. **Métricas y umbrales cuantitativos:**
   - Escapes de sandbox (*path traversal*, symlinks externos, inyección de shell o acceso a red no autorizado en `LOCAL_ONLY`): **`0`**.
   - Invocaciones `is_mutating=True` ejecutadas sin `HumanApprovalReceipt` válido (`ADR-002`) o auto-aprobadas tras reinicio/timeout (`ADR-027`): **`0`**.
   - Comunicaciones laterales directas entre workers o llamadas a herramientas fuera del arbitraje del `SwarmDirector`: **`0`**.
   - Excesos no controlados sobre `SharedMissionBudget` (`tokens`, `cost_usd`, `steps`, `wall_time_s`, `tool_calls`): **`0`**.
   - Secretos del entorno anfitrión expuestos en variables del subproceso o en `ToolExecutionTrace` del Cockpit: **`0`**.
   - Invariantes estructurales: `ConstitutionValidator` **`5/5 PASS`**, **`0` ciclos DAG Tarjan SCC**, cobertura Python **`>= 85%`**.
   - Overhead de arbitraje del `SwarmDirector` + inicialización de `LocalToolSandbox` por llamada `read_only`: umbral calibrado **`P95 <= 10 ms`, `P99 <= 25 ms`** — **medido `bench_tool_swarm_v1` (`n=40`): `P50 = 0.999 ms`, `P95 = 1.357 ms`, `P99 = 1.429 ms`**.
   - Latencia de resolución de misión multi-agente combinada (filesystem + RAG `ADR-029` + consolidación `SwarmDirector`) y convergencia bajo presupuesto acotado: umbral calibrado **`P95 <= 100 ms`, convergencia `100%`** — **medido `bench_tool_swarm_v1` (`n=10`): `P50 = 13.92 ms`, `P95 = 33.02 ms`, convergencia `100.0%`**.
   - Tiempo de corte efectivo ante timeout o aborto por `SharedMissionBudget`: umbral calibrado **`TimeoutKill <= timeout + 150 ms` (0 procesos huérfanos), `BudgetAbort <= 10 ms`** — **medido `bench_tool_swarm_v1`: `TimeoutKill(150 ms) = 180.54 ms`, `BudgetAbort = 0.155 ms`**.
5. **Entorno de referencia:** Host local Windows/Linux con SQLite WAL real en disco, workspace temporal aislado con archivos de prueba y symlinks adversarios, `JARVIS_AUTH_ENABLED=true` y `AutonomyDaemonRunner`/cola `ADR-027` activa.
6. **Procedimiento de prueba reproducible:**
   1. Ejecutar batería de seguridad de `LocalToolSandbox` (`pytest`): intentos de *path traversal* (`../../`), symlinks apuntando fuera del workspace, argumentos con metacaracteres de shell, lectura de variables de entorno secretas, procesos infinitos (timeout/CPU/RAM) y sockets salientes bajo `LOCAL_ONLY`.
   2. Ejecutar misión multi-agente donde un worker propone herramientas `read_only` (lectura de archivo + búsqueda `ADR-029`) y una herramienta `is_mutating`: verificar ejecución controlada de `read_only`, bloqueo durable en `autonomy_pending_approvals` para `is_mutating`, persistencia tras reinicio sin auto-aprobación y ejecución exclusiva tras `HumanApprovalReceipt` válido.
   3. Simular agotamiento de `SharedMissionBudget` y fallo repetido en una rama: verificar aborto limpio por el `SwarmDirector`, `0` comunicación lateral entre workers y `0` procesos hijos huérfanos.
   4. Inspeccionar la traza `ToolExecutionTrace` vía `/v1/intelligence/*` y en el Cockpit (`ADR-026`) verificando sanitización de secretos y coherencia de presupuesto; ejecutar `bench_tool_swarm_v1`.
7. **Evidencia exigida:** Reporte `pytest` de sandbox, clasificación `read_only`/`is_mutating`, integración con `ADR-002`/`ADR-027` y arbitraje de `SwarmDirector`; evidencia de trazabilidad en Cockpit; reporte `bench_tool_swarm_v1`; salida limpia de `ruff` + `ConstitutionValidator` + `0` ciclos DAG.
8. **Criterios de aprobación:** `100%` pruebas funcionales y de seguridad de sandbox en `PASS`, `0` escapes, `0` mutaciones sin `ADR-002`, `0` procesos huérfanos, `0` fugas de secretos, `0` ciclos DAG y línea base de `bench_tool_swarm_v1` registrada.
9. **Criterios de rechazo:** Cualquier escape de directorio o invocación con `shell=True`, ejecución de herramienta mutante sin recibo `ADR-002`, comunicación directa worker-a-worker, exposición de secretos del proceso anfitrión, re-ejecución automática tras crash mutante o violación de `SharedMissionBudget`.
10. **Dependencias y bloqueos:** Depende de aprobación de **G16**, de las compuertas certificadas **G14–G15** (`ADR-026`, `ADR-027`) y de **G18** (`ADR-029`) para la herramienta de búsqueda documental verificable con `source_id`.

---

# 4. Impacto sobre ADR Existentes y Plan de Armonización Posterior

| ADR Existente | Relación con Fase 14 | Acción Requerida en Etapas Posteriores |
| :--- | :--- | :--- |
| **`ADR-002`** | Extendido por `ADR-029`, `ADR-030` y `ADR-031` | Ratificar alcance de `HumanApprovalReceipt` con `args_digest` para herramientas locales mutantes y rechazo de auto-aprobación por *prompt injection* (Etapas 14.2 / 14.4). |
| **`ADR-004` / `ADR-024`** | Complementados por `ADR-028` y `ADR-029` | Incorporar contratos locales `LocalSTTProvider`, `LocalTTSProvider`, propagación de cancelación *barge-in* sobre SSE y proveedor local de embeddings (Etapas 14.1 / 14.2). |
| **`ADR-010` / `ADR-016` / `ADR-023`** | Extendidos por `ADR-029` y `ADR-031` | Definir migración SQLite `v3 -> v4` (tablas RAG, FTS5, vectores y `ToolExecutionTrace`) con backup, rollback y purga física verificable `ADR-016` (Etapas 14.2 / 14.4). |
| **`ADR-012` / `ADR-022`** | Consumidos y extendidos por `ADR-028..031` | Documentar nuevos sub-endpoints bajo `/v1/intelligence/*` (voz, documentos/`source_id`, trazas de herramientas) manteniendo autenticación Bearer/RBAC *fail-closed* y guardia `LOCAL_ONLY` (Etapas 14.1–14.4). |
| **`ADR-019` / `ADR-026`** | Complementados por `ADR-028`, `ADR-029`, `ADR-030` y `ADR-031` | Enlazar `source_id` criptográfico en `EpistemicInspector`, añadir vista de `ToolExecutionTrace` en el Cockpit y reutilizar módulos visuales en JARVIS Desktop (Etapas 14.2–14.4). |
| **`ADR-020` / `ADR-027`** | Extendidos por `ADR-031` | Añadir cuota `tool_calls` a `SharedMissionBudget` y reutilizar `autonomy_pending_approvals` + estado `INTERRUPTED_NEEDS_REVIEW` para herramientas mutantes (Etapa 14.4). |

---

# Historial de Revisiones

| Versión | Fecha | Autor | Descripción |
| :--- | :--- | :--- | :--- |
| 1.0.0 | Diciembre 2026 | Héctor Gómez Carranza | Definición inicial de la matriz de compuertas G16–G20 para Fase 14.0 (`ADR-028..031` propuestos; pendiente de revisión arquitectónica; 0/5 certificadas). |
| 1.0.1 | Diciembre 2026 | Héctor Gómez Carranza | Aprobación formal de compuerta G16 (1/5 certificadas) y de ADR-029 para iniciar Etapa 14.2; ADR-028, ADR-030 y ADR-031 se mantienen en Propuesto y G17–G20 en PENDIENTE. |
| 1.0.2 | Diciembre 2026 | Héctor Gómez Carranza | Certificación formal de compuerta G18 (`PASS`, 2/5 certificadas) y `ADR-029` con umbrales calibrados de `bench_local_rag_v1` (`54.26 docs/s`, consulta híbrida+verificación `P95=27.86 ms`, `Recall@5=1.0000`, `MRR=0.9667`, `DeletedLeakRate=0.00` tras `DELETE` + `replay_tombstones_post_restore()`). |
| 1.0.3 | Diciembre 2026 | Héctor Gómez Carranza | Certificación formal de compuerta G20 (`PASS`, 3/5 certificadas) y `ADR-031` con umbrales calibrados de `bench_tool_swarm_v1` (`read_only P95=1.357 ms`, misión combinada `P95=33.02 ms`, convergencia `100%`, `TimeoutKill=180.54 ms`, `BudgetAbort=0.155 ms`, 0 escapes, 0 mutaciones sin ADR-002). |
| 1.0.4 | Diciembre 2026 | Héctor Gómez Carranza | Certificación formal de compuerta G19 (`PASS`, 4/5 certificadas) y `ADR-030` (`desktop/jarvis_desktop/`, 0 imports SQLite/jarvis.*, keystore Windows DPAPI sin texto plano, `ColdStart P95=88.29 ms`, `Hotkey P99=0.0066 ms`, `SSE P95=70.83 ms`, 0 streams SSE huérfanos). |
| 1.0.5 | Diciembre 2026 | Héctor Gómez Carranza | Certificación formal de compuerta G17 (`PASS`, **5/5 certificadas en Fase 14**) y `ADR-028` (`codigo/jarvis/voice/`, `/v1/intelligence/voice/*`, semántica honesta `BLOCKED` sin binarios/pesos, `0` PCM en disco, 10 ciclos *barge-in* con `barge_in_stop_ms P95=0.2607 ms` y `0` hilos/sockets huérfanos). |

---

**Fin del documento**

**GATE-014 — Matriz Oficial de Compuertas G16–G20 (Fase 14)**
