# AUDITORÍA FORENSE EXTREMA 360° — PROYECTO JARVIS IA

**Fecha de Auditoría:** 2026-11-18  
**Commit Base Auditado:** `18799d7` (*fix(sanitation): M1 test db isolation, M3-A metrics worker safety, and M3-B runtime teardown logging*)  
**Alcance:** Inspección integral *Read-Only* (Zero Trust · Zero Assumptions · No Mercy) de código fuente (`codigo/jarvis/`), configuración/CI, documentación (`documentacion/`), suite de pruebas (`tests/`) y comportamiento real en ejecución.  
**Veredicto Ejecutivo:** **PROTOTIPO** (**24.23 / 100**) — **NO APTO PARA PRODUCCIÓN NI OPERACIÓN 24/7**

---

## 1. Resumen Ejecutivo

JARVIS IA se presenta en su documentación y en los resultados superficiales de su suite de pruebas (`344 passed`, `92%` de cobertura de sentencias) como un sistema cognitivo autónomo *event-driven* con aislamiento *multi-tenant*, persistencia SQLite en modo WAL, enjambres reactivos (*Swarm*), gobernanza en tiempo de ejecución y recuperación ante fallos.

La auditoría forense del código real y su ejecución empírica revelan una **brecha crítica entre la narrativa arquitectónica y la realidad operativa**:

1. **El flujo principal de extremo a extremo falla silenciosamente y miente al usuario:**
   Al enviar una consulta real por la entrada estándar (`CLIChannelAdapter` -> `GatewayEngine` -> `CoreEngine` -> `Orchestrator` -> `AgentEngine`), `IntentAnalyzer` asigna capacidades hardcodeadas (`general_processor`, `query_processor`, `memory_agent`, `workspace_agent`, `system_action`) que **no existen** en el `CapabilityRegistry` configurado por el contenedor DI (`DependencyContainer`). `AgentExecutor` emite el evento `AgentFailed`, pero `Orchestrator` (`codigo/jarvis/core/orchestrator.py:157-173`) ignora `last_result.success == False` y construye el mensaje `"Procesado exitosamente por la capacidad 'general_processor'..."`, mientras `CoreEngine.process()` (`codigo/jarvis/core/engine.py:180-188`) publica **`MissionCompleted`** y retorna **`CoreStatus.SUCCESS`** (`GatewayStatus.SUCCESS`). Esto fue comprobado empíricamente en esta auditoría.
2. **Inteligencia Artificial mayoritariamente simulada y desconectada:**
   Incluso configurando `JARVIS_INFRA_MODE=real` con proveedor `openai` o `anthropic`:
   - `SystemProviders.provide_core_engine()` (`codigo/jarvis/bootstrap/providers.py:63-70`) **nunca inyecta `CognitiveEngine`** en `Orchestrator`.
   - `Orchestrator` (`codigo/jarvis/core/orchestrator.py:43`) instancia un `CognitiveEngine()` nuevo en cada llamada, usando `MockLLMAdapter()` por defecto en `ReasoningEngine`, `ReflectionEngine` e `InternalCritic`.
   - `LLMCapability` (`codigo/jarvis/agents/capabilities/llm.py:35-36`) utiliza `DummyLLMClient` por defecto; no está conectada a ningún adaptador real (`OpenAIAdapter`, `AnthropicAdapter`, `OllamaAdapter`).
   - Los 6 agentes especializados (`codigo/jarvis/agents/specialized/specialized_agents.py`) son stubs que devuelven *f-strings* estáticas y nunca se registran en DI.
   - `OllamaAdapter` nunca es instanciado por `SystemProviders`.
   - No existe enrutamiento de modelos, *fallback* entre proveedores, historial conversacional multi-turno, *streaming*, *function calling* real, control de *context window* ni gestión de costes/tokens.
3. **Memoria automática completamente rota en lectura y escritura:**
   - **Lectura rota:** `Orchestrator.execute_plan()` (`codigo/jarvis/core/orchestrator.py:51-57`) crea `MemoryQuery(workspace_id=..., query_text=plan.intent, ...)` pasando un objeto `ParsedIntent` donde se espera `str`. Cuando el proveedor vectorial intenta `.lower().split()` o serializar JSON, lanza una excepción que el bloque `except Exception: pass` (`orchestrator.py:56-57`) silencia por completo (línea `55` tiene `0%` de cobertura en toda la suite).
   - **Escritura rota:** `MemorySubscriber.handle_event()` (`codigo/jarvis/memory/subscriber.py:11-20`) escucha `AgentCompleted` y lee `event.payload.get("output", "")`, pero `AgentExecutor` (`codigo/jarvis/agents/executor.py:134`) publica `payload={"status": "SUCCESS"}` sin clave `"output"`. La memoria automática jamás persiste ni recupera nada.
   - **ARB-19 (Gate 1):** El nuevo `CognitiveMemoryStore`/`CognitiveMemoryEngine` está completamente aislado del contenedor DI, del `CoreEngine`, de `GovernanceEngine` y del `PersistentEventStore` (carece de `get_events_after`), sin API de consulta FTS5 ni validación de `workspace_id` en `update_lifecycle`.
4. **Superficie HTTP/WebSocket sin autenticación y sin arranque de Core:**
   `codigo/jarvis/gateway/api.py` no implementa autenticación ni autorización (más allá de confiar ciegamente en la cabecera `X-Workspace-ID`), no valida si el workspace está autorizado en `WorkspaceRegistry` antes de consumir el `RateLimiter`, **nunca llama a `CoreEngine.start()`** (toda misión enviada a una API recién levantada queda rechazada con `MissionRejected` por `CORE_NOT_READY`), y el CI (`.github/workflows/ci.yml:43`) apunta a un inexistente `tests/test_security_integration.py` con una variable `JARVIS_AUTH_ENABLED` que **no existe en ninguna línea del código fuente**.
5. **Cinco subpaquetes enteros son código huérfano:**
   `security`, `performance`, `persistence`, `plugins` y `runtime` (desde la API) nunca son importados ni conectados en el flujo operativo del sistema. `Security` contiene vulnerabilidades graves (SHA-256 sin salt, Base64 como cifrado, *account takeover* en `AuthenticationManager`).
6. **Skills ejecutables y MCP inexistentes:**
   No existe ninguna implementación de **MCP (Model Context Protocol)** ni un sistema de **Skills** ejecutables (solo una dataclass pasiva en `jarvis/learning/contracts.py` y un `SkillLibrary` huérfano en memoria).
7. **Suite de pruebas engañosa e incompleta para producción:**
   - 12 tests de `tests/test_phase9_swarm.py` hacen *timeout* silencioso de 10 segundos cada uno (120s perdidos) porque un *monkeypatch* omite `"votes"` y provoca un `KeyError` silenciado por `SystemEventBus._safe_notify`.
   - 2 archivos llamados `test_closure_gates*.py` contienen **0 tests** recolectables por `pytest`.
   - El 92% de cobertura oculta líneas críticas sin ejecutar y prueba mayormente mocks aislados o componentes forzados manualmente en fixtures.

---

## 2. Inventario Completo y Registro de Integridad Forense

### 2.1 Estructura General del Repositorio

El worktree auditado contiene **291 entradas de archivo** (290 archivos del repositorio + el puntero `.git` del worktree):

| Área | Cantidad de Archivos | Detalle |
| :--- | :---: | :--- |
| Raíz y CI/CD | 6 (+1 `.git`) | `.gitattributes`, `.gitignore`, `pyproject.toml`, `README.md` (UTF-16LE), `requirements.txt`, `.github/workflows/ci.yml` |
| Código Fuente (`codigo/jarvis/`) | 148 | 147 archivos `.py` (**9,905 líneas totales**, **8,077 LOC no vacías/comentarios**, **276 clases**, **515 funciones**) + `codigo/jarvis/README.MD` |
| Documentación (`documentacion/`) | 50 | `README.md`, `ARB-19-ARCHITECTURAL-PREFLIGHT.md`, `00_PROYECTO/` (2), `01_CONSTITUCION/` (1), `02_ADR/` (14), `05_Planos/` (8), `06_diagramas/` (11), `07_manuales/` (12) |
| Suite de Pruebas (`tests/`) | 86 | `conftest.py` + 85 módulos `test_*.py` (**8,928 líneas**, **344 funciones `test_*`**) |
| **Total** | **290 (+1 `.git`)** | Sin frontend, sin scripts CLI, sin Docker/IaC, sin servidores MCP, sin skills operativas |

### 2.2 Inventario Detallado de Módulos Internos (`codigo/jarvis/`)

| Subpaquete | Archivos `.py` | Líneas | Clases | Propósito Real Observado | Estado de Integración |
| :--- | :---: | :---: | :---: | :--- | :--- |
| `adapters` | 7 | 354 | 7 | `BaseLLMAdapter`, `MockLLMAdapter`, `OpenAIAdapter`, `AnthropicAdapter`, `OllamaAdapter` (`urllib.request` síncrono) | Parcial (`OllamaAdapter` huérfano; `Mock` por defecto) |
| `agents` | 30 | 2,462 | 65 | `AgentEngine`, `AgentExecutor`, `StepEngine`, `SwarmOrchestrator`, `AgentRuntime`, `ConsensusManager`, 6 `SpecializedAgents`, 5 `Capabilities`, 7 `BaseTool` | Mixto (`Capabilities` conectadas; `Tools` y `SpecializedAgents` huérfanos; `Swarm` incompleto) |
| `bootstrap` | 6 | 664 | 9 | `SystemConfiguration`, `DependencyContainer`, `SystemProviders`, `Scope`/`ServiceRegistration`, `ConstitutionValidator` | Activo (cableado central DI) |
| `cognition` | 7 | 576 | 21 | `CognitiveEngine`, `ReasoningEngine`, `ReflectionEngine`, `InternalCritic`, `PromptBuilder`, `OutputParser`, `EvaluationEngine`, `SelfImprovementEngine`, `PromptInterpreter` | Parcial/Mock (sin inyectar en `Orchestrator`; 3 motores simulados/huérfanos) |
| `core` | 13 | 1,108 | 28 | `CoreEngine`, `Orchestrator`, `LifecycleManager`, `IntentAnalyzer`, `ContextManager`, `TaskRouter`, `UserGatekeeper`, `CoreServices`, `MissionPlanner`, `AdaptiveMissionPlanner` | Activo con fallos graves (`MissionPlanner`/`AdaptiveMissionPlanner` huérfanos) |
| `events` | 9 | 728 | 18 | `SystemEvent` (`_deep_freeze`), `SystemEventBus` (3 pools x 4 particiones), `InMemoryEventStore`, `PersistentEventStore` (SQLite WAL), `WorkspaceRegistry` | Activo (columna vertebral funcional con defectos en `WorkspaceRegistry`) |
| `gateway` | 11 | 685 | 17 | `GatewayEngine`, `CLIChannelAdapter`, `RequestValidator`, `RequestNormalizer`, `CoreDispatcher`, `ResponseFormatter`, FastAPI `api.py` (REST + WS) | Activo sin seguridad (`api.py` no inicia Core y carece de auth) |
| `governance` | 1 | 77 | 5 | `GovernanceEngine`, `WorkspaceBoundaryPolicy`, `ToolExecutionPolicy`, `ResourceQuotaPolicy` | Parcial (solo intercepta eventos de Bus; omitido en ejecución síncrona directa) |
| `learning` | 6 | 390 | 9 | `LearningEngine` (suscriptor), `ExperienceCollector`, `PatternMiner`, `SkillExtractor`, `SkillLibrary`, `PolicyOptimizer` | Parcial/Huérfano (5 clases huérfanas; `LearningEngine` nunca recibe `ReflectionReport`) |
| `memory` | 16 | 1,076 | 33 | `MemoryEngine`, `VectorStorageProvider`, `PersistentVectorProvider`, `MemoryPolicyEngine`, `ContextRetriever`, `MemorySubscriber`, `KnowledgeGraphManager`, `LongTermMemoryManager`, ARB-19 (`CognitiveMemoryStore`, `CognitiveMemoryEngine`) | Roto/Fragmentado (lectura y escritura automática rotas; ARB-19 desconectado) |
| `observability` | 6 | 407 | 11 | `EnterpriseLogger`, `SQLiteLogger`, `MetricsEngine`, `SQLiteMetricsEngine`, `DistributedTracing`, `AlertManager` | Parcial (`AlertManager` huérfano; `SQLiteLogger` con riesgo de deadlock) |
| `performance` | 5 | 142 | 5 | `MissionScheduler`, `ToolCache`, `LazyLoader`, `ScheduledTask`, `PerformanceReport` | **Huérfano** (0 imports productivos) |
| `persistence` | 7 | 226 | 8 | `SnapshotEngine`, `SQLiteSnapshotEngine`, `MissionPersistenceManager`, `RecoveryEngine`, `BackupManager` | **Huérfano** (0 imports productivos) |
| `plugins` | 4 | 150 | 8 | `PluginLoader`, `PluginRegistry`, `PluginSandbox`, contratos/manifiestos | **Huérfano** (0 imports productivos; no carga código real) |
| `resilience` | 7 | 225 | 11 | `CircuitBreaker`, `RateLimiter`, `RetryEngine`, `Bulkhead`, `ChaosTestingEngine` | Parcial (`CircuitBreaker` solo en `LLMCapability`; `RateLimiter` solo en API; resto huérfano) |
| `runtime` | 5 | 365 | 8 | `RuntimeEngine`, `SystemSupervisor`, `GenericComponentHealthChecker` | **Huérfano desde API/CLI** (solo usado en tests) |
| `security` | 6 | 264 | 13 | `CredentialStore`, `IdentityProvider`, `SessionManager`, `AuthenticationManager`, `RBACManager`, `EnvironmentSecretProvider`, `EncodedSecretProvider`, `EventSigner` | **Huérfano** (0 imports productivos y roto criptográficamente) |
| `root` (`__init__.py`) | 1 | 6 | 0 | Define únicamente `__version__ = "1.0.0"` (contradice `0.1.0` de `pyproject.toml`) | Activo |

### 2.3 Lenguajes, Frameworks, Librerías y Dependencias

- **Lenguaje único:** Python (`requires-python >= 3.11` en `pyproject.toml:9`; ejecutado en Python `3.13.13`). No existe HTML, CSS, JavaScript, TypeScript ni otro lenguaje en el proyecto.
- **Dependencias directas declaradas (`pyproject.toml:10-22` y `requirements.txt:1-4`):**
  - *Runtime:* `fastapi==0.115.0`, `pydantic==2.9.2`, `starlette==0.38.6` (**CVE conocido**, ver Sec. 8), `httpx==0.27.2` (solo usada por `TestClient` en tests; producción usa `urllib.request`).
  - *Dev:* `pytest==8.3.2`, `pytest-cov==5.0.0`, `ruff==0.6.9`.
- **Dependencias transitivas verificadas en el entorno (`importlib.metadata`):**
  - De `fastapi`/`starlette`/`pydantic`: `starlette==0.38.6`, `anyio==4.13.0`, `idna==3.13`, `typing_extensions==4.15.0`, `annotated-types==0.7.0`, `pydantic_core==2.23.4`.
  - De `httpx`: `anyio==4.13.0`, `certifi==2026.4.22`, `httpcore==1.0.9`, `h11==0.16.0`, `idna==3.13`, `sniffio==1.3.1`.
  - De `pytest`/`pytest-cov`: `iniconfig==2.3.0`, `packaging==26.2`, `pluggy==1.6.0`, `colorama==0.4.6`, `coverage==7.17.0`.
- **Dependencias faltantes críticas para ejecutar el proyecto fuera de tests:** `uvicorn` (o servidor ASGI), `websockets` (para el endpoint WebSocket real en producción), librería criptográfica para contraseñas/tokens (`argon2-cffi`/`bcrypt`/`pyjwt`), y dependencias opcionales en `pyproject.toml` (el entorno global de la máquina tiene decenas de paquetes como `PyQt6`, `google-genai`, `psycopg`, `redis`, `SQLAlchemy`, etc., pero **ninguno** está declarado ni usado en `codigo/jarvis/`).

### 2.4 Configuración, Variables de Entorno, Entrypoints, Bases de Datos y Logs

- **Archivos de configuración:**
  - `pyproject.toml` (855B): empaquetado `setuptools` (`where = ["codigo"]`, `include = ["jarvis*"]`), opciones de `pytest`, `coverage` y `[tool.ruff.lint]` **roto** (`W503` inválido en `ruff==0.6.9`).
  - `requirements.txt` (65B): duplica las 4 dependencias runtime de `pyproject.toml`.
  - `.github/workflows/ci.yml` (1,613B): 2 jobs (`test` y `lint`), con `continue-on-error: true` en cobertura y ruff, y comando bloqueante sobre un inexistente `tests/test_security_integration.py`.
- **Variables de entorno reales leídas por el código (`codigo/jarvis/bootstrap/configuration.py:38-43`, `providers.py:32,84,88`, `adapters/`, `memory/embedding.py:49`):**
  - `JARVIS_ENV` (default `"test"`), `JARVIS_INFRA_MODE` (default `"mock"`), `JARVIS_LLM_PROVIDER` (default `"mock"`), `JARVIS_DB_PATH` (default en `from_env`: `"jarvis_events.db"`, pero en dataclass default `"sqlite.db"`), `JARVIS_VECTOR_DB_PATH` (default `"jarvis_vectors.db"` vs `"vector.db"`), `JARVIS_TELEMETRY_DB_PATH` (default `"jarvis_telemetry.db"` vs `"telemetry.db"`), `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`.
  - **Variable fantasma:** `JARVIS_AUTH_ENABLED` aparece en `.github/workflows/ci.yml:37,42,47` y `tests/conftest.py:16,22-28`, pero **no se lee en ningún módulo de `codigo/jarvis/`**.
- **Entrypoints y Scripts:**
  - **0 entrypoints ejecutables:** No hay `main.py`, `__main__.py`, `[project.scripts]` en `pyproject.toml`, ni carpeta `scripts/`.
  - **Único objeto desplegable:** `app = FastAPI(...)` en `codigo/jarvis/gateway/api.py:28` (expone `POST /api/v1/missions`, `GET /api/v1/missions/{mission_id}`, `WS /api/v1/ws/missions/{mission_id}`).
- **Bases de datos y almacenamiento SQLite:**
  1. `PersistentEventStore` (`events/persistent_event_store.py`): tabla `system_events` (`idx_workspace`, `idx_type_workspace`).
  2. `PersistentVectorProvider` (`memory/persistent_vector_provider.py`): tabla `vector_memory` (embeddings JSON como texto plano).
  3. `SQLiteLogger` (`observability/logger.py`): tabla `system_logs`.
  4. `SQLiteMetricsEngine` (`observability/metrics.py`): tabla `system_metrics`.
  5. `SQLiteSnapshotEngine` (`persistence/sqlite_snapshot_engine.py`): tabla `mission_checkpoints` (**huérfano**).
  6. `CognitiveMemoryStore` ARB-19 (`memory/store.py`): tablas `memories`, `memories_fts` (FTS5), `projection_checkpoint` (**huérfano**).
- **Sistemas de memoria, logs, monitoreo y seguridad:**
  - *Memoria:* `MemoryEngine` + `VectorStorageProvider` / `PersistentVectorProvider` + `MemoryPolicyEngine` + `ContextRetriever` + `KnowledgeGraphManager` (RAM) + `LongTermMemoryManager` (RAM, huérfano) + ARB-19 `CognitiveMemoryEngine`/`CognitiveMemoryStore` (huérfano).
  - *Logs y Monitoreo:* `EnterpriseLogger` (lista en RAM sin cota), `SQLiteLogger` (hilo background + lista RAM sin cota), `MetricsEngine` (`deque(maxlen=1000)`), `SQLiteMetricsEngine`, `DistributedTracing`, `AlertManager` (huérfano), `SystemSupervisor` (sin loop periódico).
  - *Seguridad:* `GovernanceEngine` en `SystemEventBus` + `WorkspaceRegistry` en RAM + `ConstitutionValidator` AST en bootstrap + subpaquete `security/` completamente desconectado.

### 2.5 Módulos Huérfanos, Código Duplicado, Dependencias Innecesarias y Funcionalidades Abandonadas

- **Subpaquetes enteros huérfanos:** `performance`, `persistence`, `plugins`, `security`, y `runtime` (desde la API FastAPI).
- **Clases y herramientas huérfanas dentro de subpaquetes activos:**
  - `cognition/reasoning.py:8-58`: `GoalAnalyzer`, `HypothesisGenerator`, `StrategySelector`, `DecisionEngine` (el comentario en línea 66-67 reconoce: *"aunque execute_reasoning_pipeline ya no las usa"*).
  - `cognition/improvement.py`: `PromptInterpreter`, `EvaluationEngine`, `SelfImprovementEngine` (nunca instanciados por DI ni `CoreEngine`, aunque `CognitiveEngine` los crea y no los invoca).
  - `core/mission_planner.py` y `core/adaptive_planner.py`: nunca usados por `CoreEngine` ni `Orchestrator`.
  - `learning/collector.py`, `learning/skills.py`, `learning/policy_optimizer.py`: nunca conectados a `LearningEngine` ni `CoreEngine`.
  - `memory/longterm/long_memory.py` (`LongTermMemoryManager`, `MemoryConsolidator`, `consolidate_working_memory` es `pass`): nunca usados.
  - `agents/specialized/specialized_agents.py`: 6 agentes nunca registrados en `SystemProviders`.
  - `agents/tools/*.py`: 7 herramientas `BaseTool` (`ReadFileTool`, `WriteFileTool`, `SearchFilesTool`, `ExecutePythonTool`, `ShellCommandTool`, `JsonTool`, `MarkdownTool`) nunca registradas en `SystemProviders`.
  - `agents/tool_intelligence.py` (`ToolRanker`, `ToolMetrics`): nunca usado fuera de tests.
  - `adapters/ollama_adapter.py`: nunca cableado en `SystemProviders.provide_cognitive_engine()`.
  - `resilience/bulkhead.py`, `resilience/retry.py`, `resilience/chaos.py`: nunca usados en código productivo.
  - `observability/alerts.py` (`AlertManager`): nunca usado en código productivo.
  - `memory/models.py`, `memory/store.py`, `CognitiveMemoryEngine` (`memory/engine.py:82-129`): ARB-19 Gate 1 aislado de DI.
- **Código y documentación duplicada:**
  - `SecurityPolicyException` definida dos veces seguidas en `codigo/jarvis/events/exceptions.py:32` y `:35`.
  - `MemoryType` definido en `memory/contracts.py:6` y redefinido incompatiblmente en `memory/models.py:5` (y sombreado dentro de `memory/engine.py:11` vs `:79`).
  - `Optional` importado dos veces (`core/orchestrator.py:8-9`); `ConsensusManager` importado dos veces (`agents/orchestration.py:13,17`); `SystemEvent` importado dos veces (`memory/engine.py:4,78`); `time`/`threading` reimportados (`observability/logger.py:6,48`, `metrics.py:6-7,47,49`).
  - `ConstitutionValidator.validate_ast` (`bootstrap/constitution_validator.py:284-309`) duplica la lógica de `_validate_dynamic_imports` (`:232-282`) y deja variable muerta `initial_len`.
  - `_validate_workspace()` duplicado casi idéntico en `InMemoryEventStore`, `PersistentEventStore` y `PersistentVectorProvider`.
  - `AgentDispatcherSubscriber` y `AgentRuntime` en `agents/orchestration.py:237-403` implementan dos escuchas competidores para `"AgentTaskDispatched"`.
  - Documentos duplicados/colisionados: `MANUAL-004.MD` vs `MANUAL_004.MD`; múltiples Planos/Diagramas/Manuales con el mismo propósito en títulos (`PLANO-003/004/006`, `PLANO-005/007`, `DIAGRAMA-004/006`, `MANUAL-005/007`), y `INDICE_PLANOS.MD` / `07_manuales/INDEX.MD` dicen que los documentos están `"Pendiente"` aunque los archivos existen.
- **Dependencia innecesaria en runtime:** `httpx==0.27.2` en `requirements.txt` y `pyproject.toml` (el código productivo usa exclusivamente `urllib.request`).

### 2.6 Registro de Integridad Forense (Cumplimiento de Regla de Integridad)

| Categoría | Total en Repo | Inspeccionados | Método de Inspección y Evidencia | Pendientes / No Verificables |
| :--- | :---: | :---: | :--- | :--- |
| Raíz y CI/CD | 6 | **6 / 6 (100%)** | Lectura íntegra (`pyproject.toml`, `README.md`, `requirements.txt`, `ci.yml`, `.gitignore`, `.gitattributes`) | Ninguno |
| `codigo/jarvis/` | 148 | **148 / 148 (100%)** | Lectura directa completa de 148 archivos (147 `.py` + `README.MD`), análisis AST, `mypy`, `ruff`, `pytest --cov` | Llamadas HTTP reales contra OpenAI/Anthropic/Ollama (sin API keys/red y prohibición no destructiva) |
| `tests/` | 86 | **86 / 86 inventariados (100%)**; **24 leídos íntegros**; **86/86 ejecutados** | Ejecución íntegra de 344 tests (`PYTHONPATH=codigo`), lectura completa de `conftest.py`, ARB-5/6/16/19, Gateway/WS, Governance, Phase 9/11/12/13/15/16/17, Security, Adapters, Real Tools, E2E | 62 archivos de tests unitarios tempranos leídos por nombre de test/AST/cobertura en vez de línea a línea |
| `documentacion/` | 50 | **50 / 50 inventariados (100%)**; **10 clave leídos íntegros** | Lectura íntegra de `README.md`, `PROY_001`, `CONST_001`, `ARB-19-ARCHITECTURAL-PREFLIGHT.md`, `INDEX_ADR.md`, `ADR-013`, `ADR-014`, `INDICE_PLANOS.MD`, `06_diagramas/INDEX.MD`, `07_manuales/INDEX.MD`; verificación de encabezados/tamaños/hashes en los 50 archivos | Contenido narrativo extenso de ~38 documentos conceptuales (`PLANO-*`, `DIAGRAMA-*`, `MANUAL-*`) y `ADR-001..011` individuales |
| Seguridad / Red / Soak | — | Verificación estática + local | Prueba E2E en Python, análisis AST y `ruff --select S` | Escaneo CVE en vivo (`pip-audit`), pentesting dinámico en servidor ASGI real, soak test 24/7 |

---

## 3. Arquitectura Actual

### 3.1 Evaluación por Dimensión Arquitectónica

| Aspecto Arquitectónico | Evaluación Forense | Evidencia Concreta |
| :--- | :--- | :--- |
| **Organización de capas** | Definida en papel (Gateway → Core → Agents/Cognition/Memory → Adapters/Events), pero violada por ciclos y atajos reales. | `agents/orchestration.py:7` importa `core.contracts`; `gateway/api.py:11` importa `bootstrap.container`. |
| **Separación de responsabilidades** | Media-baja en la implementación real: `CoreEngine` y `Orchestrator` absorben orquestación, trazas, memoria, bucle cognitivo y swarm; `API` bypasses `GatewayEngine`. | `gateway/api.py` nunca usa `GatewayEngine`, `RequestValidator`, `RequestNormalizer` ni `CoreDispatcher` (`gateway/engine.py`). |
| **Acoplamiento** | Alto acoplamiento estructural mediante acceso a atributos privados `_`. | `learning/engine.py:128-132` accede a `_cognition.reasoning._prompt_builder/_adapter/_output_parser`; `providers.py:66-69` muta `engine._logger_ext`, `_metrics_ext`, `_orchestrator`. |
| **Cohesión** | Baja en `memory/engine.py` (mezcla `MemoryEngine` clásico con `CognitiveMemoryEngine` de ARB-19) y `agents/orchestration.py` (mezcla `SwarmOrchestrator`, `AgentDispatcherSubscriber`, `AgentRegistry` y `AgentRuntime`). | `memory/engine.py:76-129`; `agents/orchestration.py:19-403`. |
| **Inyección de dependencias** | `DependencyContainer` (`bootstrap/container.py`) implementa IoC con `SINGLETON`/`TRANSIENT` y detección de ciclos, pero **omite componentes vitales** (`CognitiveEngine` no se inyecta en `Orchestrator`; 5 subpaquetes quedan fuera). | `bootstrap/providers.py:63-70` y `bootstrap/container.py:118-124`. |
| **Gestión del ciclo de vida** | Rota en `CoreEngine` y desconectada en FastAPI. `RuntimeEngine.shutdown()` detiene `CoreEngine`, pero **no llama `bus.stop()`** ni cierra SQLite. | `core/engine.py:124,161,263`; `runtime/engine.py:119-143`; `gateway/api.py:90-101` nunca invoca `core.start()`. |
| **Comunicación entre módulos** | Doble vía inconsistente: llamadas síncronas (`GatewayEngine` → `CoreEngine`) y bus asíncrono (`api.py` → `MissionReceived` → `CoreEngine`). Varios eventos críticos jamás se publican. | Ver Sec. 4.3 (7 eventos sin emisor productivo). |
| **Gestión de errores** | Inconsistente y enmascaradora: `Orchestrator:56` usa `except Exception: pass`; `Orchestrator:157-173` devuelve éxito cuando el agente falló; `gateway/api.py:143` expone `str(e)` como HTTP 500. | `core/orchestrator.py:56,164`; `gateway/api.py:143`. |
| **Concurrencia** | **Rota en `CoreEngine`:** `_lifecycle.state` cambia a `RUNNING` durante cada petición sin `Lock`; cualquier segunda petición simultánea falla con `CORE_NOT_READY`. | `core/engine.py:124,161,263`. |
| **Procesos asíncronos** | `SystemEventBus` usa 12 hilos daemon (3 pools × 4 particiones), pero las capacidades en `CapabilitySandbox` crean un `ThreadPoolExecutor(max_workers=1)` por ejecución y las peticiones HTTP a LLMs bloquean el hilo síncronamente con `urllib`. | `events/event_bus.py:61-87`; `agents/capabilities/sandbox.py:20`. |
| **Gestión de recursos** | Sin cierre limpio de conexiones SQLite (`PersistentEventStore`, `PersistentVectorProvider`, `SQLiteSnapshotEngine`) ni límites de crecimiento en `EnterpriseLogger`, `RateLimiter` o `SessionManager`. | `observability/logger.py:16`; `resilience/rate_limiter.py:21`. |
| **Persistencia** | Fragmentada en 6 esquemas SQLite desconectados entre sí; `PersistentVectorProvider` no persiste borrados lógicos (`forget()`). | `memory/persistent_vector_provider.py` no sobrescribe `update_lifecycle()`. |
| **Escalabilidad** | Limitada a 1 proceso en memoria: `WorkspaceRegistry`, `RateLimiter`, `ResourceQuotaPolicy` y `SwarmOrchestrator._pending_missions` viven en RAM del proceso; búsqueda vectorial hace *full table scan* O(N) en Python. | `events/workspace_registry.py:4`; `memory/persistent_vector_provider.py:98-112`. |
| **Extensibilidad** | Buena base teórica en contratos (`BaseLLMAdapter`, `BaseCapability`, `EventSubscriber`), lastrada por duplicidad `BaseTool` vs `BaseCapability` y listas hardcodeadas en `ReasoningEngine` e `IntentAnalyzer`. | `cognition/reasoning.py:76`; `core/intent_analyzer.py:14-48`. |
| **Mantenibilidad** | Degradada por código muerto, 5 subpaquetes huérfanos, 135 errores `mypy`, `ruff` roto en `pyproject.toml`, y desalineación severa entre código y documentación. | Sec. 2.5 y Sec. 9. |
| **Retrocompatibilidad** | Excesivamente priorizada mediante *hacks* que rompen la lógica real (ej. `ReasoningEngine:93` sobrescribe el `target_capability` del LLM; `MockLLMAdapter:26` verifica `"Steps: 6..10"`). | `cognition/reasoning.py:93-108`; `adapters/mock_adapter.py:26`. |

### 3.2 Anti-patterns y Deuda Técnica Crítica

1. **Inmutabilidad ilusoria en contratos (`frozen=True` con contenedores mutables):** Aunque `ConstitutionValidator` exige `@dataclass(frozen=True)`, los contratos `CoreRequest`, `CoreResponse`, `ExecutionPlan`, `ExecutionResult`, `EnrichedContext`, `AgentTaskRequest`, `ExecutionContext` y `ExecutionReport` usan `Dict` y `List` mutables sin `MappingProxyType`/`tuple`. De hecho, `CoreEngine.process()` (`core/engine.py:167-169`) **muta** `context.session_metadata["correlation_id"] = req_id`. Solo `SystemEvent._deep_freeze()` (`events/contracts.py:14-45`) y `CapabilityResult` (`agents/capabilities/contracts.py:33`) protegen sus colecciones.
2. **Arquitectura dual en Agentes (`Tools` vs `Capabilities` + `Swarm` dual):** Existen dos sistemas paralelos de herramientas (`BaseTool` + `ToolRegistry` + `StepEngine` vs `BaseCapability` + `CapabilityRegistry` + `CapabilitySandbox`) y dos suscriptores competidores de `AgentTaskDispatched` (`AgentDispatcherSubscriber` y `AgentRuntime` en `agents/orchestration.py`).
3. **Falso Event Sourcing en API/Core:** `Gateway API` solo crea eventos `MissionReceived`, consulta el estado buscando `MissionCompleted`/`MissionFailed`/`MissionAccepted` en el `EventStore`, pero el resto del estado operativo (`WorkspaceRegistry`, `ResourceQuotaPolicy`, `SwarmOrchestrator._pending_missions`, `CoreState`) se pierde o queda inconsistente en reinicios.
4. **Fidelidad documental invertida:** `README.MD` proclama que *"La documentación es la fuente de verdad"*, pero existen **50 archivos** en `documentacion/` (muchos generados repetitivamente en julio 2026) que no reflejan las 19 fases ARB ni el estado real del código (p.ej., `INDEX_ADR.md` lista ADR-005 como *"Antigravity como Herramienta de Desarrollo"*, mientras `ConstitutionValidator` llama ADR-005 a *"Encapsulación de Knowledge Graph"* y ADR-010 a *"Fachada Unificada Cognitiva"*, cuando en `INDEX_ADR.md` ADR-010 es *"Persistencia de Eventos mediante SQLite y Vectores"*).

### 3.3 ¿Puede evolucionar sin reconstruirse desde cero?

**Respuesta técnica:** **Sí, parcialmente.** No hace falta desechar todo el repositorio: el núcleo de eventos (`events/contracts.py`, `event_bus.py`, `persistent_event_store.py`), el contenedor IoC (`bootstrap/container.py`), `CapabilitySandbox`/`ObsidianCapability`, `CircuitBreaker`/`RateLimiter` (tras añadir *locks* y cotas) y el diseño CQRS Storage de ARB-19 Gate 1 (`memory/store.py`) constituyen una base aprovechable. **Sin embargo**, `CoreEngine` (concurrencia), `Orchestrator` (cableado cognitivo y manejo de fallos), `gateway/api.py` (seguridad y ciclo de vida), `security/` (reescritura total) y `cognition/`/`adapters/` (integración real de LLMs) **no pueden usarse tal como están** y requieren refactorización o reescritura profunda.

---

## 4. Mapa de Módulos y Dependencias

### 4.1 Tabla de Dependencias entre Subpaquetes

| Subpaquete | Depende de (Imports internos) | Es importado por | Ciclos Detectados | Estado |
| :--- | :--- | :--- | :---: | :--- |
| `adapters` | Ninguno | `bootstrap`, `cognition`, `learning` | No | Activo (con `Mock` por defecto) |
| `agents` | `cognition`, **`core`**, `events`, `observability`, `resilience` | `bootstrap`, **`core`** | **`agents <-> core`** | Activo / Dual |
| `bootstrap` | `adapters`, `agents`, `cognition`, `core`, `events`, **`gateway`**, `governance`, `learning`, `memory`, `observability` | **`gateway`**, `runtime` | **`bootstrap <-> gateway`** | Activo |
| `cognition` | `adapters` | `agents`, `bootstrap`, `core`, `learning` | No | Desconectado del Orchestrator DI |
| `core` | **`agents`**, `cognition`, `events`, `memory`, `observability` | `bootstrap`, `gateway` | **`core <-> agents`** | Activo con fallos |
| `events` | Ninguno | `agents`, `bootstrap`, `core`, `gateway`, `governance`, `learning`, `memory`, `runtime` | No | Columna vertebral activa |
| `gateway` | **`bootstrap`**, `core`, `events`, `resilience` | **`bootstrap`** | **`gateway <-> bootstrap`** | Activo sin Auth ni `core.start()` |
| `governance` | `events` | `bootstrap` | No | Parcial (solo en Bus) |
| `learning` | `adapters`, `cognition`, `events`, `memory` | `bootstrap` | No | Parcial / sin disparador real |
| `memory` | `events` | `bootstrap`, `core`, `learning` | No | Roto en flujo automático |
| `observability` | Ninguno | `agents`, `bootstrap`, `core` | No | Activo (riesgo deadlock/OOM) |
| `resilience` | Ninguno | `agents`, `gateway` | No | Parcial |
| `runtime` | `bootstrap`, `events` | **Ninguno** (solo tests) | No | Huérfano en producción |
| `performance` | Ninguno | **Ninguno** | No | **Huérfano** |
| `persistence` | Ninguno | **Ninguno** | No | **Huérfano** |
| `plugins` | Ninguno | **Ninguno** | No | **Huérfano** |
| `security` | Ninguno | **Ninguno** | No | **Huérfano** |

### 4.2 Diagrama de Dependencias Real y Subpaquetes Huérfanos

```mermaid
flowchart TD
    GW["gateway (api.py y GatewayEngine)"]
    BOOT["bootstrap (DependencyContainer y SystemProviders)"]
    CORE["core (CoreEngine y Orchestrator)"]
    AGENTS["agents (AgentEngine, Executor, Swarm)"]
    COG["cognition (Reasoning, Reflection, Critic)"]
    ADAPT["adapters (Mock, OpenAI, Anthropic, Ollama)"]
    MEM["memory (MemoryEngine y ARB-19)"]
    LEARN["learning (LearningEngine)"]
    GOV["governance (GovernanceEngine)"]
    EVT["events (SystemEventBus y EventStore)"]
    OBS["observability (Logger, Metrics, Tracing)"]
    RES["resilience (CircuitBreaker, RateLimiter)"]

    subgraph ORPHAN["Subpaquetes Huerfanos (0 imports productivos)"]
        RT["runtime (RuntimeEngine)"]
        SEC["security (Auth, RBAC, Secrets)"]
        PERS["persistence (SQLiteSnapshotEngine)"]
        PERF["performance (ToolCache, Scheduler)"]
        PLUG["plugins (PluginLoader, Sandbox)"]
    end

    GW <-->|"CICLO bootstrap-gateway"| BOOT
    BOOT --> CORE
    BOOT --> AGENTS
    BOOT --> COG
    BOOT --> MEM
    BOOT --> LEARN
    BOOT --> GOV
    BOOT --> EVT
    BOOT --> OBS
    BOOT --> ADAPT

    CORE <-->|"CICLO core-agents"| AGENTS
    CORE --> COG
    CORE --> MEM
    CORE --> EVT
    CORE --> OBS

    AGENTS --> COG
    AGENTS --> EVT
    AGENTS --> OBS
    AGENTS --> RES

    GW --> CORE
    GW --> EVT
    GW --> RES

    COG --> ADAPT
    LEARN --> COG
    LEARN --> MEM
    LEARN --> EVT
    LEARN --> ADAPT
    GOV --> EVT
    MEM --> EVT
    RT --> BOOT
    RT --> EVT
```

### 4.3 Flujo Real E2E de una Solicitud y Puntos de Ruptura

```mermaid
sequenceDiagram
    actor User as Usuario / Cliente
    participant API as Gateway API o CLI
    participant Core as CoreEngine
    participant Intent as IntentAnalyzer
    participant Orch as Orchestrator
    participant Mem as MemoryEngine
    participant Cog as CognitiveEngine (Nuevo Mock)
    participant Agent as AgentExecutor

    User->>API: "Hola JARVIS, que es Python?"
    API->>Core: process(CoreRequest)
    Note over Core: En FastAPI api.py falta core.start(), devuelve MissionRejected
    Core->>Intent: analyze(request)
    Intent-->>Core: target_capability = "general_processor"
    Core->>Orch: execute_plan(plan, context)
    Orch->>Mem: query_context(MemoryQuery(query_text=ParsedIntent))
    Mem-->>Orch: Excepcion capturada en except Exception: pass (0 resultados)
    Orch->>Cog: CognitiveEngine() local con MockLLMAdapter
    Cog-->>Orch: Hypothesis (target="general_processor" sobrescrito)
    Orch->>Agent: execute_task(agent_type="general_processor")
    Agent-->>Orch: AgentFailed ("Capacidad 'general_processor' no encontrada")
    Note over Orch: Ignora last_result.success=False y retorna texto de exito
    Orch-->>Core: ExecutionResult(success=False, output_text="Procesado exitosamente...")
    Core-->>API: Emite MissionCompleted y retorna CoreStatus.SUCCESS
    API-->>User: GatewayStatus.SUCCESS con data.success=False
```

### 4.4 Auditoría de Comunicación por Eventos (Publicados vs. Consumidos)

El análisis estático sobre `codigo/jarvis/` identifica **33 tipos de eventos emitidos** en código de producción (`MissionAccepted`, `MissionCompleted`, `MissionFailed`, `MissionReceived`, `MissionRecoveryTriggered`, `MissionRejected`, `CoreStarted`, `CoreStopped`, `AgentPlanningStarted`, `AgentExecutionStarted`, `AgentCompleted`, `AgentFailed`, `AgentRequiresConfirmation`, `CapabilityExecutionStarted`, `CapabilityExecutionCompleted`, `CapabilityExecutionFailed`, `AgentTaskDispatched`, `AgentTaskCompleted`, `AgentTaskFailed`, `SwarmDebateStarted`, `StepStarted`, `StepExecuted`, `ToolCalled`, `ToolSucceeded`, `ToolFailed`, `MemoryWritten`, `MemoryRead`, `RuntimeBootstrapping`, `RuntimeReady`, `RuntimeRunning`, `RuntimeShuttingDown`, `RuntimeStopped`, `SecurityAlert`), frente a **7 eventos escuchados o procesados que NUNCA se emiten en código productivo**:

| Evento Consumido | Dónde se Suscribe / Procesa | ¿Emitido en Producción? | Consecuencia Real |
| :--- | :--- | :---: | :--- |
| `AgentProposed` | `agents/orchestration.py:29,44`, `governance/engine.py:59` | **NO** | El debate Swarm nunca recibe propuestas reales; cae a *LEGACY MODE* o falla. |
| `AgentVoted` | `agents/orchestration.py:30,51` | **NO** | El consenso multiagente real nunca ocurre en ejecución normal. |
| `ReflectionReport` | `learning/engine.py:38,54` | **NO** | La rama de reflexión en `LearningEngine` es código muerto (`0%` cov. líneas 54-59). |
| `CognitiveMemoryProposed` | `memory/engine.py:93` (ARB-19) | **NO** | El modelo de lectura cognitiva ARB-19 nunca recibe eventos reales. |
| `CognitiveMemoryActivated` | `memory/engine.py:107` (ARB-19) | **NO** | Transiciones de memoria cognitiva nunca se disparan desde misiones. |
| `CognitiveMemoryArchived` | `memory/engine.py:110` (ARB-19) | **NO** | Archivamiento de memoria cognitiva inexistente en producción. |
| `CognitiveMemoryForgotten` | `memory/engine.py:113` (ARB-19) | **NO** | Olvido cognitivo ARB-19 desconectado del resto del sistema. |

---

## 5. Matriz de Funcionalidades (Clasificación Forense Estricta)

| Capacidad / Módulo | Clasificación | Evidencia Verificable (`archivo:línea`) |
| :--- | :--- | :--- |
| Deep Immutability en `SystemEvent` | **Implementado y funcional** | `events/contracts.py:14-64`: `_deep_freeze` con `MappingProxyType`, `tuple`, `frozenset` y detección de ciclos/callables. |
| `SystemEventBus` particionado FIFO + Backpressure | **Implementado y funcional** | `events/event_bus.py:61-269`: 3 pools (`FAST`, `IO_BOUND`, `CPU_BOUND`), 4 particiones por `hash(workspace_id)`, colas acotadas. |
| `PersistentEventStore` (SQLite WAL CRUD básico) | **Implementado y funcional** | `events/persistent_event_store.py:16-157`: WAL, validación de workspace, `append`, `get`, `list`, `get_events_by_correlation`. |
| `ObsidianCapability` (lectura/escritura confinada) | **Implementado y funcional** | `agents/capabilities/obsidian.py:14-128`: `Path.resolve()` + `is_relative_to()` bloquea *path traversal* y rutas absolutas. |
| `CapabilitySandbox` (timeout por hilo) | **Implementado y funcional** | `agents/capabilities/sandbox.py:11-30`: `ThreadPoolExecutor(max_workers=1)` + `future.result(timeout=...)`. *(No mata hilos colgados).* |
| `DependencyContainer` (IoC + detección ciclos) | **Implementado y funcional** | `bootstrap/container.py:26-87`: `SINGLETON`/`TRANSIENT`, `override_provider`, detección de ciclos en `resolve`. |
| `DistributedTracing` (trace/span IDs) | **Implementado y funcional** | `observability/tracing.py:11-28`: genera `trace_id`, `span_id`, `correlation_id` propagados en `CoreEngine`/`Orchestrator`. |
| `MissionHealthCheckCapability` | **Implementado y funcional** | `agents/capabilities/health_check.py:10-39`: verificación determinista sin red ni FS. |
| `Gateway API` (REST + WebSocket) | **Implementado parcialmente** | `gateway/api.py:103-249`: funciona en tests si se inyecta contenedor iniciado, pero **no inicia `CoreEngine`**, carece de Auth, y omite `GatewayEngine`. |
| `GovernanceEngine` (políticas de seguridad/cuota) | **Implementado parcialmente** | `governance/engine.py:15-77`: intercepta `SystemEventBus`, pero `ToolExecutionPolicy` y `ResourceQuotaPolicy` solo filtran eventos Swarm (`AgentTaskDispatched`/`AgentProposed`). |
| `ConstitutionValidator` (análisis AST) | **Implementado parcialmente** | `bootstrap/constitution_validator.py:28-309`: revisa 5 reglas en `RuntimeEngine`, pero es evadible por múltiples vías (Sec. 10.4) y no corre al iniciar FastAPI. |
| `CognitiveMemoryStore` (ARB-19 Gate 1) | **Implementado parcialmente** | `memory/store.py:19-169`: atomicidad, idempotencia y sync FTS5 probadas, pero sin búsqueda BM25, sin `workspace_id` en `update_lifecycle`, sin replay real y fuera de DI. |
| `OpenAIAdapter` / `OllamaAdapter` (HTTP `urllib`) | **Implementado parcialmente** | `adapters/openai_adapter.py`, `ollama_adapter.py`: implementación mínima de prompt único síncrono; sin *tools*, *streaming*, *retries* ni historial; no usados por `Orchestrator`. |
| `CoreEngine.recover_state` (Crash Recovery) | **Implementado parcialmente** | `core/engine.py:265-388`: reanuda misiones sin `MissionCompleted`/`MissionFailed`, pero falla si `start_step >= 3`, ignora `SQLiteSnapshotEngine` y no corre al inicio. |
| `SQLiteMetricsEngine` & `MetricsEngine` | **Implementado parcialmente** | `observability/metrics.py:13-133`: `deque` acotado + SQLite worker con `task_done()`, pero sin agregación, percentiles ni endpoint de métricas. |
| `SwarmOrchestrator` & `ConsensusManager` | **Implementado parcialmente** | `agents/orchestration.py:19-236`, `cooperation/consensus.py`: estructura de consenso creada, pero ningún agente emite `AgentProposed`/`AgentVoted`; 12 tests rotos en timeout. |
| 6 `SpecializedAgents` | **Simulado o mock** | `agents/specialized/specialized_agents.py:12-213`: todos retornan *f-strings* estáticas; no usan LLM ni herramientas; no registrados en DI. |
| `LLMCapability` | **Simulado o mock** | `agents/capabilities/llm.py:21-95`: usa `DummyLLMClient` que devuelve `"Respuesta generada para: {prompt}"` por defecto. |
| `OSToolCapability` | **Simulado o mock** | `agents/capabilities/ostool.py:11-53`: simulador *Fake* explícito (`"Simulación exitosa del comando: ..."`). |
| `CognitiveEngine` (`Reasoning`, `Reflection`, `Critic`, `Eval`, `Improve`, `PromptInterp`) | **Simulado o mock** | `adapters/mock_adapter.py` por defecto en `ReasoningEngine`/`ReflectionEngine`/`InternalCritic`; `cognition/improvement.py:31-90` usa heurísticas y `cost_usd=0.0002` fijo. |
| `DeterministicEmbeddingProvider` | **Simulado o mock** | `memory/embedding.py:13-42`: *Bag-of-Words* de 128 dims por MD5 (sin semántica real). |
| `PluginLoader` / `BackupManager` / `ChaosTestingEngine` | **Simulado o mock** | `plugins/loader.py` (solo cambia enum de estado sin cargar módulos), `persistence/backup.py` (solo crea metadata en dict sin copiar BD). |
| `AnthropicAdapter` (HTTP real) | **Configurado pero no probado** | `adapters/anthropic_adapter.py:37-69`: 48% cobertura; nunca probado ni con `urllib` mockeado (solo API key vacía). |
| `WorkspaceScopedFileReadCapability` (lectura real) | **Configurado pero no probado** | `agents/capabilities/file_read.py:44-47`: 73% cobertura; nunca probado leyendo un archivo real existente en disco. |
| Flujo de confirmación humana (ADR-002) | **Incompleto** | `core/gatekeeper.py`, `gateway/formatter.py:38-51`: intercepta y pide `[SI]/[NO]`, pero **no existe endpoint, estado persistido ni comando para confirmar y reanudar**. |
| `LearningEngine` | **Incompleto** | `learning/engine.py:100-210`: extrae experiencias/patrones si llegan eventos Swarm, pero crea `Skill` con 3 pasos fijos hardcoded y nunca recibe `ReflectionReport`. |
| `SystemSupervisor` | **Incompleto** | `runtime/supervisor.py`: solo inspecciona al llamar `generate_report()`; no tiene hilo periódico ni auto-reinicio; `GenericComponentHealthChecker` reporta `HEALTHY` a componentes sin atributo `state`. |
| `AdaptiveMissionPlanner` | **Incompleto** | `core/adaptive_planner.py:14-27`: copia los nodos del DAG sin reordenar ni paralelizar nada. |
| **MCP (Servidores y Clientes)** | **Inexistente** | 0 menciones operativas, 0 librerías, 0 adaptadores o endpoints MCP en todo el repositorio. |
| **Skills ejecutables / declarativas** | **Inexistente** | 0 skills operativas; solo dataclass pasivo en `learning/contracts.py`. |
| **Autenticación / Autorización HTTP y WS (`JARVIS_AUTH_ENABLED`)** | **Inexistente** | `ci.yml` y `conftest.py` la referencian, pero no existe middleware ni `tests/test_security_integration.py`. |
| **Interfaz Gráfica (Web/Desktop) y CLI ejecutable** | **Inexistente** | 0 archivos frontend, 0 scripts CLI, 0 `__main__.py`. |
| **RAG real, Model Router, Streaming, Function Calling, Token/Cost Tracking** | **Inexistente** | Ausencia total en `adapters/`, `cognition/` y `memory/`. |
| **Empaquetado de despliegue (Docker/K8s/systemd) y servidor ASGI** | **Inexistente** | Falta `uvicorn` y `websockets` en `pyproject.toml`; sin Dockerfile ni compose. |
| Flujo E2E estándar `IntentAnalyzer -> CoreEngine -> Orchestrator` | **Roto** | `core/intent_analyzer.py:34-48` emite targets inexistentes; `core/orchestrator.py:157-173` devuelve éxito aunque el agente falló (`AgentFailed`). |
| Lectura automática de memoria en `Orchestrator` | **Roto** | `core/orchestrator.py:51-57`: pasa `ParsedIntent` en `MemoryQuery.query_text` y traga el error. |
| Escritura automática de memoria en `MemorySubscriber` | **Roto** | `memory/subscriber.py:13`: busca `payload.get("output")` que `AgentExecutor` nunca envía. |
| `StepEngine` en caso de fallo de herramienta | **Roto** | `agents/step_engine.py:112`: lee `tool_res.error` cuando `ToolResult` define `error_message` (`AttributeError`). |
| `PersistentVectorProvider.forget()` / `list_by_workspace()` | **Roto** | `memory/persistent_vector_provider.py`: no sobrescribe métodos heredados de `VectorStorageProvider`, dejando el RAM vacío y SQLite intacto. |
| `SQLiteLogger._worker_loop` en fallo de inserción | **Roto** | `observability/logger.py:92-101`: si `INSERT` falla, no llama a `task_done()`, provocando deadlock en `get_logs_by_trace()`. |
| `AuthenticationManager.authenticate` | **Roto** | `security/identity.py:70-76`: no valida que `username` corresponda a `user_id` (*account takeover*). |
| `pyproject.toml` lint (`ruff`) y pipeline `.github/workflows/ci.yml` | **Roto** | `pyproject.toml:38` falla por `W503`; `ci.yml:43` falla por archivo `test_security_integration.py` inexistente. |

---

## 6. Auditoría de Inteligencia Artificial (20 Puntos)

| # | Dimensión de IA | Estado Real | Evidencia Exacta y Análisis Forense |
| :-: | :--- | :--- | :--- |
| 1 | **Integración real con modelos** | **Rota / Desconectada** | Existen `OpenAIAdapter`, `AnthropicAdapter` y `OllamaAdapter` basados en `urllib.request`, pero `SystemProviders.provide_core_engine()` (`bootstrap/providers.py:63-70`) no inyecta `CognitiveEngine` en `Orchestrator`. `Orchestrator:43` instancia `CognitiveEngine()` nuevo → `MockLLMAdapter()`. `LLMCapability:36` usa `DummyLLMClient()`. |
| 2 | **Proveedores de IA** | **Parcial (4 clases)** | `MockLLMAdapter`, `OpenAIAdapter` (`gpt-4o-mini`), `AnthropicAdapter` (`claude-3-5-sonnet-20241022`), `OllamaAdapter` (`llama3`). No hay soporte para Gemini, Azure OpenAI, Bedrock ni Groq; `OllamaAdapter` ni siquiera figura en `SystemProviders.provide_cognitive_engine()` (`providers.py:80-94`). |
| 3 | **Enrutamiento de modelos** | **Inexistente** | No existe router ni tabla de capacidades/costes por modelo; `SystemConfiguration` solo admite un `llm_provider: str` global (`bootstrap/configuration.py:20`). |
| 4 | **Selección automática de modelos** | **Inexistente** | Cada adaptador usa un `default_model` fijo o `request.parameters.get("model")`, pero nadie en `Core`/`Cognition`/`Agents` selecciona modelos dinámicamente según complejidad o tarea. |
| 5 | **Fallback entre proveedores** | **Inexistente** | Si `OpenAIAdapter.generate()` falla (`adapters/openai_adapter.py:71-78`), devuelve `LLMResponse(success=False)` y `ReasoningEngine:89` lanza `ValueError` abortando el paso sin reintentar otro proveedor ni modelo secundario. |
| 6 | **Gestión de tokens** | **Inexistente** | No hay tokenizador (`tiktoken` o equivalente), conteo previo al envío ni truncado por presupuesto. Peor aún, `LLMCapability` (`agents/capabilities/llm.py:69`) reporta `"tokens_used": len(response_text)` (longitud en caracteres de un string dummy). |
| 7 | **Context windows** | **Inexistente** | Ningún módulo conoce el límite de ventana de contexto del modelo, ni recorta contexto/memorias/historial para evitar `context_length_exceeded`. |
| 8 | **Historial conversacional** | **Inexistente** | `OpenAIAdapter:41` y `AnthropicAdapter:41` envían únicamente un mensaje `[{"role": "user", "content": request.prompt}]` sin historial multi-turno (`session_id` o `conversation_history`). |
| 9 | **Memoria a corto y largo plazo** | **Rota / Fragmentada** | No existe *working memory* conversacional. `MemorySubscriber:13` no guarda nada porque busca `payload.get("output")` (inexistente en `AgentCompleted`). `LongTermMemoryManager` (`memory/longterm/long_memory.py`) es código muerto. ARB-19 Gate 1 está desconectado de DI. |
| 10 | **Recuperación de contexto** | **Rota** | `Orchestrator.execute_plan()` (`core/orchestrator.py:51-57`) pasa `query_text=plan.intent` (objeto `ParsedIntent`, no `str`) a `MemoryQuery` y silencia el error con `except Exception: pass`. |
| 11 | **RAG (Retrieval-Augmented Generation)** | **Inexistente** | No existe *chunking*, indexación de documentos ni síntesis RAG. Solo existe `VectorStorageProvider`/`PersistentVectorProvider` con *full-scan* lineal en Python sobre una tabla SQLite sin índice vectorial. |
| 12 | **Embeddings** | **Mock por defecto / Básico** | `DeterministicEmbeddingProvider` (`memory/embedding.py:13-42`) genera vectores de 128 floats mediante *hashing* MD5 palabra por palabra (no captura sinonimia ni semántica). `RealEmbeddingProvider` (`:44-81`) llama síncronamente a OpenAI `text-embedding-3-small` sin batching, caché ni retries. Anthropic usa fallback determinista (`providers.py:34-35`). |
| 13 | **Herramientas y Function Calling** | **Inexistente en LLMs** | Ningún adaptador envía `tools` / `tool_choice` / `functions` al API del modelo. `ReasoningEngine:76-84` pide JSON en texto plano con una lista hardcodeada de prueba `["OBSIDIAN_CAPABILITY", "FAKE_CAPABILITY", "FAIL_CAPABILITY", "UNKNOWN"]` y en `:93-108` **sobrescribe** el `target_capability` devuelto por el LLM con `context_data["target"]`! |
| 14 | **Planificación y ejecución de tareas** | **Básica / Hardcoded** | `MissionPlanner` y `AdaptiveMissionPlanner` son código muerto. `IntentAnalyzer` clasifica por palabras clave (`re.search` / `in`). `Orchestrator:82-155` ejecuta un bucle `while current_step < 3` que repite la misma capacidad salvo que `ReflectionEngine` (mock) diga `STOP`/`SUCCESS`/`FAILURE`. |
| 15 | **Agentes autónomos** | **Inexistente en la práctica** | No existe bucle ReAct (*Thought → Action → Observation*) guiado por LLM ni observación de salidas de herramientas para decidir el siguiente paso. |
| 16 | **Coordinación multiagente** | **Simulada / Rota** | `SwarmOrchestrator` (`agents/orchestration.py:61-83`) espera `AgentProposed`/`AgentVoted` que **ningún agente del repositorio emite**, cayendo a `LEGACY MODE` o provocando `KeyError: 'votes'` en los tests. Cuando despacha `[target, "critic"]` (`:166`), `"critic"` ni siquiera existe en `CapabilityRegistry`. |
| 17 | **Manejo de alucinaciones** | **Mínimo / Desconectado** | `OutputParser` (`cognition/translation.py:86-90`) rechaza `target_capability` fuera de `allowed_capabilities`. `InternalCritic` (`cognition/reflection.py:8-31`) **nunca es invocado** por `CoreEngine` ni `Orchestrator` y usa `MockLLMAdapter`. |
| 18 | **Validación de respuestas** | **Frágil** | `OutputParser._extract_json()` (`translation.py:157-168`) busca del primer `{` al último `}` (`find("{")`..`rfind("}")`), vulnerable a texto extra con llaves y sin JSON Schema estricto/Pydantic; además `:89` lanza falso positivo si cualquier valor textual del LLM contiene `"workspace_id"`. |
| 19 | **Control de costes y latencia** | **Simulado** | `EvaluationEngine.evaluate_response()` (`cognition/improvement.py:47-56`) retorna `cost_usd=0.0002` constante y `precision_score=0.95` si `len > 5`. Sin tabla de precios ni seguimiento de presupuesto. |
| 20 | **Límites y cuotas de IA** | **Inexistente para LLMs** | `ResourceQuotaPolicy` (`governance/engine.py:40-67`) solo cuenta eventos `AgentTaskDispatched`/`AgentProposed` (Swarm), sin cuotas de tokens, dólares, TPM ni RPM por usuario/workspace hacia proveedores de IA. |

**Conclusión de IA:** La "inteligencia" observada en ejecución estándar es **0% autónoma y 100% determinista/simulada**: el LLM no elige capacidades reales (se las impone `IntentAnalyzer` y las sobrescribe `ReasoningEngine:93`), no ejecuta herramientas ni recibe observaciones, no consulta memoria (rotura en `Orchestrator:51`) y no puede mantener una conversación.

---

## 7. Auditoría de Agentes, Skills y MCP

### 7.1 Auditoría Individual de Agentes y Orquestadores

| Componente / Agente | Archivo | Propósito Declarado | Herramientas / Capacidades | Problemas Críticos Detectados |
| :--- | :--- | :--- | :--- | :--- |
| **`AgentEngine`** | `agents/engine.py` | Fachada única del subsistema | `ToolRegistry` + `CapabilityRegistry` + `_agents` dict | En DI solo registra 5 capabilities; `_agents` y `ToolRegistry` quedan vacíos. |
| **`AgentExecutor`** | `agents/executor.py` | Máquina de estados de ejecución | `CapabilitySandbox` o `StepEngine` (si `default_tool_id`) | Si `CapabilityResult` falla, publica `AgentFailed` pero devuelve `AgentTaskResult(success=False)` que `Orchestrator` luego ignora. |
| **`StepEngine`** | `agents/step_engine.py` | Ejecución paso a paso de `BaseTool` | `ToolRegistry` | Línea `:112` lee `tool_res.error` (**inexistente** en `ToolResult`, debe ser `error_message` → `AttributeError` en cualquier fallo de tool). |
| **`SwarmOrchestrator`** | `agents/orchestration.py:19-236` | Debate y consenso multiagente | Emite `SwarmDebateStarted` y `AgentTaskDispatched` para `[cap, "critic"]` | `"critic"` no está registrado; nadie publica `AgentProposed`/`AgentVoted`; `execute_swarm` retorna `"DISPATCHED"` sin esperar resultado, dejando `Gateway`/`CoreEngine` emitiendo `MissionCompleted` prematuro. |
| **`AgentDispatcherSubscriber`** | `agents/orchestration.py:237-307` | Ejecuta tareas Swarm vía `AgentEngine` | `AgentEngine` | Compite en el mismo tópico `AgentTaskDispatched` con `AgentRuntime`. Sus líneas `291-307` (`except Exception`) tienen `0%` cobertura. |
| **`AgentRuntime`** | `agents/orchestration.py:320-403` | Ejecuta tareas Swarm vía `AgentRegistry` | `AgentRegistry` (huérfano de DI) | Si ambos (`AgentDispatcherSubscriber` y `AgentRuntime`) coexisten, duplican cada ejecución de tarea Swarm. |
| **`ResearchAgent`** | `agents/specialized/specialized_agents.py:12-43` | Investigación | **Ninguna** | **Mock:** retorna `"Investigación completada para '...'"`. No registrado en DI. |
| **`CodingAgent`** | `agents/specialized/specialized_agents.py:46-77` | Generación e inspección de código | **Ninguna** | **Mock:** retorna `"Código ejecutado para '...'"`. No registrado en DI. |
| **`PlanningAgent`** | `agents/specialized/specialized_agents.py:80-111` | Planificación | **Ninguna** | **Mock:** retorna `"Plan generado para '...'"`. No registrado en DI. |
| **`AnalysisAgent`** | `agents/specialized/specialized_agents.py:114-145` | Análisis de datos | **Ninguna** | **Mock:** retorna `"Análisis procesado para '...'"`. No registrado en DI. |
| **`MemoryAgent`** | `agents/specialized/specialized_agents.py:148-179` | Gestión de memoria | **Ninguna** | **Mock:** retorna `"Contexto recuperado para '...'"`. No registrado en DI. |
| **`ValidationAgent`** | `agents/specialized/specialized_agents.py:182-213` | Validación y auditoría | **Ninguna** | **Mock:** retorna `"Validación aprobada para '...'"`. No registrado en DI. |

### 7.2 Auditoría de Capacidades y Herramientas Existentes

- **Capacidades registradas en DI (`bootstrap/providers.py:48-58`):**
  1. `MISSION_HEALTH_CHECK` (`health_check.py`): funcional, uso exclusivo de diagnóstico.
  2. `LLM_CAPABILITY` (`llm.py`): conectada solo a `DummyLLMClient`; nunca a OpenAI/Anthropic/Ollama.
  3. `OBSIDIAN_CAPABILITY` (`obsidian.py`): funcional para leer/escribir notas bajo `storage_root="/var/jarvis/workspaces"` (ruta Linux hardcodeada que en Windows apunta a `C:\var\jarvis\workspaces`, aunque segura ante traversal).
  4. `OS_TOOL_CAPABILITY` (`ostool.py`): simulador explícito (`"Simulación exitosa del comando"`), bloquea comandos destructivos con un frágil `"rm " in command or "del " in command`.
  5. `WORKSPACE_FILE_READ` (`file_read.py`): exige prefijo `/workspaces/{workspace_id}/`; usa `os.path.normpath` (vulnerable a *symlinks*) y nunca se probó leyendo archivos reales (73% cobertura).
- **Herramientas `BaseTool` no registradas en DI (`agents/tools/`):**
  `ReadFileTool`, `WriteFileTool`, `SearchFilesTool`, `ExecutePythonTool`, `ShellCommandTool`, `JsonTool`, `MarkdownTool`. Las 5 primeras presentan **vulnerabilidades P0 críticas** (Sec. 8) si llegaran a registrarse.

### 7.3 Auditoría de Skills

- **Skills declarativas / operativas:** **NO EXISTEN.** No hay archivos `SKILL.md`, esquemas de habilidades, registro dinámico de flujos ni prompts especializados cargables.
- **Única referencia en código:** `jarvis/learning/contracts.py:34-44` define un `@dataclass(frozen=True) class Skill` meramente descriptivo, y `LearningEngine._evaluate_skill()` (`learning/engine.py:182-210`) construye tuplas hardcoded `steps=("Step 1: Analyze context", "Step 2: Apply pattern", "Step 3: Verify success")` guardadas en `MemoryType.PROCEDURAL` que nadie consulta ni ejecuta. `SkillExtractor` y `SkillLibrary` (`learning/skills.py`) están huérfanos en memoria RAM.

### 7.4 Auditoría de MCP (Model Context Protocol)

- **Estado de MCP:** **0% IMPLEMENTADO (INEXISTENTE).**
- Una búsqueda exhaustiva en todo `codigo/jarvis/`, `pyproject.toml`, `requirements.txt`, `tests/` y `documentacion/` confirma **cero** servidores MCP, **cero** clientes MCP, **cero** adaptadores de transporte (`stdio`, `SSE`, `Streamable HTTP`), **cero** negociación de capacidades/herramientas externas MCP y **cero** autenticación o permisos MCP.

---

## 8. Auditoría de Seguridad Extrema (Revisión Defensiva)

| ID | Criticidad | Área / Vector | Evidencia Exacta (`archivo:línea`) | Fundamentación Técnica del Riesgo |
| :-: | :---: | :--- | :--- | :--- |
| **SEC-01** | **P0** | Autenticación y Autorización HTTP/WS | `gateway/api.py:103-249`; `events/workspace_registry.py:4`; `.github/workflows/ci.yml:37,42` | Cualquier cliente sin credenciales puede enviar misiones (`POST /api/v1/missions`), consultar estados (`GET`) y conectarse a WebSockets con solo enviar un header `X-Workspace-ID` arbitrario. Además `"system"` está siempre autorizado en `WorkspaceRegistry`. `JARVIS_AUTH_ENABLED` no existe en código. |
| **SEC-02** | **P0** | Ejecución Remota de Código (RCE) y Command Injection | `agents/tools/exec_tools.py:21-56, 59-88` | `ExecutePythonTool` tiene `requires_confirmation=False`, escribe código arbitrario y lo ejecuta con `subprocess.run([sys.executable, temp_file])` heredando todo `os.environ` (incluidas API keys) y acceso completo al host; en timeout filtra el archivo `.py` temporal (`:49`). `ShellCommandTool` usa `shell=True` (`:78`) habilitando inyección de comandos arbitrarios. |
| **SEC-03** | **P0** | Path Traversal y Acceso Cross-Workspace en File Tools | `agents/tools/file_tools.py:31-98` | `ReadFileTool`, `WriteFileTool` y `SearchFilesTool` reciben `workspace_id` en `execute(self, workspace_id, parameters)` pero **jamás lo validan ni lo usan** para confinar rutas: leen, escriben o enumeran cualquier ruta absoluta o relativa (`../../etc/passwd`, `~/.ssh`, `.env`) en el host. |
| **SEC-04** | **P0** | Account Takeover / Broken Identity Binding | `security/identity.py:70-76` | `AuthenticationManager.authenticate(username, password_raw, user_id)` valida `username+password` en `CredentialStore` y busca `user_id` en `IdentityProvider`, pero **nunca verifica que `identity.username == username`**. Un usuario `GUEST` válido puede pedir el `user_id` de `ADMIN` y obtener una sesión `Role.ADMIN`. |
| **SEC-05** | **P1** | Criptografía Rota (Passwords, Secretos, Sesiones, Firmas) | `security/identity.py:20,28,51`; `security/secrets.py:34,41`; `security/signature.py:23,38` | Contraseñas con `hashlib.sha256` sin salt ni KDF (`argon2`/`bcrypt`) y comparación no constante (`==`); tokens de sesión sin expiración/TTL; `EncodedSecretProvider` "cifra" secretos usando solo `base64.b64encode`; `EventSigner` usa SHA-256 sin clave secreta (no HMAC), permitiendo falsificar firmas sin secreto. |
| **SEC-06** | **P1** | DoS por OOM vía `RateLimiter` antes de validar Workspace | `gateway/api.py:110-122`; `resilience/rate_limiter.py:21-34` | `create_mission` ejecuta `rate_limiter.acquire(f"gateway:workspace:{ws_id}")` **antes** de verificar si `ws_id` es autorizado. Un atacante enviando cabeceras `X-Workspace-ID` aleatorias llena `self._calls: Dict[str, list]` indefinidamente hasta OOM, y sin `threading.Lock()` sufre condiciones de carrera. |
| **SEC-07** | **P1** | Bypass de `GovernanceEngine` en ejecución estándar | `governance/engine.py:27-67` | `ToolExecutionPolicy` y `ResourceQuotaPolicy` solo inspeccionan `AgentTaskDispatched` y `AgentProposed` (eventos exclusivos de Swarm). Las ejecuciones normales síncronas a través de `CoreEngine` -> `Orchestrator` -> `AgentExecutor` **jamás pasan por estas políticas**. Además `:31` filtra intenciones solo por subcadenas literales (`"destroy"`, `"delete data"`, `"rm -rf"`), trivialmente evadibles. |
| **SEC-08** | **P1** | Escape por Symlink en `WorkspaceScopedFileReadCapability` | `agents/capabilities/file_read.py:30-37` | Usa `os.path.normpath` + `startswith("/workspaces/{ws_id}/")` en lugar de `Path.resolve()` + `is_relative_to()`. Un symlink dentro del directorio autorizado permite leer archivos arbitrarios fuera del workspace; además `".." in normalized_path` rechaza falsamente nombres válidos como `report..txt`. |
| **SEC-09** | **P1** | Bypass de Sandbox de Plugins y Firma No Verificada | `plugins/sandbox.py:21`; `plugins/loader.py:38-46` | `PluginSandbox.validate_manifest` permite explícitamente `perm == "*"` otorgando privilegios totales a cualquier plugin que lo declare. `PluginLoader.load_plugin` jamás valida `manifest.signature.hash_signature`. |
| **SEC-10** | **P1** | Prompt Injection y Evasión de Política de Secretos en Memoria | `cognition/translation.py:13-26, 56-67`; `memory/policy_engine.py:33`; `learning/engine.py:95` | Los prompts interpolan directamente `target_goal`, `context_data` y `output_text` sin delimitadores seguros ni separación rol-sistema/datos; el único chequeo anti-inyección en `OutputParser:89` es ingenuo. `MemoryPolicyEngine` detecta secretos solo con una regex simple, y `LearningEngine` llama directo a `save_confirmed_item()`, saltándose `MemoryPolicyEngine`. |
| **SEC-11** | **P1** | Dependencia Vulnerable Pineada (`starlette==0.38.6`) | `pyproject.toml:13`; `requirements.txt:3` | `starlette==0.38.6` tiene vulnerabilidades públicas conocidas (ej. CVE-2024-47874 DoS por consumo de memoria/CPU en `multipart/form-data`, corregida en 0.40.0+; y DoS `FileResponse`/`Range`, corregidas posteriormente). No existe escaneo SCA (`pip-audit`) en CI. |
| **SEC-12** | **P2** | SSRF / Acceso a esquema `file://` en Adaptadores HTTP | `adapters/ollama_adapter.py:22,42`; `adapters/openai_adapter.py:60`; `adapters/anthropic_adapter.py:57` | `OllamaAdapter` acepta un `host_url` configurable sin validar esquema `http://`/`https://` ni bloquear IPs internas/metadata cloud antes de pasarlo a `urllib.request.urlopen()` (bandit/ruff `S310`). |
| **SEC-13** | **P2** | Filtración de Información Interna y Ausencia de Hardening HTTP | `gateway/api.py:28,47-49,143`; `core/engine.py:256` | HTTP 500 retorna `detail=str(e)` exponiendo trazas/errores internos; `MissionPayload` en FastAPI carece de `max_length` o límite de tamaño de body (a diferencia de `RequestValidator` que no se usa en `api.py`); faltan CORS explícito, cabeceras HTTP de seguridad y mitigación CSRF. |
| **SEC-14** | **P2** | Bypasses en `ConstitutionValidator` | `bootstrap/constitution_validator.py:96,107-110,187,235` | (1) `if "tests" in filepath:` omite cualquier archivo si un directorio padre o nombre de módulo contiene la palabra `tests` (ej. `tests_helper.py` o `/home/tests/prod/`); (2) imports relativos en `cognition` tienen `pass` (`:107-110`); (3) no detecta `import builtins; builtins.eval`, `getattr(x, "__imp" + "ort__")` o `@dataclasses.dataclass`; (4) no verifica mutabilidad interna de `Dict`/`List` en contratos. |
| **SEC-15** | **P2** | `ConstitutionValidator` omitido al arrancar vía API Gateway | `gateway/api.py:38-40, 90-95` | `gateway/api.py` usa `DependencyContainer.build_default()`, saltándose `RuntimeEngine.bootstrap_and_start()` donde reside la validación constitucional. |
| **SEC-16** | **P2** | Falta de Aislamiento de Workspace en ARB-19 `update_lifecycle` | `memory/store.py:118-135` | `CognitiveMemoryStore.update_lifecycle(memory_id, new_lifecycle, sequence_number)` actualiza o marca `FORGOTTEN` por `memory_id` sin exigir ni filtrar `workspace_id`, permitiendo manipulación *cross-tenant* si alguien pasa un `memory_id` ajeno. |
| **SEC-17** | **P3** | Uso de `md5` en Embeddings y Deshabilitación por defecto de Auth en Tests | `memory/embedding.py:35`; `tests/conftest.py:16` | `DeterministicEmbeddingProvider` usa `hashlib.md5` (marcado `S324`, aceptable solo como hash no criptográfico para tests pero inadecuado si se confunde con uso seguro); `conftest.py` fuerza `JARVIS_AUTH_ENABLED=false` globalmente, aunque el flag ni exista en código. |

---

## 9. Auditoría de Calidad del Código

### 9.1 Métricas Cuantitativas Estáticas (`codigo/jarvis/`)

| Métrica | Valor Medido | Observación |
| :--- | :---: | :--- |
| Archivos `.py` / Líneas Totales / LOC | **147 / 9,905 / 8,077** | Promedio ~67 líneas/archivo; concentración de lógica en `agents` (2,462L), `core` (1,108L) y `memory` (1,076L). |
| Clases / Funciones | **276 / 515** | Alta densidad de dataclasses de contratos y excepciones pequeñas. |
| Cobertura de Tipado (`mypy` & AST) | **66.8% (344/515)** | **`mypy` reporta 135 errores** (incl. `Name "AgentEngine" is not defined`, `"ToolResult" has no attribute "error"`, `"str" has no attribute "get"`, implícito `Optional` PEP 484). |
| Linter (`ruff check codigo/`) | **ROTO en config** | `pyproject.toml:38` contiene `W503` (regla removida en Ruff) → `ruff` falla al parsear configuración; en CI pasa oculto por `continue-on-error: true` (`ci.yml:62`). |
| Hallazgos `ruff --isolated` (`E,F,W,B,S`) | **452+ avisos** | `229 W293`, `126 F401` (imports muertos), `32 E402`, `22 W291`, `21 B904`, `16 W292`, `8 S310`, `7 F811`, `5 E701`, `2 S110`, `2 B008`, `2 F821`, `2 F841`, `S324`, `S602`, `S603`, `B004`, `B007`, `B009`, `F541`. |

### 9.2 Top Funciones Más Extensas y Complejas

| Función | Archivo y Línea | Líneas | Complejidad Ciclomática | Diagnóstico |
| :--- | :--- | :---: | :---: | :--- |
| `run_execution_cycle()` | `agents/executor.py:67` | **169** | 16 | Mezcla máquina de estados, eventos, tools legacy, sandbox y 4 bloques `except` masivos. |
| `process()` | `core/engine.py:113` | **151** | 22 | Gestiona tracing, lifecycle, idempotencia, 5 pasos Core y 6 manejadores de error. |
| `execute_plan()` | `core/orchestrator.py:34` | **150** | **33** | God-method con lógica de memoria rota, rama swarm, bucle cognitivo y métricas. |
| `recover_state()` | `core/engine.py:265` | **124** | 21 | Reconstruye misiones, reactiva swarm, reconstruye request y re-ejecuta `Orchestrator`. |
| `execute_swarm()` | `agents/orchestration.py:148` | **89** | 10 | Mezcla razonamiento cognitivo, registro en RAM, eventos y rama recovery. |
| `publish()` | `events/event_bus.py:181` | **80** | 26 | Validación payload, interceptación Governance, persistencia, arranque lazy y 3 colas. |
| `websocket_mission_stream()` | `gateway/api.py:173` | **76** | 15 | Auth workspace, replay, queue asyncio y streaming en un solo handler. |
| `_validate_immutability()` | `bootstrap/constitution_validator.py:183` | 48 | **34** | Alta complejidad AST con inspecciones anidadas por sufijos y decoradores. |

### 9.3 Bugs Silenciosos, Condiciones de Carrera y Defectos de Código Verificados

1. **`agents/step_engine.py:112` — `AttributeError` en fallo de herramienta:** escribe `"error": tool_res.error`, pero `ToolResult` (`agents/contracts.py:51-58`) solo define `error_message` (nunca `error`). Línea 112 jamás se ejecutó en tests (0% cobertura en esa rama).
2. **`core/orchestrator.py:51-57` — Silenciamiento de fallo de memoria (`S110`):** `MemoryQuery(..., query_text=plan.intent, ...)` pasa un `ParsedIntent` en vez de `str`, rompiendo siempre y ocultándolo con `except Exception: pass`.
3. **`memory/subscriber.py:13` — Desajuste de contrato de eventos:** espera `event.payload.get("output", "")` en `AgentCompleted`, pero `AgentExecutor:134` emite `{"status": "SUCCESS"}`.
4. **`core/engine.py:361` + `core/orchestrator.py:83,164` — Crash cuando `start_step >= 3`:** en `recover_state`, si una misión tuvo 3+ eventos `AgentCompleted`, `Orchestrator` inicializa `last_result = None`, nunca entra al `while current_step < 3`, y en línea 164 evalúa `last_result.success` → `AttributeError: 'NoneType' object has no attribute 'success'`.
5. **`observability/logger.py:91-101` — Posible Deadlock permanente:** en `SQLiteLogger._worker_loop()`, `self._queue.task_done()` solo está en el bloque `try` normal (`:96`), no en `finally` (a diferencia de `SQLiteMetricsEngine` corregido en M3-A). Si `INSERT` lanza una excepción, `task_done()` nunca se llama y `get_logs_by_trace()` (`:123` `self._queue.join()`) se cuelga para siempre.
6. **`core/engine.py:290` y `agents/orchestration.py:239` — `NameError` / `F821` ocultos:** `List` sin importar en `core/engine.py:290` (funciona solo sin `from __future__ import annotations`? No: en realidad `missions: Dict[str, List[SystemEvent]]` es una anotación local dentro de función, que Python no evalúa en runtime, pero `mypy` y `ruff` lo marcan como error) y `AgentEngine` sin importar en `agents/orchestration.py:239` (en tiempo de compilación solo funciona si está como string `'AgentEngine'`).
7. **`performance/scheduler.py:19` — Crash en `heapq` por empate:** `heapq.heappush(self._heap, (-task.priority, task.timestamp, task))`; si dos `ScheduledTask` tienen igual prioridad y timestamp, `heapq` intenta comparar `task1 < task2` y lanza `TypeError: '<' not supported between instances of 'ScheduledTask' and 'ScheduledTask'`.
8. **`gateway/api.py:16-21` y `gateway/{dispatcher,engine,formatter,normalizer}.py`:** Fallback `from codigo.bootstrap...` roto (no existe `codigo/bootstrap/`, es `codigo/jarvis/bootstrap/`) y manipulación repetitiva de `sys.path.insert(0, ...)`.
9. **Condiciones de carrera sin `Lock`:** `CoreEngine._lifecycle._state` (reemplaza estado global a `RUNNING`), `InMemoryEventStore._events` (lectura/escritura concurrente), `WorkspaceRegistry._authorized_workspaces`, `RateLimiter._calls`, `CircuitBreaker._failure_count/_state`, `Bulkhead._current_active`, `ResourceQuotaPolicy._mission_steps`, `ToolCache._cache`, `SelfImprovementEngine._proposals`.
10. **Codificación corrupta (Mojibake y UTF-16LE):** `README.md`, `ADR-013.MD` y `ADR-014.MD` están guardados en UTF-16LE con BOM (el lector UTF-8 los identifica como binarios); varios `.py` (`configuration.py`, `memory/policy_engine.py`, `events/event_store.py`, `agents/orchestration.py`, `agents/capabilities/file_read.py`) tienen caracteres españoles rotos (`Gestin`, `estǭ vaco`, `Almacn`, `Catlogo`) por mezcla de encodings Latin-1/CP1252 y UTF-8.

---

## 10. Auditoría de Pruebas (Incluyendo `constitution_validator.py` y ARB-19)

### 10.1 Ejecución Real y Estado del Entorno de Pruebas

- **Comando ejecutado:** `$env:PYTHONPATH="codigo"; python -m pytest -p no:cacheprovider --cov=jarvis --cov-report=term-missing --durations=25 -q`
- **Resultado observado:** **`344 passed, 4 warnings in 262.21s (0:04:22)`**, cobertura total de sentencias **`92%` (`4,569 / 4,984` sentencias cubiertas, `415` sin cubrir)**.
- **Trampa grave de entorno descubierta:** `pip list` muestra el paquete editable `jarvis-ia 0.1.0` apuntando a **otro directorio en disco** (`C:\Users\susig\OneDrive\Desktop\proyectos\JARVIS IA`). Si un desarrollador ejecuta `pytest` sin fijar `PYTHONPATH=codigo`, Python importa el código de esa otra ruta en OneDrive y **no** el del worktree actual.
- **CI roto en `.github/workflows/ci.yml`:**
  - Línea `43` ejecuta `pytest tests/test_security_integration.py --tb=short -v` con `JARVIS_AUTH_ENABLED: "true"`, pero **`tests/test_security_integration.py` NO EXISTE** en el repositorio. El pipeline falla en cada ejecución.
  - Línea `61-62` ejecuta `ruff check codigo/` con `continue-on-error: true`, enmascarando el error de sintaxis de `pyproject.toml:38` (`W503`).

### 10.2 Pruebas Engañosas, Inestables o que No Detectan Fallos Reales

1. **Dos archivos de "Closure Gates" con 0 tests (`tests/test_closure_gates.py`, `tests/test_closure_gates_arb16.py`):** Solo contienen funciones `run_gate_*` que hacen `print(...)` y **cero `assert`**; `pytest` recolecta **0 ítems** de ellos.
2. **12 tests de `tests/test_phase9_swarm.py` crasheando en silencio y consumiendo 120+ segundos (46% del tiempo total de la suite):**
   En `tests/test_phase9_swarm.py:112-146`, `_mock_cognitive()` parchea `SwarmOrchestrator.execute_swarm` guardando en `_pending_missions[corr_id]` solo las claves `{"expected", "results", "event", "base_cause_id", "workspace_id"}` (sin `"votes"` ni `"proposals"`). Cuando `AgentRuntime` publica `AgentTaskCompleted`, `SwarmOrchestrator.handle_event()` (`agents/orchestration.py:63`) lanza **`KeyError: 'votes'`**, excepción tragada silenciosamente por `SystemEventBus._safe_notify()` (`event_bus.py:262-269`). Como nunca se llama `evt.set()`, cada uno de los 12 tests espera los **10.0 segundos completos** del `mission_event.wait(timeout=10.0)` y luego pasa leyendo directamente `mission_data["results"]`! Peor aún: en `test_f9_workspace_isolation_anti_tautology` (`test_phase9_swarm.py:218-231`), `self.event_bus` se crea con `store=None` y sin `GovernanceEngine`, por lo que `ws_secure` ni siquiera es rechazado por aislamiento; el test pasa por el crash + timeout de `10.03s`.
3. **Falso verde E2E (`tests/test_end_to_end_phase2.py:57-64`):** Envía `"Procesar consulta de arquitectura oficial de Fase II"` y solo comprueba `resp.status.name == "SUCCESS"` e `"Procesado exitosamente" in resp.text_output`, sin comprobar `resp.data["success"]` ni los eventos `AgentFailed` generados internamente por no existir `general_processor`.
4. **Falso verde en Gateway API (`tests/test_phase13_gateway.py:26-27, 73` y `tests/test_phase13_websocket.py:30-31`):** Los fixtures llaman manualmente `core.start()`, ocultando que `gateway/api.py` en producción deja el `CoreEngine` en estado `UNINITIALIZED`. Además `test_b_get_mission_status` (`:73`) acepta `"FAILED"` como resultado válido (`assert data["status"] in ["PENDING", "IN_PROGRESS", "COMPLETED", "FAILED"]`).
5. **Contaminación de `os.environ` entre tests:** `tests/test_phase15_recovery.py:34-35` y `tests/test_phase16_observability.py:21-23` sobrescriben `os.environ["JARVIS_INFRA_MODE"]`, `JARVIS_DB_PATH` y `JARVIS_TELEMETRY_DB_PATH` sin restaurarlos al finalizar.
6. **Brechas graves de cobertura y ausencia de suites:**
   - Coberturas críticas bajas: `anthropic_adapter.py` (**48%**), `memory/exceptions.py` (**56%**), `memory/longterm/long_memory.py` (**70%**), `file_read.py` (**73%**), `persistent_event_store.py` (**73%**), `file_tools.py` (**79%**), `exec_tools.py` (**79%**), `gateway/api.py` (**80%**).
   - **0 tests** de autenticación/autorización HTTP o WS, **0 tests** de seguridad sobre `agents/tools/` (traversal en `file_tools.py`, RCE), **0 tests** de carga/latencia/soak/fugas de memoria (`test_performance.py` solo hace unit tests funcionales de `ToolCache` y `MissionScheduler`), **0 contract tests** contra esquemas de APIs LLM reales, **0 tests** de concurrencia sobre `CoreEngine`, `RateLimiter`, `CircuitBreaker` o `CognitiveMemoryStore`.

### 10.3 Auditoría Específica de `jarvis/bootstrap/constitution_validator.py`

El `ConstitutionValidator` (`309` líneas, 5 reglas) ejecuta análisis estático AST sobre `self.base_path`:

| Regla en `ConstitutionValidator` | Qué Valida Realmente | Debilidades, Contradicciones y Bypasses Verificados |
| :--- | :--- | :--- |
| 1. `_validate_facade_rule_cognition` (`:92-123`) | Prohíbe importar desde `jarvis.cognition` algo distinto a `CognitiveEngine` o `engine`, excepto dentro de `cognition` o `bootstrap`. | (a) Etiquetada como `ADR-010`, pero en `INDEX_ADR.md` ADR-010 es *"Persistencia de Eventos mediante SQLite y Vectores"*. (b) Línea `:107-110` tiene `pass` explícito en imports relativos (`node.level > 0`), permitiendo evadirla con `from ..cognition.reasoning import ReasoningEngine`. (c) Omite cualquier ruta si `tests` aparece en algún segmento del path. |
| 2. `_validate_knowledge_graph_encapsulation` (`:124-150`) | Prohíbe importar `KnowledgeGraphManager` fuera de `jarvis/memory`. | No impide acceder a `memory_engine.graph` (propiedad pública en `memory/engine.py:32-33`), rompiendo la encapsulación en tiempo de ejecución. Además etiqueta la regla como `ADR-005` (que en `INDEX_ADR.md` es *"Antigravity"*). |
| 3. `_validate_agent_communication` (`:151-182`) | Inspecciona solo `agents/specialized` buscando imports relativos o de `specialized`. | En `specialized_agents.py` todos los agentes están en un único archivo (por lo que comparten memoria de módulo igualmente). No valida si agentes en otros archivos se importan entre sí. |
| 4. `_validate_immutability` (`:183-230`) | Exige `@dataclass(frozen=True)` en archivos `contracts.py`, clases con sufijos reservados (`Request`, `Response`, `Event`, `Result`, `Report`, `Plan`, `State`, `Registration`) y en toda `@dataclass`. | (a) `if "tests" in filepath:` (`:187`) omite falsamente cualquier módulo productivo cuyo path contenga la subcadena `tests` (ej. `contest.py` o carpeta padre `my_tests/`). (b) Solo revisa `getattr(dec.func, 'id', '') == "dataclass"`, fallando ante `@dataclasses.dataclass(frozen=True)` o alias. (c) No prohíbe campos mutables (`Dict`, `List`), permitiendo mutar contratos `frozen=True` (como hace `CoreEngine:167-169`). |
| 5. `_validate_dynamic_imports` (`:232-282`) y `validate_ast` (`:284-309`) | Prohíbe llamadas directas a `__import__`, `exec`, `eval`, `globals`, `locals`, `type(name, bases, dict)`, `getattr(..., "__import__")`, `.import_module`, alias simples (`t = eval`) y suscripción a `__builtins__`. | Fácilmente evadible por: `import builtins; builtins.eval(...)`, `getattr(obj, "__imp" + "ort__")`, `operator.attrgetter`, `ctypes`, `compile()`, `exec` vía objeto método o `vars()`. Además `validate_ast()` (`:284-309`) duplica código de `:232-282`, tiene la variable muerta `initial_len` y **0% de cobertura en tests** (`:287-309`). |

**Impacto operativo:** Al ejecutarse `ConstitutionValidator.validate()` (`runtime/engine.py:82-88`) en cada arranque de `RuntimeEngine`, recorre los 147 archivos `.py` (incluyendo los que tienen errores de sintaxis futuros) parseando el AST múltiples veces (una por regla en vez de cachear el árbol AST). En `gateway/api.py`, ni siquiera se invoca.

### 10.4 Auditoría Específica de ARB-19 (Cognitive Memory Gate 1)

Archivos analizados: `documentacion/ARB-19-ARCHITECTURAL-PREFLIGHT.md`, `codigo/jarvis/memory/models.py`, `codigo/jarvis/memory/store.py`, `codigo/jarvis/memory/engine.py:76-129`, `tests/test_phase19_gate1_storage.py`.

- **Lo que SÍ cumple Gate 1:**
  - `CognitiveMemory` (`memory/models.py:17-27`) es inmutable con `content: str` canónico y `MemoryType`/`Lifecycle` propios.
  - `CognitiveMemoryStore` (`memory/store.py:19-169`) crea tablas `memories`, `memories_fts` (FTS5) y `projection_checkpoint` en modo `WAL`, usa transacciones `BEGIN IMMEDIATE` atómicas (`_transaction`), verifica conflictos de idempotencia sobre `proposal_event_id` (`upsert_projection:83-89`), purga `memories_fts` al transitar a `FORGOTTEN` conservando la fila en `memories`, y bloquea transiciones posteriores desde `FORGOTTEN` (`update_lifecycle:131-132`).
  - Los 9 tests (`T5, T5b, T6, T6b, T6c, T6d, T9, T10, T11`) en `test_phase19_gate1_storage.py` pasan.
- **Fallos, brechas y riesgos detectados en ARB-19:**
  1. **Replay real inexistente (`DummyEventStore` solamente):** `CognitiveMemoryEngine.replay_from_store()` (`memory/engine.py:116-129`) asume un método `event_store.get_events_after(last_seq, event_types)` que **no existe** en `EventStore`, `InMemoryEventStore` ni `PersistentEventStore`.
  2. **Bug de precedencia en test `T6c` (`tests/test_phase19_gate1_storage.py:214`):**
     `assert mem["proposal_event_id"] == evt1.proposal_event_id if hasattr(evt1, "proposal_event_id") else evt1.event_id`
     En Python, el operador `==` tiene mayor precedencia que `if/else`, por lo que cuando `hasattr(evt1, "proposal_event_id")` es `False`, esa línea se evalúa simplemente como `assert evt1.event_id` (una cadena no vacía siempre verdadera) y **jamás compara `mem["proposal_event_id"]`**!
  3. **Aislamiento de test roto (`test_phase19_gate1_storage.py:13`):** Hardcodea `DB_PATH = "test_cognitive_memory.db"` en el directorio de trabajo actual, violando el saneamiento M1 de `conftest.py`.
  4. **Falta de aislamiento de workspace en `update_lifecycle` (`memory/store.py:118-135`):** Filtra únicamente por `memory_id`, sin `workspace_id`.
  5. **Máquina de estados incompleta (`memory/store.py:131-132`):** Solo bloquea salir de `FORGOTTEN`, pero permite transiciones inválidas como `ACTIVE -> PROPOSED` o `ARCHIVED -> PROPOSED`.
  6. **Ausencia total de consulta/recuperación FTS5/BM25 y conexión productiva:** No existe ningún método `search()`/`query()` en `CognitiveMemoryStore` ni en `CognitiveMemoryEngine`, ni validación de `GovernanceEngine`, ni inyección en DI/Orchestrator.
  7. **Seam de test embebido en código productivo:** `self._simulate_checkpoint_failure_for_test` (`memory/store.py:22,109-110`) vive dentro de la clase de producción.
  8. **Colisión de nombres con `memory/contracts.py`:** `memory/models.py` define `MemoryType` distinto del `MemoryType` de `memory/contracts.py`, y `memory/engine.py:79` sobrescribe el símbolo importado en `:11`.

---

## 11. Auditoría de Rendimiento

- **Gestión de Memoria (Fugas / OOM garantizados en ejecución continua):**
  - `EnterpriseLogger._logs: List[LogEntry]` (`observability/logger.py:16`) y `SQLiteLogger` (hereda de `EnterpriseLogger` y ejecuta `super().log(...)` en `:113`) acumulan **todos los logs en una lista RAM sin límite**, provocando crecimiento lineal hasta agotamiento de memoria.
  - `RateLimiter._calls: Dict[str, list]` (`resilience/rate_limiter.py:21`) nunca elimina claves inactivas; cada `workspace_id` histórico retiene su entrada para siempre.
  - `ResourceQuotaPolicy` (`governance/engine.py:45-46`) acumula en RAM los contadores `_mission_steps` y `_mission_rounds` de toda misión que falle antes de emitir `MissionFailed`/`MissionCompleted` o que quede huérfana.
  - `SessionManager._sessions`, `AlertManager._alerts`, `SelfImprovementEngine._proposals` y `InMemoryStorageProvider` carecen de TTL o política de evicción.
- **Fugas de File Descriptors y Conexiones SQLite:**
  - `PersistentEventStore._local.conn` y `PersistentVectorProvider._local.conn` abren una conexión SQLite por hilo en `threading.local()` (`persistent_event_store.py:22-27`, `persistent_vector_provider.py:24-28`) y nunca se cierran al morir hilos o al hacer `shutdown()`.
  - `CognitiveMemoryStore` (`memory/store.py:80,120,149,157`) abre y cierra una conexión SQLite + ejecuta `PRAGMA journal_mode=WAL;` en **cada** operación individual, añadiendo sobrecarga innecesaria bajo carga.
- **Fugas de Hilos (Threads):**
  - `SystemEventBus.start()` crea **12 hilos daemon** (`3 pools × 4 particiones`) por instancia; `RuntimeEngine.shutdown()` (`runtime/engine.py:119-143`) **nunca llama a `bus.stop()`**, dejando los 12 hilos vivos.
  - `CapabilitySandbox.execute_in_sandbox()` (`agents/capabilities/sandbox.py:20-23`) instancia un `ThreadPoolExecutor(max_workers=1)` nuevo en cada llamada; además, en `with ThreadPoolExecutor(...)` Python espera al `__exit__(wait=True)` por defecto, lo que significa que si una capacidad excede `timeout_seconds`, **`execute_in_sandbox` captura `TimeoutError` pero al salir del bloque `with` SE BLOQUEA esperando a que termine el hilo colgado**, anulando la protección real de timeout ante tareas colgadas (como I/O infinito o bucles).
- **Cuellos de Botella de Concurrencia, CPU y Latencia:**
  - `CoreEngine.process()` (`core/engine.py:124,161,263`) fuerza un estado global `READY -> RUNNING -> READY`, impidiendo el paralelismo: el rendimiento máximo concurrente del Core es **1 petición a la vez**.
  - `PersistentVectorProvider.search_similar()` (`memory/persistent_vector_provider.py:98-112`) ejecuta `SELECT * FROM vector_memory WHERE workspace_id = ?`, deserializa con `json.loads()` todas las filas y embeddings del workspace en Python y calcula similitud coseno en bucle `O(N × D)` puro en Python.
  - `OpenAIAdapter`, `AnthropicAdapter`, `OllamaAdapter` y `RealEmbeddingProvider` usan `urllib.request.urlopen()` síncrono sin pool de conexiones HTTP (nueva negociación TLS en cada llamada).
  - `ToolCache` (`performance/cache.py`), `LazyLoader` y `MissionScheduler` no están conectados en ningún flujo real.

---

## 12. Auditoría Operativa (24/7) e Interfaz / Experiencia

### 12.1 ¿Puede JARVIS Funcionar 24/7? — Veredicto: **NO**

| Criterio Operativo 24/7 | Estado | Evidencia Técnica |
| :--- | :---: | :--- |
| **Timeouts de red e internos** | Parcial/Roto | `urllib` usa timeout fijo (10-15s); `CapabilitySandbox` timeout de 5s bloquea al salir del `with ThreadPoolExecutor` si el hilo no termina; `CoreEngine.execution_timeout_seconds` (`30.0` en `configuration.py:24`) **nunca se lee ni aplica** en ningún lugar. |
| **Retries y Backoff** | Huérfano | `RetryEngine` (`resilience/retry.py`) existe aislado pero no envuelve llamadas a LLMs, embeddings ni HTTP. |
| **Circuit Breakers** | Mínimo / Inseguro | Solo `LLMCapability` (`DummyLLMClient`) usa `CircuitBreaker`; no es thread-safe ni resetea `_failure_count` al salir de `HALF_OPEN` tras éxito parcial previo si no se limpia, aunque en `:42` sí lo resetea tras transición `HALF_OPEN -> CLOSED`. Sin circuit breakers en `OpenAIAdapter`, `AnthropicAdapter`, `OllamaAdapter` ni `RealEmbeddingProvider`. |
| **Colas y Backpressure** | Parcial | `SystemEventBus` tiene colas acotadas (`1000` FAST, `50` IO, `50` CPU), pero si se saturan lanza `EventBusBackpressureException` sin *Dead Letter Queue* (DLQ) ni reintento. `SQLiteLogger._queue` y `SQLiteMetricsEngine._queue` son ilimitadas (`queue.Queue()`). |
| **Logs operativos** | Deficiente | `EnterpriseLogger` y `SQLiteLogger` guardan logs en lista RAM ilimitada; no emiten JSON estructurado a `stdout/stderr` para agregadores (`journald`, Docker, Loki); `SQLiteLogger._worker_loop` puede entrar en deadlock si falla un `INSERT`. |
| **Métricas y Trazabilidad** | Incompleta | Sin endpoint `/metrics` (Prometheus/OTLP), sin métricas de latencia HTTP/WS, errores 5xx, saturación de colas ni consumo LLM. |
| **Health Checks** | Simulado | `GenericComponentHealthChecker` (`runtime/health.py:44-60`) comprueba `state` en string; para `GatewayEngine`, `MemoryEngine` y `AgentEngine` (que carecen de `.state`) devuelve siempre `HEALTHY` aunque su DB esté corrupta o su bus detenido. No hay endpoints HTTP `/healthz` ni `/readyz`. |
| **Reinicio automático y Supervisor** | Inexistente | `SystemSupervisor` (`runtime/supervisor.py`) no posee bucle de monitoreo ni lógica para reiniciar componentes (`_restarts_count` es siempre `0`). Sin `systemd`, Docker restart policies ni watchdog. |
| **Recuperación tras fallos y persistencia tras reinicios** | Rota / Incompleta | `RuntimeEngine` y `api.py` nunca ejecutan `recover_state()` al iniciar; `SQLiteSnapshotEngine` es huérfano; `WorkspaceRegistry` es en memoria RAM (tras reiniciar, `PersistentEventStore` rechazará leer eventos de workspaces hasta que alguien vuelva a llamar `WorkspaceRegistry.register()` manualmente). |
| **Apagado ordenado (Graceful Shutdown)** | Incompleto | `gateway/api.py:90,97` usa `@app.on_event` deprecado (emite 4 warnings en pytest); `RuntimeEngine.shutdown()` no detiene `SystemEventBus`; `SQLiteLogger`/`SQLiteMetricsEngine` dependen de `atexit`. |

### 12.2 Auditoría de Interfaz y Experiencia de Usuario (Fase 9)

- **Existencia de UI:** **0% existente.** No hay interfaz web (React/HTML/JS), aplicación de escritorio, TUI ni CLI interactivo ejecutables por un usuario final. Solo existe `CLIChannelAdapter` (clase Python programática) y 3 rutas FastAPI (`POST /api/v1/missions`, `GET /api/v1/missions/{id}`, `WS /api/v1/ws/missions/{id}`).
- **Coherencia entre interfaz/contratos y capacidades reales:**
  1. **Estados engañosos:** Un usuario que envíe una consulta general recibe `GatewayStatus.SUCCESS` con `"Procesado exitosamente por la capacidad 'general_processor'"` aunque `AgentFailed` falló (`data.success == False`).
  2. **Misiones atascadas en `PENDING`:** Si `CoreEngine` no está en `READY` (caso por defecto en `gateway/api.py`!) o rechaza la misión (`MissionRejected`), `GET /api/v1/missions/{id}` (`gateway/api.py:169-170`) devuelve `{"status": "PENDING"}` indefinidamente y el WebSocket queda colgado esperando un `MissionCompleted`/`MissionFailed` que nunca llegará.
  3. **Confirmación ADR-002 sin salida (`Dead End`):** `ResponseFormatter` (`gateway/formatter.py:41`) instruye al usuario `"Por favor responda [SI] para autorizar o [NO] para rechazar la operación."`, pero **no existe ningún endpoint, manejador de sesión ni flujo en `CoreEngine`/`Gateway` para recibir ese `[SI]`/`[NO]` y reanudar el plan**.
  4. **Cero experiencia conversacional:** Sin historial de chat, sin sesiones persistentes por usuario, sin *streaming* token-a-token por WebSocket y sin listado de misiones o workspaces activos.

---

## 13. Lista de Funcionalidades Faltantes (Lo Que Le Falta a JARVIS)

Clasificación exhaustiva por las 15 áreas exigidas, diferenciando estrictamente entre **[BLOQUEANTE PRODUCCIÓN]** (obligatorio para operar con seguridad y utilidad real) y **[EVOLUCIÓN OPCIONAL]** (capacidades avanzadas posteriores).

### A. Imprescindibles
- **[BLOQUEANTE PRODUCCIÓN]** Reparar el flujo E2E (`IntentAnalyzer` → `CoreEngine` → `Orchestrator` → `AgentExecutor`) para propagar errores reales (`AgentFailed` → `MissionFailed`) y mapear capacidades existentes o agentes LLM reales.
- **[BLOQUEANTE PRODUCCIÓN]** Arrancar `CoreEngine` / `RuntimeEngine` automáticamente desde `gateway/api.py` (mediante `lifespan` de FastAPI) e inyectar `CognitiveEngine` configurado por DI en `Orchestrator`.
- **[BLOQUEANTE PRODUCCIÓN]** Añadir `uvicorn` y `websockets` en `pyproject.toml`/`requirements.txt`, más un entrypoint oficial (`python -m jarvis` / script CLI `[project.scripts]`).
- **[BLOQUEANTE PRODUCCIÓN]** Persistir `WorkspaceRegistry` en SQLite (actualmente se borra en cada reinicio dejando inaccesibles las BDs).
- **[BLOQUEANTE PRODUCCIÓN]** Arreglar `.github/workflows/ci.yml` (eliminar referencia al inexistente `test_security_integration.py`, corregir `W503` en `pyproject.toml`, quitar `continue-on-error: true` de `ruff`).

### B. Seguridad
- **[BLOQUEANTE PRODUCCIÓN]** Autenticación real (JWT/OAuth2/API Keys con hash seguro) y autorización RBAC/Workspace en FastAPI HTTP + WebSocket (conectar `RBACManager` real, eliminar `"system"` abierto).
- **[BLOQUEANTE PRODUCCIÓN]** Reescritura de `codigo/jarvis/security/`: Argon2id/bcrypt con salt por usuario, `hmac.compare_digest`, TTL/revocación en sesiones, cifrado real (Fernet/AES-GCM o KMS) en lugar de Base64, HMAC-SHA256 con clave secreta en `EventSigner`, y validación `identity.username == username` en `AuthenticationManager`.
- **[BLOQUEANTE PRODUCCIÓN]** Confinamiento estricto por `workspace_id` en `agents/tools/file_tools.py` y `Path.resolve().is_relative_to()` en `file_read.py`.
- **[BLOQUEANTE PRODUCCIÓN]** Reemplazar `ExecutePythonTool` / `ShellCommandTool` inseguros por ejecución aislada (contenedor/WASM/sandbox sin red ni `os.environ`) con `requires_confirmation=True` obligatorio.
- **[BLOQUEANTE PRODUCCIÓN]** Extender `GovernanceEngine` (`ToolExecutionPolicy`, `ResourceQuotaPolicy`) a ejecuciones síncronas no-swarm y al acceso a herramientas.
- **[BLOQUEANTE PRODUCCIÓN]** Actualizar `starlette>=0.47.2` (y `fastapi` compatible) y agregar `pip-audit` al CI, validar URLs contra SSRF en adaptadores, configurar CORS, headers de seguridad y límites de payload en `MissionPayload`.

### C. Arquitectura
- **[BLOQUEANTE PRODUCCIÓN]** Romper los 2 ciclos entre paquetes (`agents <-> core` y `bootstrap <-> gateway`) mediante interfaces/puertos en `core`/`gateway` o un módulo `contracts` compartido.
- **[BLOQUEANTE PRODUCCIÓN]** Eliminar el bloqueo global `READY/RUNNING` de `CoreEngine` para permitir concurrencia multi-misión segura (estado por `mission_id` en lugar de máquina de estados singleton mutada por petición).
- **[BLOQUEANTE PRODUCCIÓN]** Unificar la arquitectura dual de agentes (`BaseTool`/`StepEngine` vs `BaseCapability`/`CapabilitySandbox` y `AgentDispatcherSubscriber` vs `AgentRuntime`).
- **[BLOQUEANTE PRODUCCIÓN]** Eliminar o integrar explícitamente los 5 subpaquetes huérfanos (`security`, `performance`, `persistence`, `plugins`, `runtime`).
- **[BLOQUEANTE PRODUCCIÓN]** Garantizar inmutabilidad profunda real (`MappingProxyType`/`tuple`) en contratos clave o migrar a modelos Pydantic v2 validados.
- **[EVOLUCIÓN OPCIONAL]** Alinear los 50 documentos de `documentacion/` con los ADR reales y eliminar documentos duplicados.

### D. Inteligencia Artificial
- **[BLOQUEANTE PRODUCCIÓN]** Conectar `OpenAIAdapter`, `AnthropicAdapter` y `OllamaAdapter` en `CognitiveEngine`, `ReflectionEngine`, `InternalCritic` y `LLMCapability` (y añadir `OllamaAdapter` a `SystemProviders`).
- **[BLOQUEANTE PRODUCCIÓN]** Implementar soporte real de *Function Calling / Tool Use* estructurado en adaptadores LLM y reemplazar los prompts JSON frágiles con `allowed_caps` hardcodeados en `ReasoningEngine`.
- **[BLOQUEANTE PRODUCCIÓN]** Reemplazar `IntentAnalyzer` por clasificación híbrida (reglas + LLM estructurado) capaz de elegir capacidades o conversación natural.
- **[BLOQUEANTE PRODUCCIÓN]** Implementar gestión de historial conversacional multi-turno, conteo real de tokens (`tiktoken`/provider usage), respeto de *context windows* y control de presupuesto/costes reales por workspace.
- **[BLOQUEANTE PRODUCCIÓN]** Implementar `ModelRouter` con selección automática por tarea y *fallback* entre proveedores ante fallos o *rate limits*.
- **[EVOLUCIÓN OPCIONAL]** Implementar *streaming* real de tokens (SSE / WebSocket) desde adaptadores LLM hasta el Gateway, adaptador oficial para Google Gemini y *guardrails* semánticos de alucinaciones/PII.

### E. Automatización
- **[BLOQUEANTE PRODUCCIÓN]** Flujo completo end-to-end para confirmación humana ADR-002 (persistir estado `WAITING_CONFIRMATION`, endpoint `POST /missions/{id}/confirm`, reanudación segura tras `[SI]`/`[NO]`).
- **[EVOLUCIÓN OPCIONAL]** Planificador cron / tareas programadas persistentes, disparadores por webhooks y *workflows* multi-paso DAG (`MissionPlanner` conectado a ejecución real).

### F. Agentes
- **[BLOQUEANTE PRODUCCIÓN]** Reemplazar los 6 `SpecializedAgents` simulados y `OSToolCapability` fake por agentes reales impulsados por LLM con bucle ReAct controlado, presupuesto de pasos y acceso gobernado a herramientas reales.
- **[BLOQUEANTE PRODUCCIÓN]** Corregir `SwarmOrchestrator` para que los agentes emitan propuestas y votos (`AgentProposed`/`AgentVoted`) reales o simplificar el modo Swarm eliminando el `LEGACY MODE` roto.
- **[BLOQUEANTE PRODUCCIÓN]** Implementar un sistema real de **Skills** (definición declarativa `SKILL.md`/YAML + validación + carga segura + ejecución controlada por permisos).
- **[EVOLUCIÓN OPCIONAL]** Aprendizaje procedural real (`LearningEngine`) a partir de trayectorias evaluadas con aprobación humana antes de promover skills.

### G. Memoria
- **[BLOQUEANTE PRODUCCIÓN]** Corregir `Orchestrator` (`query_text` string válido) y `MemorySubscriber` (`payload` alineado con `AgentCompleted` / `MissionCompleted`), eliminando el `except Exception: pass`.
- **[BLOQUEANTE PRODUCCIÓN]** Corregir `PersistentVectorProvider.forget()` y `list_by_workspace()` para persistir cambios de ciclo de vida en SQLite.
- **[BLOQUEANTE PRODUCCIÓN]** Completar ARB-19 (Gates 2–4): agregar `get_events_after_rowid` a `EventStore`, validar `workspace_id` en `CognitiveMemoryStore.update_lifecycle()`, implementar búsqueda FTS5/BM25, completar la máquina de estados e integrar `CognitiveMemoryEngine` con `GovernanceEngine` y `Orchestrator`.
- **[EVOLUCIÓN OPCIONAL]** Índice vectorial escalable (`sqlite-vec`, `pgvector`, Qdrant o HNSW) con chunking, deduplicación semántica, *reranking* e ingestión RAG de documentos reales y grafo de conocimiento persistente.

### H. Herramientas e Integraciones
- **[BLOQUEANTE PRODUCCIÓN]** Implementación estándar de **MCP (Model Context Protocol)**: cliente MCP (`stdio`/HTTP) para conectar herramientas externas con permisos por workspace, y servidor MCP opcional si JARVIS expone capacidades.
- **[EVOLUCIÓN OPCIONAL]** Conectores nativos endurecidos: búsqueda web segura con protección SSRF, navegador/Playwright aislado, calendario/correo/Git/Obsidian real configurable por workspace.

### I. Interfaz
- **[BLOQUEANTE PRODUCCIÓN]** CLI interactivo utilizable (`python -m jarvis chat` / `serve` / `status`) y/o Interfaz Web mínima funcional (chat, historial, selector de workspace, panel de aprobación ADR-002 y visor de trazas WS).
- **[EVOLUCIÓN OPCIONAL]** Dashboard administrativo multi-tenant, visor de grafo de conocimiento y panel de costes/métricas.

### J. Observabilidad
- **[BLOQUEANTE PRODUCCIÓN]** Corregir el deadlock potencial en `SQLiteLogger._worker_loop` (`task_done()` en `finally`) y acotar el tamaño en RAM de `EnterpriseLogger`/`SQLiteLogger`.
- **[BLOQUEANTE PRODUCCIÓN]** Emitir logs JSON estructurados a `stdout/stderr` con `trace_id`/`correlation_id` y sanitización de secretos/PII, más endpoint `/metrics` (formato Prometheus/OpenTelemetry).
- **[BLOQUEANTE PRODUCCIÓN]** Health checks reales (`/healthz` liveness y `/readyz` readiness verificando SQLite, EventBus y proveedores).
- **[EVOLUCIÓN OPCIONAL]** Exportador OTLP para trazas distribuidas (Jaeger/Tempo/Grafana) y `AlertManager` conectado a webhooks/Slack/email.

### K. Rendimiento
- **[BLOQUEANTE PRODUCCIÓN]** Migrar adaptadores LLM/Embedding de `urllib` síncrono a cliente `httpx.AsyncClient` con pool de conexiones y timeouts configurables.
- **[BLOQUEANTE PRODUCCIÓN]** Evitar fugas de memoria acotando `RateLimiter`, `SessionManager`, `ResourceQuotaPolicy` y cerrando conexiones SQLite/hilos de `EventBus` al apagar (`RuntimeEngine.shutdown()`).
- **[BLOQUEANTE PRODUCCIÓN]** Reutilizar un pool de workers acotado en `CapabilitySandbox` en vez de crear un `ThreadPoolExecutor` por cada llamada (y evitar bloqueo en `__exit__` ante timeout).
- **[EVOLUCIÓN OPCIONAL]** Conectar `ToolCache` (con particionado obligatorio por `workspace_id`) y caché de embeddings.

### L. Escalabilidad
- **[BLOQUEANTE PRODUCCIÓN]** Desacoplar estado en memoria (`WorkspaceRegistry`, `RateLimiter`, `SessionManager`, `ResourceQuotaPolicy`, `SwarmOrchestrator`) para soportar reinicios sin pérdida y eventual escalado horizontal (SQLite central / Postgres + Redis).
- **[EVOLUCIÓN OPCIONAL]** Cola de trabajos distribuida con *Dead Letter Queue* (DLQ) y ejecución multi-worker sin depender de un único proceso Python.

### M. Mantenimiento
- **[BLOQUEANTE PRODUCCIÓN]** Corregir `pyproject.toml` (`W503`), resolver los 135 errores `mypy` y 452+ hallazgos `ruff`, unificar codificación UTF-8 en todo el repositorio (eliminar UTF-16LE y mojibake) y reparar la instalación editable duplicada.
- **[BLOQUEANTE PRODUCCIÓN]** Reemplazar `test_closure_gates*.py` vacíos y arreglar el timeout/crash silencioso de `test_phase9_swarm.py` y el bug de precedencia de `test_phase19_gate1_storage.py:214`.

### N. Experiencia de Usuario
- **[BLOQUEANTE PRODUCCIÓN]** Devolver mensajes de error claros y accionables cuando falla una capacidad, eliminar respuestas engañosas de `"Procesado exitosamente"` ante fallos y manejar correctamente `MissionRejected` en `GET`/`WS`.
- **[EVOLUCIÓN OPCIONAL]** Streaming de respuestas parciales ("pensando / ejecutando herramienta X"), citas de fuentes de memoria y exportación de sesiones.

### O. Capacidades Avanzadas Futuras
- **[EVOLUCIÓN OPCIONAL]** Voz (STT/TTS), visión/multimodalidad, automatización de escritorio/SO segura, ejecución de plugins firmados en contenedores aislados (WASM/gVisor), y auto-evaluación offline (*LLM-as-a-judge* sobre datasets de regresión).

---

## 14. Evaluación de Madurez y Puntuación por Dimensión

Las calificaciones responden exclusivamente a lo verificado en código ejecutable, seguridad real y pruebas no tautológicas. Ninguna funcionalidad solo documentada o mockeada recibe crédito de producción.

| # | Dimensión | Puntuación (0–100) | Peso | Puntuación Ponderada | Justificación Respaldada por Evidencia |
| :-: | :--- | :---: | :---: | :---: | :--- |
| 1 | **Arquitectura** | **42** | 10% | **4.20** | Buena intención de capas y DI (`DependencyContainer`, `SystemEventBus`), pero rota por 2 ciclos (`agents<->core`, `bootstrap<->gateway`), 5 subpaquetes huérfanos, inmutabilidad incompleta y cuello de botella singleton en `CoreEngine`. |
| 2 | **Backend** | **34** | 8% | **2.72** | FastAPI REST + WS funcional bajo fixture de test, pero `api.py` no arranca `CoreEngine`, omite `GatewayEngine`, carece de `uvicorn`/`websockets` en `pyproject.toml`, y `CoreEngine`/`Orchestrator` mienten `SUCCESS` sobre fallos. |
| 3 | **Inteligencia artificial** | **15** | 10% | **1.50** | Adaptadores HTTP básicos síncronos existen, pero el sistema productivo corre sobre `MockLLMAdapter`/`DummyLLMClient`, sin router, fallback, tokens, historial, tool calling, ni RAG real. |
| 4 | **Agentes** | **20** | 8% | **1.60** | `AgentExecutor`, `CapabilitySandbox` y `ObsidianCapability` bien estructurados, pero 6 agentes especializados son stubs f-string, `OSTool` es simulado, `StepEngine:112` crashea y `Swarm` tiene eventos huérfanos. |
| 5 | **Memoria** | **28** | 7% | **1.96** | Diseño sólido en ARB-19 Gate 1 (`CognitiveMemoryStore` con FTS5/WAL) y `PersistentVectorProvider`, pero la lectura (`Orchestrator:51`) y escritura (`MemorySubscriber:13`) automáticas están rotas, `forget()` no persiste en SQLite y ARB-19 está desconectado. |
| 6 | **Skills** | **5** | 2% | **0.10** | Solo existe un dataclass pasivo (`learning/contracts.py:Skill`) con 3 pasos fijos hardcoded y un `SkillLibrary` huérfano; cero skills ejecutables o cargables. |
| 7 | **MCP** | **0** | 2% | **0.00** | Inexistencia total (0 archivos, 0 dependencias, 0 servidores/clientes MCP). |
| 8 | **Seguridad** | **18** | 12% | **2.16** | Buen aislamiento básico por workspace en `EventStore`/`Obsidian`, pero **0% auth HTTP/WS**, *account takeover* en `security/`, RCE sin confirmación en `ExecutePythonTool`, traversal total en `file_tools.py`, cripto rota, bypass en `GovernanceEngine` y `starlette==0.38.6` con CVE. |
| 9 | **Calidad del código** | **44** | 5% | **2.20** | Código legible y modular en partes, pero `ruff` roto en `pyproject.toml`, 135 errores `mypy`, 126 imports muertos, funciones de hasta 169 líneas y CC=34, bugs latentes y mojibake/UTF-16LE. |
| 10 | **Pruebas** | **46** | 6% | **2.76** | 344 tests con 92% cobertura de sentencias y buenos tests adversariales ARB-5/6/19, pero CI roto (`test_security_integration.py` inexistente), 2 archivos con 0 tests, 12 tests Swarm con timeout silencioso por `KeyError` y falsos verdes en E2E/Gateway. |
| 11 | **Rendimiento** | **25** | 5% | **1.25** | Bus particionado y SQLite WAL son buena base, pero `CoreEngine` serializa a 1 petición, `EnterpriseLogger`/`RateLimiter` fugan RAM, `PersistentVectorProvider` hace full-scan O(N) y `urllib` es bloqueante. |
| 12 | **Operación 24/7** | **15** | 7% | **1.05** | Crash recovery parcial en `CoreEngine`, pero sin supervisor activo, `GenericComponentHealthChecker` miente `HEALTHY`, `WorkspaceRegistry` es efímero en RAM, deadlock posible en `SQLiteLogger`, sin `/healthz`, sin rotación ni graceful shutdown completo. |
| 13 | **Interfaz** | **5** | 3% | **0.15** | Sin Web UI, sin Desktop UI, sin CLI interactivo; solo `CLIChannelAdapter` programático y 3 endpoints API con confirmación ADR-002 incompleta. |
| 14 | **Documentación** | **38** | 3% | **1.14** | 50 documentos extensos que prueban disciplina inicial y buen preflight ARB-19, pero desactualizados respecto al código, con ADRs contradictorios (`INDEX_ADR.md` vs `ConstitutionValidator`), duplicados y afirmaciones falsas de funcionalidad ("Sistema operativo", "autenticación Bearer"). |
| 15 | **Preparación para producción** | **12** | 12% | **1.44** | Sin auth, sin IAs reales cableadas, flujo principal roto, CI roto, sin ASGI en dependencias y no apto para 24/7. |
| — | **GLOBAL PONDERADA** | **—** | **100%** | **24.23 / 100** | **Clasificación: PROTOTIPO** |

---

## 15. Registro de Riesgos

| ID | Problema | Evidencia | Prob. | Imp. | Crit. | Consecuencia | Solución Recomendada |
| :-: | :--- | :--- | :---: | :---: | :---: | :--- | :--- |
| **RISK-001** | API HTTP/WS sin autenticación ni autorización | `gateway/api.py:103-249`; `ci.yml:43` | Alta | Crítico | **P0** | Cualquiera ejecuta misiones o lee eventos enviando `X-Workspace-ID`; acceso a `"system"`. | Implementar JWT/API Key + `RBACManager` real como dependencia obligatoria en REST y WS. |
| **RISK-002** | Flujo E2E falla internamente pero devuelve `SUCCESS` | `core/intent_analyzer.py:48`; `orchestrator.py:157`; `core/engine.py:180` | Alta | Crítico | **P0** | Toda consulta general falla (`AgentFailed`) mientras JARVIS reporta éxito falso al usuario. | Propagar `last_result.success == False` a `MissionFailed` y mapear intents a capacidades reales. |
| **RISK-003** | FastAPI nunca arranca `CoreEngine` | `gateway/api.py:90-95` | Alta | Crítico | **P0** | En despliegue real sin fixture de test, toda misión HTTP queda rechazada (`CORE_NOT_READY`). | Usar `lifespan` de FastAPI arrancando `RuntimeEngine` / `CoreEngine.start()` y apagando limpiamente. |
| **RISK-004** | RCE / Command Injection en `exec_tools.py` | `agents/tools/exec_tools.py:29,42,78` | Media | Crítico | **P0** | Si se registran las tools, cualquier prompt ejecuta Python o shell con secretos del entorno. | Eliminar `shell=True`, exigir `requires_confirmation=True` y aislar ejecución en contenedor sin env/red. |
| **RISK-005** | Path Traversal total en `file_tools.py` | `agents/tools/file_tools.py:31-98` | Media | Crítico | **P0** | Lectura, escritura y listado arbitrario en el sistema de archivos ignorando `workspace_id`. | Confinar rutas con `Path.resolve().is_relative_to()` o eliminar en favor de capacidades confinadas. |
| **RISK-006** | Account Takeover en `AuthenticationManager` | `security/identity.py:70-76` | Alta | Crítico | **P0** | Si se conecta `security/`, cualquier usuario autenticado puede suplantar al `ADMIN`. | Validar `identity.username == username` y eliminar `user_id` controlado por el cliente. |
| **RISK-007** | IA productiva completamente en mocks | `bootstrap/providers.py:63`; `orchestrator.py:43`; `llm.py:36` | Alta | Crítico | **P0** | Incluso con `JARVIS_INFRA_MODE=real`, el sistema responde con mocks deterministas. | Inyectar `CognitiveEngine` y adaptadores LLM reales en `Orchestrator` y `LLMCapability`. |
| **RISK-008** | Memoria automática rota en lectura y escritura | `orchestrator.py:51-57`; `memory/subscriber.py:13` | Alta | Alto | **P1** | JARVIS sufre amnesia operativa: ni guarda salidas de agentes ni recupera contexto. | Pasar `str` a `MemoryQuery`, alinear payload de `AgentCompleted` y loguear errores de memoria. |
| **RISK-009** | Deadlock en `SQLiteLogger` tras error SQLite | `observability/logger.py:91-101` | Media | Alto | **P1** | `get_logs_by_trace()` se bloquea indefinidamente al faltar `task_done()` en `except/finally`. | Mover `self._queue.task_done()` a bloque `finally` como en `SQLiteMetricsEngine`. |
| **RISK-010** | OOM en 24/7 por logs y `RateLimiter` sin cota | `logger.py:16,113`; `rate_limiter.py:21` | Alta | Alto | **P1** | Caída del proceso por agotamiento de RAM bajo tráfico prolongado o ataque de headers. | Usar `deque(maxlen=...)`, limpiar claves expiradas en `RateLimiter` con Lock y validar workspace antes. |
| **RISK-011** | Bloqueo de concurrencia en `CoreEngine` | `core/engine.py:124,161,263` | Alta | Alto | **P1** | Dos peticiones simultáneas se rechazan mutuamente con `CORE_NOT_READY`. | Eliminar transición global `READY->RUNNING` y trackear estado por `correlation_id`. |
| **RISK-012** | Criptografía débil en `security/` | `identity.py:20`; `secrets.py:34`; `signature.py:23` | Alta | Alto | **P1** | Cracks triviales de contraseñas, exposición de secretos en Base64 y firmas falsificables. | Migrar a Argon2id/bcrypt, KMS/Fernet y HMAC-SHA256 con clave secreta rotada. |
| **RISK-013** | Bypass de `GovernanceEngine` fuera de Swarm | `governance/engine.py:35,53` | Alta | Alto | **P1** | Ejecuciones estándar síncronas evaden políticas de herramientas prohibidas y cuotas. | Evaluar políticas en `AgentExecutor` / eventos `CapabilityExecutionStarted` y `MissionAccepted`. |
| **RISK-014** | Dependencia `starlette==0.38.6` con CVE conocido | `pyproject.toml:13`; `requirements.txt:3` | Alta | Alto | **P1** | Exposición a DoS multipart en FastAPI; sin auditoría de CVEs en CI. | Actualizar `fastapi`/`starlette>=0.47.2` y añadir `pip-audit` al pipeline CI. |
| **RISK-015** | CI roto y linter `ruff` inoperante | `.github/workflows/ci.yml:43,62`; `pyproject.toml:38` | Alta | Alto | **P1** | El CI falla siempre y oculta errores reales (`F821`, `S602`, `S110`). | Corregir `W503`, crear tests reales de seguridad HTTP y retirar `continue-on-error`. |
| **RISK-016** | `WorkspaceRegistry` volátil en RAM | `events/workspace_registry.py:4` | Alta | Alto | **P1** | Al reiniciar el proceso, todos los workspaces registrados dejan de ser accesibles. | Persistir workspaces en tabla SQLite con carga en bootstrap y protección con `Lock`. |
| **RISK-017** | Pérdida de borrados lógicos en `PersistentVectorProvider` | `memory/persistent_vector_provider.py` | Media | Alto | **P1** | `MemoryEngine.forget()` no borra memorias de SQLite; reaparecen en búsquedas. | Implementar `update_lifecycle()` y `list_by_workspace()` filtrando `DELETED` en SQL. |
| **RISK-018** | Flujo de confirmación ADR-002 sin reanudación | `core/gatekeeper.py`; `gateway/formatter.py:41` | Alta | Medio | **P2** | El usuario recibe aviso para responder `[SI]/[NO]` pero no existe forma de confirmarlo. | Persistir planes pendientes y exponer endpoint `POST /api/v1/missions/{id}/confirm`. |
| **RISK-019** | `AttributeError` en `StepEngine` y `recover_state` | `step_engine.py:112`; `orchestrator.py:83,164` | Media | Medio | **P2** | Crashes al fallar una `BaseTool` o al recuperar misiones con `start_step >= 3`. | Corregir a `tool_res.error_message` y validar `last_result is not None`. |
| **RISK-020** | Escape por symlinks y falta de `workspace_id` en ARB-19 | `file_read.py:30`; `memory/store.py:118` | Media | Medio | **P2** | Lectura fuera de workspace por symlink o alteración cross-tenant de memorias por ID. | Usar `Path.resolve().is_relative_to()` y añadir `workspace_id` a `update_lifecycle()`. |
| **RISK-021** | Bypasses estáticos en `ConstitutionValidator` | `constitution_validator.py:96,107,187,235` | Media | Medio | **P2** | Reglas eludibles mediante `builtins`, imports relativos o rutas con `"tests"`. | Corregir filtros de path, prohibir `builtins`/imports relativos a `cognition` y unificar con CI. |
| **RISK-022** | Hilos colgados y fugas en `CapabilitySandbox` y `RuntimeEngine` | `sandbox.py:20`; `runtime/engine.py:119` | Media | Medio | **P2** | Timeouts bloquean el hilo llamador en `__exit__`; `shutdown()` deja 12 hilos vivos. | Usar pool compartido o subprocesos para timeout real y llamar `bus.stop()` + `.close()` en shutdown. |
| **RISK-023** | 12 tests Swarm falsamente verdes con 120s de timeout | `tests/test_phase9_swarm.py:112` | Alta | Medio | **P2** | Ralentiza la suite en 2 minutos y enmascara un `KeyError` en `SwarmOrchestrator`. | Incluir claves completas en fixture o probar `SwarmOrchestrator.execute_swarm` real. |
| **RISK-024** | Documentación contradictoria y archivos UTF-16LE/Mojibake | `README.md`; `INDEX_ADR.md`; `ADR-013/014` | Baja | Bajo | **P3** | Confusión para colaboradores humanos/IA y fallos en herramientas que esperan UTF-8. | Convertir todos los archivos a UTF-8 sin BOM y sincronizar ADRs con código. |

---

## 16. Plan Maestro de Cierre

### Hoja de Ruta y Dependencias entre Fases

```mermaid
flowchart LR
    FA["FASE A: Estabilizacion"] --> FB["FASE B: Seguridad"]
    FA --> FC["FASE C: Arquitectura"]
    FB --> FD["FASE D: Inteligencia Artificial"]
    FC --> FD
    FD --> FE["FASE E: Agentes, Skills y MCP"]
    FC --> FF["FASE F: Memoria y Contexto"]
    FE --> FG["FASE G: Testing y Certificacion"]
    FF --> FG
    FC --> FH["FASE H: Rendimiento"]
    FH --> FI["FASE I: Operacion 24/7"]
    FG --> FI
    FI --> FJ["FASE J: Produccion"]
```

---

### FASE A — Estabilización

#### `TASK-A1`: Corregir falso éxito en `Orchestrator` / `CoreEngine` y mapear capacidades reales
- **Problema que resuelve:** `Orchestrator` devuelve éxito cuando `AgentExecutor` falla y `IntentAnalyzer` enruta a capacidades inexistentes (`RISK-002`).
- **Archivos afectados:** `codigo/jarvis/core/orchestrator.py`, `codigo/jarvis/core/intent_analyzer.py`, `codigo/jarvis/core/engine.py`.
- **Dependencias:** Ninguna.
- **Cambios necesarios:** Evaluar `last_result.success` en `Orchestrator:157-173` propagando fallo estructurado (`ExecutionResult(success=False)` y `CapabilityExecutionException` o estado `ERROR` en `CoreEngine:180`); mapear en `IntentAnalyzer` capacidades registradas reales o enrutar consultas generales hacia `LLM_CAPABILITY` manteniendo aliases retrocompatibles para tests.
- **Criterios de aceptación:** Una misión que falle en `AgentExecutor` emite `MissionFailed` y retorna `CoreStatus.ERROR` / `GatewayStatus.ERROR`; una consulta estándar se ejecuta contra una capacidad válida.
- **Pruebas requeridas:** Test E2E real verificando `GatewayStatus.ERROR` ante capacidad faltante y `SUCCESS` real ante capacidad existente; actualizar aserciones laxas de `test_end_to_end_phase2.py`.
- **Riesgos:** Posibles tests antiguos que asumían `general_processor` como éxito simulado; mitigar verificando qué tests dependen de `MockLLMAdapter` en `test_core.py` y `test_gateway.py`.
- **Prioridad:** P0.
- **Resultado esperado:** Cero falsos positivos de éxito en el pipeline principal.

#### `TASK-A2`: Arreglar lectura/escritura automática de memoria y crashes en `StepEngine` / `recover_state`
- **Problema que resuelve:** `MemoryQuery` recibe `ParsedIntent`, `MemorySubscriber` busca `payload["output"]`, `StepEngine:112` lee `tool_res.error`, y `Orchestrator` crashea si `start_step >= 3` (`RISK-008`, `RISK-019`).
- **Archivos afectados:** `codigo/jarvis/core/orchestrator.py`, `codigo/jarvis/memory/subscriber.py`, `codigo/jarvis/agents/step_engine.py`, `codigo/jarvis/agents/executor.py`.
- **Dependencias:** Ninguna.
- **Cambios necesarios:** Pasar `str(plan.intent.entities.get("raw_message", plan.assigned_target))` en `Orchestrator:51` y loguear excepciones en lugar de `pass`; incluir `"output": cap_output` en `AgentCompleted` (`executor.py:134`) o leerlo correctamente en `MemorySubscriber:13`; cambiar `tool_res.error` a `tool_res.error_message` (`step_engine.py:112`); proteger `last_result is None` en `Orchestrator:164`.
- **Criterios de aceptación:** `Orchestrator` recupera memoria real en el bucle; `MemorySubscriber` persiste salidas válidas; fallo de `BaseTool` emite `ToolFailed` sin `AttributeError`; recovery con `start_step >= 3` no crashea.
- **Pruebas requeridas:** Tests unitarios y de integración para fallo de tool, recuperación tras `>= 3` pasos y flujo automático `AgentCompleted -> MemorySubscriber -> Orchestrator`.
- **Riesgos:** Volumen excesivo de memorias temporales si toda respuesta se guarda sin filtro; mantener evaluación vía `MemoryPolicyEngine`.
- **Prioridad:** P1.
- **Resultado esperado:** Eliminación de 4 bugs silenciosos en ejecución y memoria.

#### `TASK-A3`: Arreglar arranque del Core en FastAPI y deadlock de `SQLiteLogger`
- **Problema que resuelve:** FastAPI deja `CoreEngine` en `UNINITIALIZED` (`RISK-003`) y usa `@app.on_event` deprecado; `SQLiteLogger` puede colgarse (`RISK-009`).
- **Archivos afectados:** `codigo/jarvis/gateway/api.py`, `codigo/jarvis/observability/logger.py`.
- **Dependencias:** Ninguna.
- **Cambios necesarios:** Reemplazar `@app.on_event` por `lifespan` async context manager que inicie `SystemEventBus` y llame `core.start()` si no está `READY` (y cierre `core.shutdown()` + `bus.stop()` al salir); mover `self._queue.task_done()` al bloque `finally` en `SQLiteLogger._worker_loop()`.
- **Criterios de aceptación:** Al levantar `app` con `TestClient(app)` sin iniciar `core.start()` en el fixture, `POST /api/v1/missions` completa misiones sin `MissionRejected`. `SQLiteLogger` no se bloquea tras fallo SQL.
- **Pruebas requeridas:** Test de API Gateway con contenedor limpio sin arranque manual previo; test de fallo simulado de `INSERT` en `SQLiteLogger` seguido de `get_logs_by_trace()`.
- **Riesgos:** Tests que usen `dependency_overrides` de `get_container`; respetar el mecanismo de override dentro del `lifespan`.
- **Prioridad:** P0.
- **Resultado esperado:** API operativa al arrancar y cero warnings de deprecación FastAPI.

#### `TASK-A4`: Reparar `pyproject.toml`, `.github/workflows/ci.yml`, rutas de import y UTF-8
- **Problema que resuelve:** `ruff` falla al parsear `W503`, el CI referencia `test_security_integration.py` inexistente (`RISK-015`), `README.md`/`ADR-013`/`ADR-014` están en UTF-16LE y el paquete editable apunta a otro directorio.
- **Archivos afectados:** `pyproject.toml`, `.github/workflows/ci.yml`, `codigo/jarvis/gateway/api.py`, `README.md`, `documentacion/02_ADR/ADR-013.MD`, `documentacion/02_ADR/ADR-014.MD`, `codigo/jarvis/*.py` con mojibake.
- **Dependencias:** Ninguna.
- **Cambios necesarios:** Eliminar `W503` y reglas obsoletas de `pyproject.toml`, eliminar `continue-on-error: true` de `ruff` en `ci.yml`, corregir path en `api.py:16-21`, convertir archivos UTF-16LE/mojibake a UTF-8 LF, y apuntar `ci.yml` a la nueva suite de seguridad (`TASK-B1`/`TASK-G2`).
- **Criterios de aceptación:** `ruff check codigo/` retorna código `0` sin errores de configuración; `ci.yml` ejecuta todos sus comandos sin rutas inexistentes.
- **Pruebas requeridas:** Ejecución local de `ruff check codigo/`, `python -m compileall codigo/` y `pytest`.
- **Riesgos:** Exponer cientos de warnings existentes al quitar `continue-on-error`; corregir los errores críticos `F821`/`F811`/`B008`/`S110` de inmediato.
- **Prioridad:** P1.
- **Resultado esperado:** Higiene de repositorio y CI verdaderamente verde.

---

### FASE B — Seguridad

#### `TASK-B1`: Autenticación, Autorización RBAC y Seguridad en FastAPI HTTP + WebSocket
- **Problema que resuelve:** Endpoints HTTP y WebSocket abiertos a cualquier anónimo (`RISK-001`), exposición de errores internos `str(e)`, falta de validación de longitud de payload y `JARVIS_AUTH_ENABLED` inexistente.
- **Archivos afectados:** `codigo/jarvis/gateway/api.py`, `codigo/jarvis/security/identity.py`, `codigo/jarvis/security/rbac.py`, `tests/test_security_integration.py` (nuevo).
- **Dependencias:** `TASK-A3`, `TASK-B2`.
- **Cambios necesarios:** Implementar dependencia FastAPI `verify_auth` que valide Bearer tokens/JWT o sesiones cuando `JARVIS_AUTH_ENABLED` (default `true` en `production`), verificar pertenencia del usuario al `X-Workspace-ID` solicitado mediante `RBACManager`, rechazar workspace `"system"` desde API externa, sanitizar HTTP 500, añadir `Field(min_length=1, max_length=10000)` en `MissionPayload` y configurar CORS restrictivo + headers de seguridad.
- **Criterios de aceptación:** Peticiones sin token válido retornan `401` (HTTP) o `1008` (WS); acceso a workspace no autorizado retorna `403` (HTTP) o `1008` (WS).
- **Pruebas requeridas:** Crear `tests/test_security_integration.py` cubriendo `401`, `403`, cross-tenant WS, payloads gigantes y `JARVIS_AUTH_ENABLED=true/false`.
- **Riesgos:** Romper tests antiguos que no enviaban cabeceras `Authorization`; usar `conftest.py` (`JARVIS_AUTH_ENABLED=false`) únicamente para tests legacy de regresión mientras `test_security_integration.py` exige `true`.
- **Prioridad:** P0.
- **Resultado esperado:** Frontera HTTP/WS autenticado y autorizado *fail-closed*.

#### `TASK-B2`: Reescritura Criptográfica de `codigo/jarvis/security/`
- **Problema que resuelve:** Account takeover en `AuthenticationManager` (`RISK-006`) y criptografía rota (`SHA-256` sin salt, Base64 para secretos, SHA-256 sin clave en `EventSigner`, sesiones sin TTL) (`RISK-012`).
- **Archivos afectados:** `codigo/jarvis/security/identity.py`, `codigo/jarvis/security/secrets.py`, `codigo/jarvis/security/signature.py`, `pyproject.toml`.
- **Dependencias:** Ninguna.
- **Cambios necesarios:** Validar `identity.username == username` en `AuthenticationManager.authenticate()`; reemplazar `sha256` por `hashlib.scrypt` o `argon2-cffi` con salt aleatorio por credencial + `hmac.compare_digest`; añadir `expires_at` y `Lock` en `SessionManager`; usar cifrado autenticado real (`cryptography.fernet` o AES-GCM con clave maestra externa) en `EncodedSecretProvider`; usar `hmac.new(secret_key, ...)` en `EventSigner`.
- **Criterios de aceptación:** Imposible autenticarse como otro `user_id`; hashes de contraseñas iguales generan digests distintos; tokens caducan tras TTL; firmas HMAC fallan sin clave.
- **Pruebas requeridas:** Tests unitarios de *account takeover*, expiración de sesión, verificación HMAC con clave errónea y retrocompatibilidad de `TestEnterpriseSecurity`.
- **Riesgos:** Cambio de firma en `EventSigner` si se exige clave obligatoria; proveer clave configurable por env con fallback controlado solo en modo `test`.
- **Prioridad:** P0.
- **Resultado esperado:** Módulo `security/` apto para ser conectado en producción.

#### `TASK-B3`: Remediación de RCE, Command Injection y Path Traversal en Tools y Capabilities
- **Problema que resuelve:** RCE sin confirmación ni aislamiento en `ExecutePythonTool`, `shell=True` en `ShellCommandTool` (`RISK-004`), traversal sin límites en `file_tools.py` (`RISK-005`) y bypass por symlink en `file_read.py` (`RISK-020`).
- **Archivos afectados:** `codigo/jarvis/agents/tools/exec_tools.py`, `codigo/jarvis/agents/tools/file_tools.py`, `codigo/jarvis/agents/capabilities/file_read.py`.
- **Dependencias:** Ninguna.
- **Cambios necesarios:** Marcar `ExecutePythonTool.requires_confirmation = True`, limpiar variables de entorno sensibles (`env={}` mínimo) y limitar `cwd`/recursos o migrar a sandbox aislado; eliminar `shell=True` en `ShellCommandTool` usando `shlex.split` + lista blanca de comandos; confinar `ReadFileTool`, `WriteFileTool` y `SearchFilesTool` al directorio raíz del `workspace_id` con `Path.resolve().is_relative_to()`; actualizar `WorkspaceScopedFileReadCapability` para usar `Path.resolve().is_relative_to()`.
- **Criterios de aceptación:** Cualquier intento de lectura/escritura fuera del directorio del workspace (incluyendo symlinks y `..`) es bloqueado; `shell=True` eliminado; `ExecutePythonTool` exige confirmación ADR-002.
- **Pruebas requeridas:** Suite adversarial de *path traversal*, symlinks, inyección `; rm -rf /` en `ShellCommandTool` y fuga de `env` en `ExecutePythonTool`.
- **Riesgos:** Romper `tests/test_real_tools.py` si pasa paths fuera de `/workspaces/ws_test`; adaptar `test_real_tools.py` al nuevo root configurable por workspace o mantener `workspace_root` parametrizable para tests.
- **Prioridad:** P0.
- **Resultado esperado:** Eliminación total de RCE trivial y acceso arbitrario al host.

#### `TASK-B4`: Gobernanza Uniforme, Persistencia de `WorkspaceRegistry`, Hardening `RateLimiter`/`Plugins`/`Starlette`
- **Problema que resuelve:** Bypass de `GovernanceEngine` fuera de Swarm (`RISK-013`), `WorkspaceRegistry` efímero (`RISK-016`), OOM en `RateLimiter` (`RISK-010`), `starlette==0.38.6` vulnerable (`RISK-014`) y bypass de `PluginSandbox`/`ConstitutionValidator` (`RISK-021`).
- **Archivos afectados:** `codigo/jarvis/governance/engine.py`, `codigo/jarvis/events/workspace_registry.py`, `codigo/jarvis/resilience/rate_limiter.py`, `codigo/jarvis/gateway/api.py`, `codigo/jarvis/plugins/sandbox.py`, `codigo/jarvis/plugins/loader.py`, `codigo/jarvis/bootstrap/constitution_validator.py`, `pyproject.toml`, `requirements.txt`.
- **Dependencias:** `TASK-A3`.
- **Cambios necesarios:** Evaluar `ToolExecutionPolicy` y `ResourceQuotaPolicy` en `AgentExecutor` / eventos de ejecución normal; respaldar `WorkspaceRegistry` en SQLite con `Lock`; verificar workspace autorizado en `api.py` antes de `rate_limiter.acquire()`, añadir `Lock` y evicción LRU/TTL en `RateLimiter`; prohibir `"*"` en `PluginSandbox` y verificar firma HMAC en `PluginLoader`; actualizar `fastapi`/`starlette>=0.47.2`; corregir bypasses en `ConstitutionValidator` (`os.path.sep + "tests" + os.path.sep`, imports relativos, `builtins`).
- **Criterios de aceptación:** `destroy_data` y cuotas se bloquean también sin Swarm; workspaces sobreviven reinicios; `pip-audit` limpio; `PluginSandbox` rechaza `"*"`.
- **Pruebas requeridas:** Tests de gobernanza en flujo estándar, reinicio con `WorkspaceRegistry` SQLite, fuzzing de `X-Workspace-ID` aleatorios y tests adversariales nuevos para `ConstitutionValidator`.
- **Riesgos:** Cambio de versión de `starlette`/`fastapi` requiere reejecutar toda la suite HTTP/WS.
- **Prioridad:** P1.
- **Resultado esperado:** Defensa en profundidad efectiva entre capas.

---

### FASE C — Arquitectura

#### `TASK-C1`: Eliminar Ciclos entre Paquetes (`agents<->core`, `bootstrap<->gateway`) y Hack de `sys.path`
- **Problema que resuelve:** Dependencias circulares a nivel de subpaquete y acoplamiento rígido con `sys.path.insert`.
- **Archivos afectados:** `codigo/jarvis/agents/orchestration.py`, `codigo/jarvis/gateway/{api,dispatcher,engine,formatter,normalizer}.py`, `codigo/jarvis/core/contracts.py`, `codigo/jarvis/bootstrap/container.py`.
- **Dependencias:** `TASK-A4`.
- **Cambios necesarios:** Extraer contratos compartidos o definir `Protocol`/DTOs en `agents/contracts.py` para que `SwarmOrchestrator` no importe `jarvis.core.contracts`; mover `app` FastAPI a un módulo de arranque/presentación o recibir un *factory* del contenedor sin crear ciclo `bootstrap <-> gateway`; eliminar `sys.path.insert` de `gateway/*.py`.
- **Criterios de aceptación:** Grafo de dependencias entre los subpaquetes de `codigo/jarvis/` es un DAG estricto (0 ciclos).
- **Pruebas requeridas:** Test estructural AST automático que falle si aparecen ciclos entre subpaquetes.
- **Riesgos:** Imports antiguos en tests externos; mantener re-exportaciones limpias en `__init__.py`.
- **Prioridad:** P1.
- **Resultado esperado:** Arquitectura verdaderamente desacoplada y acíclica.

#### `TASK-C2`: Concurrencia Real en `CoreEngine` y Eliminación de Inmutabilidad Ilusoria
- **Problema que resuelve:** `CoreEngine` bloquea cualquier concurrencia (`READY->RUNNING`) (`RISK-011`) y muta `session_metadata` dentro de un dataclass `frozen=True`.
- **Archivos afectados:** `codigo/jarvis/core/engine.py`, `codigo/jarvis/core/lifecycle.py`, `codigo/jarvis/core/contracts.py`, `codigo/jarvis/agents/contracts.py`.
- **Dependencias:** Ninguna.
- **Cambios necesarios:** Mantener `CoreState.READY` mientras el Core acepta tráfico concurrente y gestionar el estado activo por `mission_id` (`dict` protegido por `threading.Lock` o `EventStore`); reemplazar `session_metadata` mutado in-place por construcción inmutable (`dataclasses.replace` + `MappingProxyType`); usar `RuntimeEngine` en el ciclo de vida de la API.
- **Criterios de aceptación:** 20 peticiones concurrentes a `CoreEngine.process()` se ejecutan sin errores `CORE_NOT_READY`; intentar mutar `context.session_metadata` lanza `TypeError`.
- **Pruebas requeridas:** Test de concurrencia multi-hilo sobre `CoreEngine.process()` y verificación de compatibilidad con `test_core.py`.
- **Riesgos:** `test_core.py` puede testear el estado `RUNNING` en mocks específicos; preservar transición si se usa modo ciclo único o aislar método interno.
- **Prioridad:** P1.
- **Resultado esperado:** Backend capaz de atender múltiples usuarios concurrentes.

#### `TASK-C3`: Unificar `BaseTool`/`BaseCapability` y Limpiar Subpaquetes Huérfanos
- **Problema que resuelve:** Arquitectura dual confusa (`BaseTool` vs `BaseCapability`; `AgentDispatcherSubscriber` vs `AgentRuntime`) y 5 subpaquetes huérfanos.
- **Archivos afectados:** `codigo/jarvis/agents/engine.py`, `codigo/jarvis/agents/executor.py`, `codigo/jarvis/agents/orchestration.py`, `codigo/jarvis/bootstrap/providers.py`, `codigo/jarvis/performance/`, `codigo/jarvis/persistence/`, `codigo/jarvis/plugins/`.
- **Dependencias:** `TASK-C1`, `TASK-B3`.
- **Cambios necesarios:** Elegir un modelo único de extensión (envolver `BaseTool` seguras como `BaseCapability` ejecutadas en `CapabilitySandbox` o unificar interfaces), eliminar la duplicación entre `AgentDispatcherSubscriber` y `AgentRuntime`, integrar `SQLiteSnapshotEngine` en el flujo real de `CoreEngine` y `ToolCache` (aislado por workspace) en capacidades idempotentes, o retirar formalmente código muerto con ADR.
- **Criterios de aceptación:** Un único camino oficial para registrar/ejecutar capacidades/herramientas y 0 subpaquetes huérfanos sin propósito operativo.
- **Pruebas requeridas:** Suite completa de `agents` + verificación de registro único en DI.
- **Riesgos:** Romper tests legacy de Fase I (`test_agents.py`); mantener adaptador de compatibilidad deprecado si es necesario.
- **Prioridad:** P2.
- **Resultado esperado:** Reducción drástica de deuda técnica y complejidad accidental.

---

### FASE D — Inteligencia Artificial

#### `TASK-D1`: Cableado Real de `CognitiveEngine` y Adaptadores LLM (`OpenAI`, `Anthropic`, `Ollama`)
- **Problema que resuelve:** Toda la inferencia en `Orchestrator`, `ReflectionEngine`, `InternalCritic` y `LLMCapability` cae a mocks incluso en modo real (`RISK-007`).
- **Archivos afectados:** `codigo/jarvis/bootstrap/providers.py`, `codigo/jarvis/core/orchestrator.py`, `codigo/jarvis/cognition/engine.py`, `codigo/jarvis/cognition/reflection.py`, `codigo/jarvis/agents/capabilities/llm.py`, `codigo/jarvis/learning/engine.py`.
- **Dependencias:** `TASK-A1`, `TASK-C1`.
- **Cambios necesarios:** Inyectar `CognitiveEngine` (con `adapter` real inyectado en `ReasoningEngine`, `ReflectionEngine` e `InternalCritic`) en `Orchestrator` desde `SystemProviders.provide_core_engine()`; conectar `LLMCapability` al `BaseLLMAdapter` configurado; añadir `ollama` a `SystemProviders.provide_cognitive_engine()` y `SystemConfiguration.validate_production_readiness()`; reemplazar acceso a atributos privados en `LearningEngine` por un método público en `CognitiveEngine`.
- **Criterios de aceptación:** Con `JARVIS_INFRA_MODE=real`, ninguna llamada en `Orchestrator`/`LLMCapability`/`LearningEngine` instancia `MockLLMAdapter` ni `DummyLLMClient`.
- **Pruebas requeridas:** Tests DI verificando tipo de adaptador en `ReflectionEngine`, `InternalCritic` y `LLMCapability` bajo `real` vs `mock`; contract tests con HTTP mockeado de respuestas OpenAI/Anthropic/Ollama.
- **Riesgos:** Falla de tests existentes que esperan respuestas fijas de `MockLLMAdapter`; en `JARVIS_INFRA_MODE=mock` mantener `MockLLMAdapter` explícito vía DI.
- **Prioridad:** P0.
- **Resultado esperado:** Cerebro cognitivo conectado a proveedores reales por primera vez.

#### `TASK-D2`: Tool Calling Estructurado, Historial Multi-Turno y Streaming en Adaptadores
- **Problema que resuelve:** Adaptadores solo aceptan un prompt simple sin historial, sin *function calling* ni *streaming*, y `ReasoningEngine:76,93` hardcodea/sobrescribe capacidades.
- **Archivos afectados:** `codigo/jarvis/adapters/{contracts,base,openai_adapter,anthropic_adapter,ollama_adapter,mock_adapter}.py`, `codigo/jarvis/cognition/{reasoning,translation}.py`.
- **Dependencias:** `TASK-D1`.
- **Cambios necesarios:** Ampliar `LLMRequest` con `messages` (historial `system`/`user`/`assistant`/`tool`), `tools` (JSON Schema), `response_format` y `stream: bool`; implementar `generate_stream()` y parseo nativo de `tool_calls`; actualizar `ReasoningEngine` para recibir dinámicamente las capacidades reales registradas en `CapabilityRegistry` y eliminar el overwrite de `context_data["target"]` (excepto flag explícito legacy).
- **Criterios de aceptación:** El LLM recibe esquema dinámico de capacidades disponibles y puede invocar herramientas con argumentos tipados y conversaciones multi-turno.
- **Pruebas requeridas:** Tests unitarios y de contrato para historial multi-turno, *tool calls* y respuestas en *streaming*.
- **Riesgos:** Cambios en `LLMRequest` (dataclass frozen); mantener campos nuevos con defaults opcionales para 100% retrocompatibilidad.
- **Prioridad:** P1.
- **Resultado esperado:** Capacidad real de agencia e interacción conversacional.

#### `TASK-D3`: `ModelRouter`, Fallback entre Proveedores, Control de Tokens, Context Window y Costes
- **Problema que resuelve:** Ausencia de enrutamiento, *fallback*, conteo de tokens, límite de ventana y cálculo real de costes (`EvaluationEngine` hardcoded).
- **Archivos afectados:** Nuevo `codigo/jarvis/adapters/router.py`, `codigo/jarvis/cognition/improvement.py`, `codigo/jarvis/governance/engine.py`, `codigo/jarvis/bootstrap/providers.py`.
- **Dependencias:** `TASK-D1`, `TASK-D2`.
- **Cambios necesarios:** Crear `ModelRouter` (implementa `BaseLLMAdapter`) con cadena primaria + fallbacks configurables, contador de tokens/recorte de ventana de contexto y tabla de tarifas por modelo usando `usage_tokens` reales; integrar cuotas de tokens/coste por `workspace_id` en `GovernanceEngine`; sustituir `cost_usd=0.0002` en `EvaluationEngine` por cálculo real basado en telemetría.
- **Criterios de aceptación:** Caída simulada (HTTP 500/429) del proveedor primario conmuta al secundario; exceso de presupuesto o contexto es rechazado o truncado de forma determinista.
- **Pruebas requeridas:** Tests de failover automático OpenAI→Anthropic/Ollama, truncado de contexto y bloqueo por cuota de tokens.
- **Riesgos:** Discrepancias en conteo de tokens sin SDK oficial; usar `usage` devuelto por el proveedor y estimador conservador antes de enviar.
- **Prioridad:** P1.
- **Resultado esperado:** Operación resiliente y económicamente controlada de LLMs.

---

### FASE E — Agentes y Automatización

#### `TASK-E1`: Reemplazar `SpecializedAgents` Simulados por Agentes Reales y Corregir `SwarmOrchestrator`
- **Problema que resuelve:** 6 agentes especializados son f-strings mock; `SwarmOrchestrator` espera `AgentProposed`/`AgentVoted` jamás emitidos; `test_phase9_swarm.py` hace timeouts de 10s.
- **Archivos afectados:** `codigo/jarvis/agents/specialized/specialized_agents.py`, `codigo/jarvis/agents/orchestration.py`, `codigo/jarvis/agents/capabilities/ostool.py`, `tests/test_phase9_swarm.py`.
- **Dependencias:** `TASK-D2`, `TASK-C3`.
- **Cambios necesarios:** Dotar a los agentes especializados de bucle ReAct acotado consumiendo `CognitiveEngine` + capacidades autorizadas y registrándolos en DI; emitir `AgentProposed` y `AgentVoted` reales en el flujo Swarm; reemplazar el monkeypatch roto de `test_phase9_swarm.py` para probar el protocolo completo en `< 1s`; reemplazar o marcar explícitamente `OSToolCapability` como dev-only.
- **Criterios de aceptación:** Cada agente especializado ejecuta tareas reales delegando capacidades seguras; los 16 tests de `test_phase9_swarm.py` pasan sin `KeyError` ni timeouts de 10s.
- **Pruebas requeridas:** Suite completa de Swarm (< 5s total) y tests de integración multiagente con `MockLLMAdapter` estructurado.
- **Riesgos:** Loops infinitos en agentes autónomos; imponer `max_steps` y `ResourceQuotaPolicy` estricto por misión.
- **Prioridad:** P1.
- **Resultado esperado:** Agentes con agencia real y consenso funcional.

#### `TASK-E2`: Flujo Completo de Confirmación Humana (ADR-002)
- **Problema que resuelve:** `UserGatekeeper` y `ResponseFormatter` piden `[SI]/[NO]` pero no existe forma de confirmar y reanudar una misión (`RISK-018`).
- **Archivos afectados:** `codigo/jarvis/core/engine.py`, `codigo/jarvis/gateway/api.py`, `codigo/jarvis/persistence/sqlite_snapshot_engine.py`, `codigo/jarvis/events/contracts.py`.
- **Dependencias:** `TASK-B1`, `TASK-C2`.
- **Cambios necesarios:** Persistir snapshot del `ExecutionPlan` pendiente en `SQLiteSnapshotEngine` al lanzar `UserConfirmationRequiredException`, emitir evento `ConfirmationRequested`, exponer endpoint `POST /api/v1/missions/{mission_id}/confirm` (con validación de usuario/workspace) para aprobar/rechazar y reanudar la ejecución desde el Core.
- **Criterios de aceptación:** Una acción sensible queda en `WAITING_CONFIRMATION`, acepta `[SI]` vía API/CLI, ejecuta una sola vez (idempotente) y ante `[NO]` transita a `CANCELLED`/`FAILED`.
- **Pruebas requeridas:** Test E2E de flujo completo confirmación + rechazo + intento de confirmación desde otro workspace (rechazado con 403).
- **Riesgos:** Expiración de confirmaciones pendientes; añadir TTL a solicitudes de confirmación.
- **Prioridad:** P1.
- **Resultado esperado:** ADR-002 plenamente operativo de extremo a extremo.

#### `TASK-E3`: Sistema Real de Skills Ejecutables y Soporte Nativo de MCP (Cliente y Servidor)
- **Problema que resuelve:** Carencia total de MCP (0%) y de Skills reales (5%).
- **Archivos afectados:** Nuevos subpaquetes `codigo/jarvis/skills/` y `codigo/jarvis/mcp/`, más integración en `bootstrap/providers.py` y `agents/capabilities/registry.py`.
- **Dependencias:** `TASK-B3`, `TASK-B4`, `TASK-D2`.
- **Cambios necesarios:** Implementar cargador/validador de Skills declarativas (metadatos, instrucciones, herramientas requeridas verificadas contra `GovernanceEngine`); integrar SDK/protocolo oficial MCP (transporte `stdio` y HTTP/SSE con allowlist de servidores, aislamiento por workspace y timeouts) exponiendo herramientas MCP como `BaseCapability` gobernadas.
- **Criterios de aceptación:** JARVIS descubre herramientas desde un servidor MCP de prueba, las valida contra permisos del workspace y las ejecuta dentro de `CapabilitySandbox` y `GovernanceEngine`.
- **Pruebas requeridas:** Tests de integración con servidor MCP local mock (`stdio`), bloqueo de herramientas MCP no autorizadas y timeout en herramienta MCP colgada.
- **Riesgos:** Riesgos de seguridad por servidores MCP externos o inyección en descripciones de tools (*tool poisoning*); mitigar con firma/allowlist y sanitización.
- **Prioridad:** P2.
- **Resultado esperado:** Extensibilidad estándar del ecosistema IA mediante Skills y MCP.

---

### FASE F — Memoria y Contexto

#### `TASK-F1`: Completar ARB-19 (Gates 2, 3 y 4) y Corregir `PersistentVectorProvider`
- **Problema que resuelve:** ARB-19 está aislado en Gate 1 sin replay real ni búsqueda FTS5 (`RISK-020`), y `PersistentVectorProvider.forget()` no persiste en SQLite (`RISK-017`).
- **Archivos afectados:** `codigo/jarvis/events/event_store.py`, `codigo/jarvis/events/persistent_event_store.py`, `codigo/jarvis/memory/store.py`, `codigo/jarvis/memory/engine.py`, `codigo/jarvis/memory/persistent_vector_provider.py`, `codigo/jarvis/core/orchestrator.py`, `codigo/jarvis/bootstrap/container.py`.
- **Dependencias:** `TASK-A2`, `TASK-B4`.
- **Cambios necesarios:** Añadir `get_events_after_rowid(last_rowid, event_types)` en `EventStore`/`PersistentEventStore`; añadir `workspace_id` a `CognitiveMemoryStore.update_lifecycle()`, máquina de estados completa (`PROPOSED -> ACTIVE -> ARCHIVED -> FORGOTTEN` sin retrocesos) y método `search_fts(workspace_id, query, limit)` con BM25; conectar `CognitiveMemoryEngine` en `DependencyContainer` bajo `GovernanceEngine` y en `Orchestrator` tratando memorias como datos no confiables (anti-prompt-injection); implementar `update_lifecycle()` y `list_by_workspace()` en `PersistentVectorProvider`.
- **Criterios de aceptación:** Replay real reconstruye la proyección SQLite desde `PersistentEventStore` tras borrar la DB de memoria; `forget()` elimina de FTS5 y de `vector_memory`; búsqueda BM25 respeta aislamiento estricto por workspace.
- **Pruebas requeridas:** Tests E2E de destrucción de `cognitive_memory.db` y reconstrucción desde `PersistentEventStore`; tests cross-tenant en `update_lifecycle` y `search_fts`.
- **Riesgos:** Bloqueos SQLite por contención entre `PersistentEventStore` y `CognitiveMemoryStore`; usar conexiones separadas por DB y transacciones breves.
- **Prioridad:** P1.
- **Resultado esperado:** Segundo Cerebro persistente, trazable y recuperable en producción.

#### `TASK-F2`: Historial Conversacional Persistente y Pipeline RAG Real
- **Problema que resuelve:** Sin historial multi-turno por sesión ni ingestión/búsqueda documental escalable.
- **Archivos afectados:** Nuevos módulos en `codigo/jarvis/memory/conversation.py` y `codigo/jarvis/memory/rag.py`, `codigo/jarvis/core/context_manager.py`.
- **Dependencias:** `TASK-D2`, `TASK-F1`.
- **Cambios necesarios:** Persistir turnos de conversación (`session_id`, `workspace_id`, `role`, `content`, `token_count`) en SQLite con ventana deslizante y resumen; añadir *chunking* documental, caché de embeddings y búsqueda híbrida (FTS5 BM25 + coseno vectorial con índice o pre-filtrado).
- **Criterios de aceptación:** Sesiones conservan contexto tras reiniciar el servidor y citan fragmentos recuperados aislados por workspace.
- **Pruebas requeridas:** Tests de continuidad conversacional tras reinicio y aislamiento RAG multi-tenant.
- **Riesgos:** Explosión de ventana de contexto; imponer presupuesto de tokens en `ContextManager`.
- **Prioridad:** P2.
- **Resultado esperado:** Asistente contextual con memoria conversacional y documental real.

---

### FASE G — Testing y Certificación

#### `TASK-G1`: Sanear Tests Engañosos y Reparar `test_closure_gates*` y `test_phase19_gate1_storage.py`
- **Problema que resuelve:** 2 archivos con 0 tests, bug de precedencia en línea 214 de ARB-19, DB en raíz en ARB-19, y fugas de `os.environ`.
- **Archivos afectados:** `tests/test_closure_gates.py`, `tests/test_closure_gates_arb16.py`, `tests/test_phase19_gate1_storage.py`, `tests/test_phase15_recovery.py`, `tests/test_phase16_observability.py`, `tests/conftest.py`.
- **Dependencias:** `TASK-A1`, `TASK-E1`.
- **Cambios necesarios:** Convertir `run_gate_*` en funciones `test_*` con `assert` estrictos usando `tmp_path` y `try/finally`; corregir paréntesis en `test_phase19_gate1_storage.py:214` y usar `tmp_path`; restaurar `os.environ` vía `monkeypatch` en tests que lo mutan; añadir verificación automática de fugas de hilos en `conftest.py`.
- **Criterios de aceptación:** 0 archivos `test_*.py` con 0 tests; toda la suite corre en `< 30s` con `0` fugas de `os.environ` o archivos `.db` en la raíz del repo.
- **Pruebas requeridas:** Ejecución completa `pytest -p no:cacheprovider --cov=jarvis` verificando integridad del working tree tras la corrida.
- **Riesgos:** Descubrir fallos reales previamente ocultos por aserciones laxas; corregir el código fuente, nunca relajar tests.
- **Prioridad:** P1.
- **Resultado esperado:** Suite de pruebas honesta, rápida y determinista.

#### `TASK-G2`: Ampliar Cobertura Crítica, Contract Tests, Concurrencia y Carga
- **Problema que resuelve:** Cobertura insuficiente en `AnthropicAdapter` (48%), `file_read.py` (73%), `PersistentEventStore` (73%), y ausencia de tests de concurrencia, seguridad HTTP y rendimiento.
- **Archivos afectados:** Nuevos `tests/test_security_integration.py`, `tests/test_concurrency_core.py`, `tests/test_adapters_contracts.py`, `tests/test_performance_benchmarks.py`.
- **Dependencias:** `TASK-B1`, `TASK-C2`, `TASK-D1`.
- **Cambios necesarios:** Cubrir caminos de éxito y error HTTP de `AnthropicAdapter`, lectura real confinada y bloqueo de symlinks en `file_read.py`, pruebas concurrentes (20+ hilos) sobre `CoreEngine`, `RateLimiter`, `CircuitBreaker` y `CognitiveMemoryStore`, y benchmarks de latencia/memoria bajo 1,000 misiones.
- **Criterios de aceptación:** Cobertura >= 90% en todos los módulos críticos (`adapters/`, `gateway/api.py`, `security/`, `persistence/`, `memory/`), 0 race conditions bajo estrés.
- **Pruebas requeridas:** Ejecución de la nueva batería en CI con `JARVIS_AUTH_ENABLED=true` y `false`.
- **Riesgos:** Flakiness en tests temporales/concurrencia; usar primitivas de sincronización deterministas (`threading.Barrier`/`Event`) en lugar de `time.sleep()`.
- **Prioridad:** P1.
- **Resultado esperado:** Certificación técnica confiable antes de operación continua.

---

### FASE H — Rendimiento

#### `TASK-H1`: Acotar Estructuras en Memoria, Migrar HTTP a `httpx` Async y Cerrar Recursos
- **Problema que resuelve:** Fugas RAM en `EnterpriseLogger`/`SQLiteLogger`/`RateLimiter`/`ResourceQuotaPolicy`, bloqueo síncrono de `urllib`, creación de pools por llamada en `CapabilitySandbox`, y falta de cierre de bus/DBs en `RuntimeEngine.shutdown()` (`RISK-010`, `RISK-022`).
- **Archivos afectados:** `codigo/jarvis/observability/logger.py`, `codigo/jarvis/resilience/rate_limiter.py`, `codigo/jarvis/governance/engine.py`, `codigo/jarvis/agents/capabilities/sandbox.py`, `codigo/jarvis/runtime/engine.py`, `codigo/jarvis/adapters/*.py`, `codigo/jarvis/memory/embedding.py`.
- **Dependencias:** `TASK-A3`, `TASK-D1`.
- **Cambios necesarios:** Reemplazar `self._logs: List` en `EnterpriseLogger` por `deque(maxlen=...)` (y en `SQLiteLogger` no duplicar almacenamiento en RAM); añadir limpieza periódica/TTL en `RateLimiter`, `SessionManager` y `ResourceQuotaPolicy`; reutilizar `ThreadPoolExecutor` acotado o aislamiento por proceso en `CapabilitySandbox` sin esperar indefinidamente tras timeout; cerrar `SystemEventBus` y stores SQLite en `RuntimeEngine.shutdown()`; migrar adaptadores a `httpx` con `Client`/`AsyncClient` compartido y pooling.
- **Criterios de aceptación:** Memoria RSS estable (< 5% crecimiento) tras 10,000 misiones; 0 hilos o descriptores SQLite huérfanos tras `RuntimeEngine.shutdown()`.
- **Pruebas requeridas:** Test de estrés prolongado midiendo RSS con `tracemalloc`/`psutil` y conteo de `threading.active_count()` antes/después de ciclo completo.
- **Riesgos:** Cambios en `httpx` mockeado en tests existentes que parchean `urllib.request.urlopen`; actualizar mocks de tests de adaptadores de forma limpia.
- **Prioridad:** P1.
- **Resultado esperado:** Estabilidad de memoria, hilos y conexiones bajo carga sostenida.

---

### FASE I — Operación 24/7

#### `TASK-I1`: Endpoints `/healthz`, `/readyz`, `/metrics`, Logging JSON y `SystemSupervisor` Activo
- **Problema que resuelve:** Health checks simulados, ausencia de métricas Prometheus, logs sin stdout JSON, y `SystemSupervisor` pasivo sin auto-recuperación ni backups reales.
- **Archivos afectados:** `codigo/jarvis/gateway/api.py`, `codigo/jarvis/runtime/{health,supervisor,engine}.py`, `codigo/jarvis/observability/logger.py`, `codigo/jarvis/persistence/backup.py`.
- **Dependencias:** `TASK-A3`, `TASK-H1`.
- **Cambios necesarios:** Exponer `GET /healthz` (liveness), `GET /readyz` (verifica SQLite writable, `EventBus.is_running`, `CoreState.READY`) y `GET /metrics` (latencias, colas, errores, consumo LLM); emitir logs JSON a `stdout` filtrando secretos/PII; implementar loop de supervisión y *self-healing* básico en `SystemSupervisor`; implementar `sqlite3.Connection.backup()` real con rotación de backups; ejecutar `recover_state()` automático por workspace autorizado al arrancar `RuntimeEngine`.
- **Criterios de aceptación:** `/readyz` devuelve `503` si SQLite o EventBus fallan y `200` en estado nominal; al reiniciar tras un kill simulado, las misiones pendientes se reanudan automáticamente y los backups son restaurables.
- **Pruebas requeridas:** Tests de caída simulada de worker/DB, verificación de restauración de backup físico y validación de formato Prometheus/JSON.
- **Riesgos:** Reejecución indeseada en recovery si no hay idempotencia por paso; asegurar checkpoints por paso en `SQLiteSnapshotEngine`.
- **Prioridad:** P1.
- **Resultado esperado:** Base operativa observable, recuperable y apta para 24/7.

---

### FASE J — Producción

#### `TASK-J1`: Empaquetado Desplegable, Contenedorización, Interfaz de Usuario y Soak Test 24/7
- **Problema que resuelve:** Imposibilidad de desplegar e interactuar con JARVIS como producto terminado (sin ASGI en `pyproject.toml`, sin Docker/compose, sin CLI/Web UI, sin certificación de estabilidad continua).
- **Archivos afectados:** `pyproject.toml`, `requirements.txt`, nuevos `Dockerfile`, `docker-compose.yml`, `.env.example`, `codigo/jarvis/__main__.py`, y módulo CLI / Web UI conectado a `/api/v1/missions` + WebSocket.
- **Dependencias:** Todas las fases anteriores (`FASE A` a `FASE I`).
- **Cambios necesarios:** Añadir `uvicorn[standard]` y `websockets` a dependencias y `[project.scripts] jarvis = "jarvis.__main__:main"`; crear `Dockerfile` *non-root* multi-stage con `HEALTHCHECK /readyz` y volúmenes persistentes para SQLite; implementar CLI interactivo y/o UI Web (chat, streaming WS, selector workspace, panel de aprobación ADR-002); ejecutar prueba *soak* continua (24–72h) monitorizando CPU, RAM, latencia p95/p99 y errores.
- **Criterios de aceptación:** Contenedor levanta con `docker compose up`, pasa healthchecks, atiende chat real con IA + memoria + confirmación humana y supera soak test continuo sin fugas ni crashes.
- **Pruebas requeridas:** Smoke test de imagen Docker, test E2E de UI/CLI contra contenedor desplegado y reporte de soak test + auditoría de seguridad previa a release.
- **Riesgos:** Deriva entre configuración de desarrollo y contenedor; validar `.env.example` en CI.
- **Prioridad:** P1/P2 (Cierre a Producción).
- **Resultado esperado:** Sistema JARVIS IA listo para entrega en producción controlada.

---

## 17. Veredicto Definitivo

### Respuestas Directas a las 12 Preguntas de Veredicto

1. **¿Qué tan avanzado está realmente JARVIS?**
   Está aproximadamente al **24% de madurez real** respecto a un sistema de IA en producción. Posee una base estructural *event-driven* prometedora (`SystemEventBus`, `PersistentEventStore`, `DependencyContainer`, `CognitiveMemoryStore` Gate 1), pero la capa de aplicación, IA, seguridad, herramientas reales, interfaz y operación continua están rotas, simuladas o desconectadas.

2. **¿Qué funcionalidades son completamente reales?**
   El bus de eventos particionado con *backpressure* y aislamiento de excepciones (`SystemEventBus`), la inmutabilidad profunda de `SystemEvent`, la persistencia básica de eventos en SQLite WAL (`PersistentEventStore`), el contenedor IoC (`DependencyContainer`), la validación anti-traversal en `ObsidianCapability`, el aislamiento temporal de ejecución (`CapabilitySandbox`, con el bug de bloqueo en timeout) y la capa de almacenamiento/idempotencia/FTS5 de ARB-19 Gate 1 (`CognitiveMemoryStore`).

3. **¿Qué funcionalidades son simuladas?**
   Los 6 agentes especializados (`ResearchAgent`, `CodingAgent`, `PlanningAgent`, `AnalysisAgent`, `MemoryAgent`, `ValidationAgent`), `LLMCapability` (`DummyLLMClient`), `OSToolCapability`, todo el razonamiento/crítica/reflexión cuando `Orchestrator` corre normalmente (`MockLLMAdapter`), `EvaluationEngine` (`cost_usd=0.0002`), `DeterministicEmbeddingProvider` (bag-of-words MD5), `PluginLoader` (no carga código), `BackupManager` (no respalda archivos) y `GenericComponentHealthChecker` (devuelve `HEALTHY` sin comprobar salud real).

4. **¿Qué partes están incompletas?**
   La API FastAPI (sin auth ni arranque de Core), la confirmación humana ADR-002 (no se puede responder ni reanudar), el Swarm multiagente (nadie emite propuestas ni votos), `LearningEngine` (pasos fijos hardcoded y sin recibir `ReflectionReport`), ARB-19 (solo Gate 1, sin búsqueda FTS5 ni replay real), `CoreEngine.recover_state` (sin snapshots ni ejecución al arranque) y `SystemSupervisor` (sin loop de monitoreo ni recuperación).

5. **¿Qué partes están mal diseñadas?**
   `CoreEngine` mutando estado global `READY/RUNNING` (impide concurrencia), `Orchestrator` ignorando fallos de agentes y silenciando excepciones de memoria con `except Exception: pass`, la arquitectura dual de herramientas (`BaseTool` vs `BaseCapability`) y de suscriptores Swarm (`AgentDispatcherSubscriber` vs `AgentRuntime`), los ciclos `agents <-> core` y `bootstrap <-> gateway`, la mezcla de ARB-19 dentro de `memory/engine.py` sombreando tipos de `memory/contracts.py`, y el paquete `security/` roto tanto en lógica (`AuthenticationManager`) como en criptografía.

6. **¿Cuáles son sus mayores vulnerabilidades?**
   Ausencia total de autenticación y autorización en FastAPI HTTP + WebSocket (P0), *account takeover* en `AuthenticationManager` (P0), RCE sin confirmación ni aislamiento en `ExecutePythonTool` y `ShellCommandTool` (P0), *path traversal* total en `file_tools.py` (P0), criptografía rota en `security/` (P1), DoS por OOM en `RateLimiter` antes de validar workspace (P1), bypass de `GovernanceEngine` fuera de Swarm (P1) y `starlette==0.38.6` con CVE conocido (P1).

7. **¿Qué impide llevarlo a producción?**
   Ocho bloqueos absolutos: (1) el flujo estándar E2E falla internamente y miente `SUCCESS`; (2) FastAPI nunca inicia `CoreEngine` y no tiene autenticación; (3) la IA real está desconectada de `Orchestrator` y `LLMCapability`; (4) la memoria automática está rota en lectura y escritura; (5) existen vulnerabilidades P0 de seguridad; (6) no hay CLI/UI ni `uvicorn`/`websockets` en dependencias; (7) no soporta concurrencia ni operación 24/7; (8) el CI está roto.

8. **¿Puede funcionar 24/7 realmente?**
   **No.** Sufrirá agotamiento de memoria garantizado (`EnterpriseLogger._logs`, `RateLimiter._calls`), posible deadlock en `SQLiteLogger`, fugas de conexiones SQLite e hilos, rechazo masivo de peticiones concurrentes en `CoreEngine`, pérdida de registros de workspaces autorizados en cualquier reinicio, y ausencia de health checks reales, `/readyz`, auto-recuperación y rotación.

9. **¿Qué tendría que reconstruirse?**
   Debe reescribirse por completo `codigo/jarvis/security/`, reemplazarse los 6 `SpecializedAgents` y `IntentAnalyzer` regex, rediseñarse `CoreEngine`/`Orchestrator` para concurrencia y cableado real de IA/memoria, rehacerse `adapters/` para soportar *function calling*, historial, *streaming* y `httpx` asíncrono, y construirse desde cero Skills, MCP e Interfaz.

10. **¿Qué debería conservarse?**
    Deben conservarse (con endurecimiento puntual) el diseño base de `SystemEvent`/`_deep_freeze` y `SystemEventBus` particionado, `PersistentEventStore` (ampliándolo con `get_events_after_rowid`), `DependencyContainer`, `CapabilitySandbox` (arreglando el pool/timeout), `ObsidianCapability` (como modelo de confinamiento de rutas), `DistributedTracing`, `SQLiteMetricsEngine` y los cimientos CQRS de `CognitiveMemoryStore` (ARB-19).

11. **¿Cuánto trabajo falta?**
   Faltan **10 fases completas de ingeniería** (`FASE A` a `FASE J` del Plan Maestro) equivalentes aproximadamente a **12 a 18 semanas de trabajo de ingeniería senior** para cerrar estabilización, seguridad, refactorización arquitectónica, integración real de IA/agentes/memoria/MCP/skills, certificación de pruebas, observabilidad, interfaz y operación 24/7.

12. **¿Cuál es el siguiente paso técnico más importante?**
    Ejecutar inmediatamente la **FASE A (Estabilización)** empezando por **`TASK-A1` y `TASK-A3`**: reparar la propagación real de errores y mapeo de capacidades en `Orchestrator`/`CoreEngine`/`IntentAnalyzer`, arreglar el arranque del Core vía `lifespan` en FastAPI y cerrar el deadlock de `SQLiteLogger`, seguido inmediatamente por **`TASK-B1`/`TASK-B2`/`TASK-B3`** (seguridad P0). No se debe añadir ninguna funcionalidad nueva ni reclamar avance de fases hasta que una petición real HTTP/CLI pase por IA real sin mentir sobre su resultado y detrás de autenticación real.

---

### Clasificación Oficial Final

| Nivel | Descripción | ¿Cumple JARVIS IA? | Razón Verificada |
| :--- | :--- | :---: | :--- |
| `NO FUNCIONAL` | El código no compila o no arranca ni en tests. | Superado | Arranca en memoria y pasa 344 tests aislados/mockeados. |
| **`PROTOTIPO`** | **Esqueleto arquitectónico con componentes aislados o simulados funcionales en laboratorio, pero con flujo principal E2E roto, IA mayormente mockeada, sin auth ni UI.** | **SÍ (NIVEL ACTUAL)** | **Evidenciado por prueba E2E fallida silenciosamente (`general_processor`), 5 subpaquetes huérfanos, IA desconectada de DI en `Orchestrator` y API sin auth ni `core.start()`.** |
| `FUNCIONAL EN DESARROLLO` | El flujo E2E principal funciona de verdad con IA real, memoria real y errores honestos en entorno local. | **NO** | Fallan flujo E2E estándar, lectura/escritura automática de memoria y conexión de LLMs reales en `Orchestrator`/`LLMCapability`. |
| `BETA` | Todas las funciones clave operativas con usuarios de prueba, auth básica y observabilidad inicial. | **NO** | Carece de Auth/AuthZ HTTP/WS, Skills, MCP, UI/CLI, historial multi-turno y confirmación ADR-002 completa. |
| `PREPRODUCCIÓN` | Seguridad endurecida, pruebas de carga/concurrencia superadas, CI verde y operación 24/7 estable. | **NO** | Vulnerabilidades P0, OOM/deadlock en logs, CI roto, sin soak test ni concurrencia en Core. |
| `PRODUCCIÓN LIMITADA` | Desplegado para grupo controlado con monitoreo, alertas, backups y SLAs definidos. | **NO** | No desplegable en limpio (`uvicorn`/`websockets` faltantes, sin containerización ni health checks reales). |
| `PRODUCCIÓN` | Sistema maduro, seguro, observable, escalable, certificado 24/7 con cobertura de contrato y operación continua. | **NO** | Puntuación Global Ponderada **24.23 / 100**. |

---

**Fin de la Auditoría Forense 360°.**

---

## Anexo 19: Evaluación Post-Remediación y Estado Real (Fases 0 y D–J)

Tras la auditoría forense inicial (**24.23 / 100 — `PROTOTIPO`** en la Sección 14) y la consolidación de las Fases A–C, se ejecutó el programa de remediación sobre la rama `jarvis_forensic_audit` (`Fases 0` y `D–J`, más el cierre de trazabilidad, arranque `from_env()`/`RuntimeEngine` y ciclo de vida de sesiones). Aplicando exactamente las **mismas 15 dimensiones y pesos de la Sección 14**, la evaluación verificada alcanza **`87.57 / 100`**, clasificado honestamente como **`PREPRODUCCIÓN`** según los criterios de la Sección 17 (seguridad endurecida, bootstrap funcional, pruebas de carga y UI/CLI verificados en local; pendiente de build/ejecución en Docker Engine y prueba continua en vivo con APIs externas para declarar `PRODUCCIÓN`).

### 1. Reevaluación Exacta sobre las 15 Dimensiones y Pesos de la Sección 14

| # | Dimensión | Base (0–100) | Actual (0–100) | Peso | Ponderada Base | Ponderada Actual | Evidencia Verificada y Brechas Pendientes |
| :-: | :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| 1 | **Arquitectura** | 42 | **95** | 10% | 4.20 | **9.50** | `ConstitutionValidator` `5/5`, `0` ciclos DAG (`test_phase_c_architecture.py`), `CoreEngine` no bloqueante, `SessionManager`/`WorkspaceRegistry` persistentes y `MemoryEngine.close()`. |
| 2 | **Backend** | 34 | **93** | 8% | 2.72 | **7.44** | `create_api_app()` carga `SystemConfiguration.from_env()`, `create_runtime_api_app` arranca `RuntimeEngine` + watchdog en `lifespan`, `websockets>=12.0` declarado, `/auth/login`, `/auth/logout`, `/workspaces`, `user_id` y `text_output` cableados (`jarvis serve` probado con mock de `uvicorn.run`). |
| 3 | **Inteligencia artificial** | 15 | **84** | 10% | 1.50 | **8.40** | `GeminiAdapter` (`v1beta`, `responseMimeType: application/json`), `OllamaAdapter` (`/api/chat` + `format: json` + `OLLAMA_HOST`), `ModelRouter`, salida real preservada en `Orchestrator` y `workspace_id` aislado fuera del JSON `Contexto:`. Validado con `httpx.MockTransport` sin soak test contra API externa en vivo. |
| 4 | **Agentes** | 20 | **86** | 8% | 1.60 | **6.88** | Bucle ReAct acotado, `SwarmOrchestrator` reactivo, `ToolCache` multi-tenant, propagación de metadata en `AgentExecutor` y `CapabilitySandbox` no bloqueante. Cobertura parcial (~63%) en `specialized_agents.py`. |
| 5 | **Memoria** | 28 | **91** | 7% | 1.96 | **6.37** | ARB-19 cursor incremental `get_events_after_rowid()`, SQLite **FTS5 BM25 + Vector RRF**, `GeminiEmbeddingProvider`/`OllamaEmbeddingProvider`, `ConversationStore` multi-turno, creación automática de subdirectorios padre y cierre ordenado (`MemoryEngine.close()`, `_closed` en `PersistentVectorProvider`). |
| 6 | **Skills** | 5 | **85** | 2% | 0.10 | **1.70** | `SkillLoader` declarativo de `SKILL.md` + `SkillExecutionCapability` y exposición en `/api/v1/system/status`. Catálogo de ejemplo acotado. |
| 7 | **MCP** | 0 | **85** | 2% | 0.00 | **1.70** | Cliente MCP (`StdioMCPTransport` + `StreamableHTTPMCPTransport`), `MCPToolCapabilityBridge` y `MCPRegistry` (`list_servers`, `list_tools`) cableados en `/system/status`. Probado con transporte simulado. |
| 8 | **Seguridad** | 18 | **91** | 12% | 2.16 | **10.92** | Auth HTTP/WS fail-closed (`JARVIS_AUTH_ENABLED=true`), SQLite como fuente única multi-proceso (`auth_sessions`, hash `SHA-256`), purga al rotar `JARVIS_API_TOKEN`, `cleanup_expired()` en RAM+SQLite, `POST /api/v1/auth/logout`, `jarvis token revoke`; `30 passed in 13.33s` (`test_phase_b_security.py` + `test_phase_i_j_sre_cli.py`). |
| 9 | **Calidad del código** | 44 | **87** | 5% | 2.20 | **4.35** | `compileall` exit `0`, AST `ConstitutionValidator` `5/5`, cobertura `88.50%`. `ruff.exe` bloqueado localmente por política Windows (`WinError 4551`). |
| 10 | **Pruebas** | 46 | **92** | 6% | 2.76 | **5.52** | `426 passed in 105.35s`, `88.50%` cobertura (`8,558` stmts), `14 passed in 3.40s` rendimiento + DAG (`test_performance.py` + `test_phase_c_architecture.py`), `30 passed` seguridad/SRE con E2E `GeminiAdapter` + `.env` + `OllamaAdapter`, `ROOT_DB_COUNT=0`. Sin tests E2E en navegador ni Docker. |
| 11 | **Rendimiento** | 25 | **88** | 5% | 1.25 | **4.40** | Suite estándar `426 passed in 55.81s`, WebSocket con `anyio.to_thread.run_sync`, `ToolCache`, pool acotado y `test_performance.py` + DAG en `3.40s`. Sin prueba multi-nodo. |
| 12 | **Operación 24/7** | 15 | **80** | 7% | 1.05 | **5.60** | `create_runtime_api_app` arranca `RuntimeEngine` y watchdog en Docker/ASGI, carga automática de `.env`, auto-creación de directorios SQLite, `/healthz`, `/readyz`, `/metrics` y `BackupManager`. `GenericComponentHealthChecker` sigue evaluando estados/flags en proceso (sin sondas I/O profundas ni soak 24/7 real). |
| 13 | **Interfaz** | 5 | **87** | 3% | 0.15 | **2.61** | Consola Next.js 14 TypeScript (`frontend/`, `jarvisApi.ts` en git, tarjeta **"Respuesta de JARVIS"**, login/logout/workspaces y preview `last_output`, `tsc --noEmit` + `next build` standalone `exit 0`) y CLI `jarvis` (`serve\|mission\|chat\|health\|backup\|token create/revoke\|workspace add/list`). |
| 14 | **Documentación** | 38 | **90** | 3% | 1.14 | **2.70** | `README.md`, `RUNBOOK_24_7.md`, `.env.example` y Anexo 19 alineados a las variables, rutas y límites reales del código. |
| 15 | **Preparación para producción** | 12 | **79** | 12% | 1.44 | **9.48** | Stack Python + Next.js compilado y probado localmente con bootstrap real, carga nativa de `.env`, rutas SQLite anidadas, `websockets>=12.0`, `pip install --no-deps .` en `Dockerfile` y paths/Ollama en `docker-compose.yml`. Manifiestos Docker **no construidos ni ejecutados** (Docker no instalado en este host Windows). |
| — | **GLOBAL PONDERADA** | — | — | **100%** | **24.23** | **87.57** | **Clasificación: `PREPRODUCCIÓN`** (pendiente de build/run Docker y soak externo para `PRODUCCIÓN`). |

### 2. Cadena Trazable de Commits (`jarvis_forensic_audit`)

1. **`6b18c35`** — Importación de Fases A–C certificadas desde `audit_forensic_jarvis`.
2. **`e08a5ac`** — Portabilidad de avances Swarm D–I y serialización `mappingproxy` en `PersistentEventStore`.
3. **`fe8a36f` (Fase D)** — `GeminiAdapter`, `OllamaAdapter` (`/api/chat` + tools + NDJSON) y `ModelRouter`; retiro de OpenAI/Anthropic.
4. **`ef0d426` (Fase E)** — **ADR-002** (`/confirm`), bucle ReAct en agentes, `SwarmOrchestrator`, loader `SKILL.md` (`skills/`) y cliente MCP (`mcp/`).
5. **`5526057` (Fase F)** — Cursor `get_events_after_rowid()`, embeddings Gemini/Ollama, búsqueda híbrida FTS5 BM25 + Vector RRF y `ConversationStore`.
6. **`edf1514` (Fases G–H)** — Async WS I/O, `CapabilitySandbox` acotado, `ToolCache`, caché AST en `ConstitutionValidator` y benchmark de `1,000` misiones.
7. **`c8d85e9` (Fases I–J)** — Redacción de secretos/JSON, `/metrics`, `/healthz`, `/readyz`, `/api/v1/missions`, `/api/v1/system/status`, `BackupManager` SQLite, watchdog, CLI, Next.js UI y manifiestos Docker.
8. **`459c08a` (Cierre 1)** — Trackeo de `frontend/src/lib/jarvisApi.ts`, cableado de `ModelRouter.get_all_usage`/`adapters` y `MCPRegistry.list_servers`, persistencia SQLite en `SessionManager`, `/api/v1/auth/login`, `/api/v1/workspaces` y CLI `token`/`workspace`.
9. **`6d16770` (Cierre 2)** — `create_api_app()` leyendo `from_env()`, `create_runtime_api_app` en `jarvis serve`/`Dockerfile`, `websockets>=12.0`, overrides de contenedor en `docker-compose.yml`, `SessionManager.cleanup_expired()` en SQLite + validación multi-proceso + `purge_by_source()`, `/api/v1/auth/logout`, `jarvis token revoke`, propagación de `user_id`/`workspace_id`/`text_output`, login/workspaces en UI, `MemoryEngine.close()` + guard `_closed` y aislamiento de tests Phase 17/18.
10. **Cierre 3 (`fix(live-llm-readiness)`)** — Preservación de respuesta real en `Orchestrator`/`AgentExecutor`, aislamiento de `workspace_id` fuera del JSON `Contexto:`, creación automática de carpetas padre en los 7 almacenes SQLite, cargador nativo `.env` (`load_dotenv_file`), modo JSON nativo en `GeminiAdapter`/`OllamaAdapter` (`responseMimeType`/`format`) + degradación segura de reflexión post-éxito + `OLLAMA_HOST`, y tarjeta **"Respuesta de JARVIS"** en `frontend/src/app/page.tsx`.

### 3. Evidencia Exacta Post-Edición y Divulgación de Host

- **`python -m compileall -q codigo tests`:** `exit 0`.
- **`ConstitutionValidator(base_path='.').validate()`:** `True 5/5 (0 violations)`.
- **Suite estándar (`JARVIS_AUTH_ENABLED=false`, `--ignore=tests/test_benchmark_1000_missions.py`):** `426 passed in 55.81s`.
- **Rendimiento + DAG (`tests/test_performance.py tests/test_phase_c_architecture.py`):** `14 passed in 3.40s` (`0` ciclos DAG).
- **Seguridad + Auth/Bootstrap/SRE + E2E Gemini/`.env` (`JARVIS_AUTH_ENABLED=true`: `tests/test_phase_b_security.py tests/test_phase_i_j_sre_cli.py`):** `30 passed in 13.33s`.
- **Regresión completa + cobertura (`JARVIS_AUTH_ENABLED=false`, `--cov=jarvis --cov-fail-under=85`):** `426 passed in 105.35s`, cobertura **`88.50%`** (`89%`) sobre `8,558` sentencias.
- **Frontend Next.js (`frontend/`):** `tsc --noEmit` (`0` errores) y `next build` (`Route / 5.61 kB`, `First Load JS 92.8 kB`, `.next/standalone/server.js = True`).
- **Higiene:** `ROOT_DB_COUNT=0`.
- **Elementos no ejecutados o bloqueados en este host Windows:**
  - `Docker` no está instalado localmente; los archivos `Dockerfile`, `frontend/Dockerfile` y `docker-compose.yml` no se han construido ni ejecutado.
  - `ruff.exe` fue bloqueado por política Windows (`WinError 4551`); sintaxis/invariantes validados vía `compileall`, `ConstitutionValidator` (`5/5`) y `.github/workflows/ci.yml`.
  - `@next/swc-win32-x64-msvc.node` falló al cargarse en Win32 (`no es una aplicación Win32 válida`); el build se realizó con `@next/swc-wasm-nodejs`.
  - `jarvis serve` se validó con mock de `uvicorn.run` y `GeminiAdapter`/`OllamaAdapter`/`MCPClient` mediante transportes simulados.

**Fin de la Evaluación Post-Remediación.**

---

## Anexo 20 — Certificación Swarm Fase 11 (8 Compuertas de Producción 24/7)

### 1. Resumen de Cierre por Compuerta

1. **Persistencia real:** `WhatsAppChannelAdapter` persiste política (`whatsapp_policy`) y cola Copiloto (`whatsapp_pending_items`) en SQLite WAL (`codigo/jarvis/gateway/whatsapp_adapter.py`); `FileBackedSecretProvider` cifra tokens OAuth2 en bóveda Fernet (`oauth_vault.json`); `DependencyContainer` separa `admin_identity` (`metadata={"source": "admin_login"}`, registrada antes de `bootstrap_admin`) de tokens estáticos `JARVIS_API_TOKEN` (`"source": "bootstrap_env"`) en `codigo/jarvis/bootstrap/container.py`, preservando las sesiones interactivas de `/api/v1/auth/login` en `auth_sessions` tras reinicios y rotaciones de token bootstrap.
2. **Autonomía controlada:** `BackupManager` implementa scheduler periódico idempotente (`start_periodic_backups()`, `stop_periodic_backups()`, `get_scheduler_status()`, intervalo por defecto `21600` s en modo `real` fuera de `pytest`) y `ProactiveOmnichannelMonitor` expone arranque/parada idempotentes desde UI y `POST /api/v1/integrations/omnicanal/monitor/{start|stop}`, con apagado determinista en `RuntimeEngine.shutdown()`.
3. **Recuperación:** `BackupManager.list_sqlite_backups()`, `restore_sqlite()` atómico (`os.replace`) sobre ruta temporal, verificación `PRAGMA integrity_check`, endpoints `GET/POST /api/v1/system/backups` y CLI `python -m jarvis backup --restore <bak> --db-path <db>`.
4. **Seguridad:** RBAC (`401`/`403`/`200`) cubierto sobre los endpoints nuevos (`monitor/{action}`, `/system/backups`, `/system/health/deep`), usuarios no-root (`jarvis` y `node`) en contenedores Docker, y tokens Bearer mantenidos únicamente en memoria React en el cliente web (sin `localStorage`).
5. **Docker (3 servicios):** Manifiestos actualizados para `jarvis-api` (`Dockerfile` copiando `skills/` y `config/`), `jarvis-web` (`frontend/Dockerfile`) y `jarvis-whatsapp-bridge` (`scripts/whatsapp_bridge/Dockerfile` en `node:20-alpine` con volumen `whatsapp_auth`) en `docker-compose.yml`, junto con job automatizado `docker-smoke` en `.github/workflows/ci.yml`.
6. **Windows 11:** Autoarranque opcional y reversible sin privilegios de Administrador mediante acceso directo `.lnk` en `Startup` (`scripts/install_jarvis_autostart.ps1` / `scripts/uninstall_jarvis_autostart.ps1`, ambos probados con `-DryRun` con salida `0`).
7. **CI/CD:** `.github/workflows/ci.yml` unificado con 4 jobs: `test` (Python 3.11 y 3.12), `lint` (`ruff check --output-format=github`), `frontend` (`npm run typecheck`, `npm run build`, `node --check ../scripts/whatsapp_bridge/server.js`) y `docker-smoke` (levantamiento real de los 3 contenedores, pruebas `/readyz`, persistencia tras `docker compose restart jarvis-api` y validación de no-root `id -u`).
8. **Documentación verificada:** `README.md`, `documentacion/RUNBOOK_24_7.md` y este Anexo 20 reflejan exactamente los números y comportamientos observados tras la última edición.

### 2. Evidencia Verificada Post-Edición (Host Local + Browser Vivo)

- **`python -m compileall -q codigo tests scripts/clap_sentinel.py`:** `exit 0`.
- **`python -m ruff check codigo/ tests/ scripts/clap_sentinel.py`:** **`All checks passed!`** (`0` errores; incluyó corrección de 4 `F821` reales en `core/engine.py` y `core/orchestrator.py` y limpieza de 49 avisos heredados en `tests/`).
- **`python scripts/clap_sentinel.py --self-test`:** `[SELF-TEST PASS] noise=0, single_clap=0, double_clap_380ms=1 (threshold=0.22)` (`exit 0`).
- **Autoarranque Windows 11 (`-DryRun`):** `install_jarvis_autostart.ps1 -DryRun -WithClapSentinel` (`exit 0`) y `uninstall_jarvis_autostart.ps1 -DryRun` (`exit 0`).
- **`python -m pytest -q tests/test_constitution_validator.py tests/test_phase_c_architecture.py`:** **`10 passed in 6.65s`** (`5/5` reglas, `0` ciclos DAG).
- **`JARVIS_AUTH_ENABLED=true` (7 suites):** **`59 passed in 21.02s`** (`test_security_integration.py`, `test_phase_b_security.py`, `test_phase_e_agents_mcp_skills.py`, `test_phase_i_j_sre_cli.py`, `test_omnichannel_mcp_e2e.py`, `test_console_oauth_live_integrations.py`, `test_production_24_7_closure.py`).
- **`JARVIS_AUTH_ENABLED=false` (suite completa + cobertura):** **`439 passed in 106.22s`**, **`11,145`** sentencias, **`1,592`** no cubiertas, cobertura total **`85.72%`** (`>= 85%`, `exit 0`).
- **Frontend Next.js (`frontend/`):** `tsc --noEmit` (`exit 0`) y `next build` standalone (`Route /: 21.3 kB`, `First Load JS: 108 kB`, `.next/standalone/server.js = True`).
- **Prueba en vivo UI + Reinicio (`http://127.0.0.1:3000`):** Verificado `Monitor 24/7` (`DETENIDO -> ACTIVO -> DETENIDO`), `Salud I/O: HEALTHY` (8 sondas: `EventStore`, `MemoryEngine`, `CoreEngine`, `SystemEventBus`, `ModelRouter`, `MCPRegistry`, `BackupManager`, `ProactiveOmnichannelMonitor`), `Auto-Backup: ACTIVO` (`21600s`), creación de respaldo (`jarvis_backup_1796659152319099_97838c.db`, `136.0 KB`, `OK`), supervivencia de `Owner: 5215599990001` y del respaldo tras reiniciar `jarvis-api`, y persistencia confirmada (`200 OK` sin re-login vía **Sincronizar**) del Bearer token previo al reinicio.
- **Higiene:** `ROOT_DB_COUNT=0`.
