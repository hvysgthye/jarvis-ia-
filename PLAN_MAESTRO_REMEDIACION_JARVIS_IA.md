# PLAN MAESTRO DE REMEDIACIÓN INTEGRAL — JARVIS IA

**Programa:** Remediación por Fases con Certificación Estricta (Phase-Gated Engineering Execution)  
**Repositorio:** `C:/Users/susig/.gemini/antigravity/worktrees/JARVIS IA/audit_forensic_jarvis`  
**Rama Activa:** `audit_forensic_jarvis`  
**Commit Base:** `18799d7caef386cef9149b7db1ee6f28de23696d` (`18799d7`)  
**Informe Forense de Referencia:** [AUDITORIA_FORENSE_JARVIS_IA.md](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/audit_forensic_jarvis/AUDITORIA_FORENSE_JARVIS_IA.md) (fecha `2026-11-18`, puntuación `24.23 / 100`, clasificación `PROTOTIPO`)  
**Preflight ARB-19 de Referencia:** [ARB-19-ARCHITECTURAL-PREFLIGHT.md](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/audit_forensic_jarvis/documentacion/ARB-19-ARCHITECTURAL-PREFLIGHT.md)  
**Ledger Vivo de Ejecución:** [JARVIS_REMEDIATION_LEDGER.md](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/audit_forensic_jarvis/JARVIS_REMEDIATION_LEDGER.md)

---

## 1. Diagnóstico Actualizado y Revalidación de Línea Base

Al iniciar el Programa Maestro de Remediación se verificó el estado real del repositorio contra el commit `18799d7` y cada hallazgo documentado en `AUDITORIA_FORENSE_JARVIS_IA.md`:

- **Estado de código previo a Fase A:** HEAD coincide exactamente con `18799d7`. Ninguno de los hallazgos `RISK-001` a `RISK-024` ni las tareas `TASK-A1` a `TASK-J1` había sido implementado previamente.
- **Línea base verificada (con `PYTHONPATH=codigo`):**
  - `pytest`: **344 passed, 4 warnings en 262.21s** (los 4 warnings proceden de `@app.on_event` deprecado en FastAPI; ~125s corresponden a 12 tests Swarm de `tests/test_phase9_swarm.py`).
  - **Cobertura (`--cov=jarvis`):** **92%** (`4,569 / 4,984` sentencias).
  - **Ruff (`ruff check codigo/`):** **FALLA (exit code 2)** por selector inválido `W503` en `pyproject.toml:38`. En modo aislado sin `W503` existen **10 errores `E`/`F`** (`2 F821`, `2 F841`, `1 F541`, `5 E701`) y **267 warnings de espacios** (`229 W293`, `22 W291`, `16 W292`) en 46 archivos.
  - **`compileall` (`python -m compileall codigo/ -q`):** Exit code `0` (`147` archivos `.py` sintácticamente válidos).
  - **ARB-19 Gate 1 (`tests/test_phase19_gate1_storage.py`):** **9 passed** (`0.75s`).
  - **`ConstitutionValidator('codigo/jarvis').validate()`:** `passed=True`, `rules_checked=5`, `rules_passed=5`, `warnings=()`, `violations=()`.
  - **`tests/test_security.py`:** **6 passed** (`0.13s`).
  - **CI (`.github/workflows/ci.yml`):** **ROTO** — referencia `tests/test_security_integration.py` inexistente y oculta fallos de `ruff` y cobertura con `continue-on-error: true`.
- **Hallazgos adicionales confirmados en la revalidación de pre-ejecución:**
  1. **Colisión de editable install externo:** El paquete editable instalado en el Python global apunta a un directorio externo (`OneDrive/.../JARVIS IA/codigo`), no a este worktree; sin `PYTHONPATH=codigo` o `pythonpath = ["codigo"]` en `pyproject.toml`, `pytest` ejecuta código de fuera del repo.
  2. **Corrupción adicional en `README.md` y `.gitignore`:** Además de `ADR-013.MD` y `ADR-014.MD` en UTF-16LE con BOM, `README.md` contiene BOM UTF-8 (`\xef\xbb\xbf`), un byte nulo (`\x00`), caracteres de control (`\x08`, `\x0d`) y escapes rotos (`\\\ ash`, `\equirements.txt\`), y `.gitignore:2` presenta mojibake (`â€”`).
  3. **Definición duplicada en `events/exceptions.py`:** `SecurityPolicyException` está definida dos veces seguidas en líneas 32 y 35 en formato `E701`.
  4. **Trampa crítica de retrocompatibilidad en `TASK-A1`:** `tests/test_phase3a_functional.py:47-51` registra manualmente `"general_processor"`, `"system_action"`, `"query_processor"`, `"memory_agent"` y `"workspace_agent"` en `AgentEngine`; si `SystemProviders.provide_agent_engine()` registrara esos nombres lanzaría `DuplicateCapabilityException`. Adicionalmente, `tests/test_phase3b_r1.py` exige que `AgentEngine()` y `AgentExecutor()` directos nazcan con `CapabilityRegistry` vacío, mientras que `tests/test_phase4_cognitive.py` requiere que `CoreResponse.data` se preserve incluso cuando `result.success == False`.

---

## 2. Reglas Innegociables y Políticas de Retrocompatibilidad

El programa entero se rige por estas 12 reglas sin excepción:

1. **Preservar toda la retrocompatibilidad** de APIs públicas, firmas de contratos y comportamiento esperado por las suites legacy existentes.
2. **Preservar ARB-19 Gate 1** intacto en Fase A–E hasta su extensión planificada en `TASK-F1` (`store.py`, `models.py`, `CognitiveMemoryEngine`, `test_phase19_gate1_storage.py`).
3. **No debilitar `ConstitutionValidator`** (ninguna regla AST de ADR-010, ADR-005, aislamiento entre agentes, `@dataclass(frozen=True)` ni prohibición de imports dinámicos puede relajarse o desactivarse).
4. **No eliminar ni relajar tests existentes.** Si un test existente falla tras un cambio, se corrige el código de producción o se respeta el contrato legacy sin rebajar aserciones.
5. **No introducir mocks en producción** ni fallbacks simulados que enmascaren errores reales.
6. **No declarar funcionalidades operativas sin pruebas verificables** ejecutadas tras el último cambio.
7. **No realizar refactorizaciones masivas innecesarias** ni cambios cosméticos masivos fuera de alcance.
8. **No modificar funcionalidades ajenas a la tarea/fase actual.**
9. **No continuar cuando una fase tenga veredicto `FAIL`.**
10. **No ocultar errores ni advertencias** (`continue-on-error: true` prohibido en CI; cero `except Exception: pass` silenciosos en rutas de producción).
11. **No introducir secretos en código, logs o documentación.**
12. **No eliminar APIs, contratos o aliases** sin un plan explícito de compatibilidad y deprecación documentada.

---

## 3. Inventario Completo de Hallazgos (`RISK-001` a `RISK-024`)

| Risk ID | Hallazgo | Crit. | Estado Revalidado en `18799d7` | Archivos / Ubicación | Fase / Tarea |
| :--- | :--- | :---: | :--- | :--- | :--- |
| **RISK-001** | API HTTP/WS sin autenticación ni autorización RBAC | **P0** | Vigente | `codigo/jarvis/gateway/api.py:103-249` | Fase B (`TASK-B1`) |
| **RISK-002** | Falso `SUCCESS` en `Orchestrator`/`CoreEngine` y capacidades inexistentes en `IntentAnalyzer` | **P0** | Vigente (en remediación en Fase A) | `core/{orchestrator,engine,intent_analyzer,services}.py` | Fase A (`TASK-A1`) |
| **RISK-003** | FastAPI no arranca `CoreEngine` y usa `@app.on_event` deprecado | **P0** | Vigente (en remediación en Fase A) | `codigo/jarvis/gateway/api.py:28,90-101` | Fase A (`TASK-A3`) |
| **RISK-004** | RCE / Command Injection en `exec_tools.py` (`shell=True`, sin ADR-002 ni aislamiento) | **P0** | Vigente | `codigo/jarvis/agents/tools/exec_tools.py` | Fase B (`TASK-B3`) |
| **RISK-005** | Path Traversal total en `file_tools.py` ignorando `workspace_id` | **P0** | Vigente | `codigo/jarvis/agents/tools/file_tools.py` | Fase B (`TASK-B3`) |
| **RISK-006** | Account Takeover en `AuthenticationManager.authenticate()` | **P0** | Vigente | `codigo/jarvis/security/identity.py:70-76` | Fase B (`TASK-B2`) |
| **RISK-007** | Inferencia IA productiva desconectada / sobre `MockLLMAdapter` y `DummyLLMClient` | **P0** | Vigente | `bootstrap/providers.py`, `core/orchestrator.py`, `capabilities/llm.py` | Fase D (`TASK-D1`) |
| **RISK-008** | Memoria automática rota en `Orchestrator:51` (`ParsedIntent` vs `str`) y `MemorySubscriber`/`AgentCompleted` | **P1** | Vigente (en remediación en Fase A) | `core/orchestrator.py`, `agents/executor.py`, `memory/subscriber.py` | Fase A (`TASK-A2`) |
| **RISK-009** | Deadlock posible en `SQLiteLogger._worker_loop()` por ausencia de `task_done()` en fallo SQL | **P1** | Vigente (en remediación en Fase A) | `codigo/jarvis/observability/logger.py:85-103` | Fase A (`TASK-A3`) |
| **RISK-010** | Fugas de RAM sin cota en `EnterpriseLogger`, `RateLimiter` y `ResourceQuotaPolicy` | **P1** | Vigente | `observability/logger.py`, `resilience/rate_limiter.py`, `governance/engine.py` | Fase B / H (`TASK-B4`, `TASK-H1`) |
| **RISK-011** | Bloqueo de concurrencia global en `CoreEngine` (`READY -> RUNNING`) e inmutabilidad ilusoria | **P1** | Vigente | `codigo/jarvis/core/{engine,lifecycle,contracts}.py` | Fase C (`TASK-C2`) |
| **RISK-012** | Criptografía débil en `security/` (`SHA-256` sin salt, Base64, sesiones sin TTL, firma sin clave) | **P1** | Vigente | `codigo/jarvis/security/{identity,secrets,signature}.py` | Fase B (`TASK-B2`) |
| **RISK-013** | Bypass de `GovernanceEngine` fuera del flujo Swarm | **P1** | Vigente | `codigo/jarvis/governance/engine.py` | Fase B (`TASK-B4`) |
| **RISK-014** | `starlette==0.38.6` con CVE conocido y falta de auditoría de dependencias | **P1** | Vigente | `pyproject.toml`, `requirements.txt` | Fase B (`TASK-B4`) |
| **RISK-015** | `ruff` roto (`W503`), CI roto (`test_security_integration.py` inexistente, `continue-on-error`), import roto `codigo.bootstrap` y editable install externo | **P1** | Vigente + revalidado (en remediación en Fase A) | `pyproject.toml`, `.github/workflows/ci.yml`, `gateway/api.py`, `codigo/jarvis/*.py` | Fase A (`TASK-A4`) |
| **RISK-016** | `WorkspaceRegistry` efímero solo en RAM | **P1** | Vigente | `codigo/jarvis/events/workspace_registry.py` | Fase B (`TASK-B4`) |
| **RISK-017** | `PersistentVectorProvider.forget()` no persiste estado `DELETED` en SQLite | **P1** | Vigente | `codigo/jarvis/memory/persistent_vector_provider.py` | Fase F (`TASK-F1`) |
| **RISK-018** | Flujo de confirmación humana ADR-002 sin endpoint ni reanudación | **P2** | Vigente | `core/gatekeeper.py`, `core/engine.py`, `gateway/api.py` | Fase E (`TASK-E2`) |
| **RISK-019** | `AttributeError` en `StepEngine:112` (`tool_res.error`) y `Orchestrator` si `start_step >= 3` (`last_result is None`) | **P2** | Vigente (en remediación en Fase A) | `agents/step_engine.py:112`, `core/orchestrator.py:83,164` | Fase A (`TASK-A2`) |
| **RISK-020** | Escape por symlink en `file_read.py` y falta de `workspace_id` en ARB-19 `update_lifecycle()` | **P2** | Vigente | `agents/capabilities/file_read.py`, `memory/store.py` | Fase B / F (`TASK-B3`, `TASK-F1`) |
| **RISK-021** | Bypasses estáticos en `ConstitutionValidator` | **P2** | Vigente | `codigo/jarvis/bootstrap/constitution_validator.py` | Fase B (`TASK-B4`) |
| **RISK-022** | Timeouts bloqueantes en `CapabilitySandbox` y fugas de hilos/DB en `RuntimeEngine.shutdown()` | **P2** | Vigente | `agents/capabilities/sandbox.py`, `runtime/engine.py` | Fase H (`TASK-H1`) |
| **RISK-023** | 12 tests de `test_phase9_swarm.py` con timeouts de 10s (`~125s`) ocultando `KeyError` y `SpecializedAgents` simulados | **P2** | Vigente | `tests/test_phase9_swarm.py`, `agents/specialized/` | Fase E / G (`TASK-E1`, `TASK-G1`) |
| **RISK-024** | Archivos UTF-16LE/corruptos (`README.md`, `ADR-013.MD`, `ADR-014.MD`, `.gitignore`), 2 tests vacíos (`test_closure_gates*`) y deriva documental | **P3** | Vigente (encoding en Fase A; tests/docs en Fase G) | `README.md`, `documentacion/02_ADR/ADR-013/014.MD`, `tests/test_closure_gates*.py` | Fase A / G (`TASK-A4`, `TASK-G1`) |

---

## 4. Dependencias entre Fases y Orden de Implementación

```mermaid
flowchart LR
    FA["FASE A: Estabilización"] --> FB["FASE B: Seguridad"]
    FA --> FC["FASE C: Arquitectura"]
    FB --> FD["FASE D: Inteligencia Artificial"]
    FC --> FD
    FD --> FE["FASE E: Agentes y Automatización"]
    FC --> FF["FASE F: Memoria y ARB-19"]
    FB --> FF
    FE --> FG["FASE G: Testing y Certificación"]
    FF --> FG
    FC --> FH["FASE H: Rendimiento"]
    FD --> FH
    FH --> FI["FASE I: Operación 24/7"]
    FG --> FI
    FI --> FJ["FASE J: Producción"]
```

### Orden Estricto de Ejecución
1. **Fase A (`TASK-A1` -> `TASK-A2` -> `TASK-A3` -> `TASK-A4`) -> Gate A** *(única fase autorizada en este ciclo)*.
2. **Fase B (`TASK-B2` -> `TASK-B3` -> `TASK-B1` -> `TASK-B4`) -> Gate B**.
3. **Fase C (`TASK-C1` -> `TASK-C2` -> `TASK-C3`) -> Gate C**.
4. **Fase D (`TASK-D1` -> `TASK-D2` -> `TASK-D3`) -> Gate D**.
5. **Fase E (`TASK-E2` -> `TASK-E1` -> `TASK-E3`) -> Gate E**.
6. **Fase F (`TASK-F1` -> `TASK-F2`) -> Gate F**.
7. **Fase G (`TASK-G1` -> `TASK-G2`) -> Gate G**.
8. **Fase H (`TASK-H1`) -> Gate H**.
9. **Fase I (`TASK-I1`) -> Gate I**.
10. **Fase J (`TASK-J1`) -> Gate J (Liberación a Producción)**.

---

## 5. Programa Detallado por Fases (A–J)

### FASE A — Estabilización (`TASK-A1` a `TASK-A4`)
**Objetivo:** Eliminar los falsos éxitos del flujo principal, las excepciones silenciosas en memoria/pasos/recovery, el fallo de arranque de `CoreEngine` en FastAPI, el deadlock de `SQLiteLogger`, y reparar la higiene de herramientas de verificación (`ruff`, `ci.yml`, `pyproject.toml`, imports y UTF-8).

#### `TASK-A1`: Propagación de errores en `Orchestrator`/`CoreEngine` y mapeo de capacidades reales
- **Dependencias:** Ninguna.
- **Archivos afectados:** `codigo/jarvis/core/intent_analyzer.py`, `codigo/jarvis/core/services.py`, `codigo/jarvis/core/orchestrator.py`, `codigo/jarvis/core/engine.py`.
- **Implementación mínima y segura:**
  - En `IntentAnalyzer`, conservar `system_action` (cuando `requires_confirmation`) y `MISSION_HEALTH_CHECK`, y mapear los intents generales/consulta/memoria/workspace a `"LLM_CAPABILITY"` manteniendo sus `IntentType` originales.
  - En `CoreServices.create_default()`, crear un `AgentEngine` por defecto con `MissionHealthCheckCapability` y `LLMCapability` registradas (sin contaminar `AgentEngine()`/`AgentExecutor()` directos ni registrar las 5 capacidades mock de `test_phase3a_functional.py`).
  - En `Orchestrator.execute_plan()`, propagar `prompt` hacia `LLM_CAPABILITY`, emitir mensaje de fallo explícito si `last_result.success == False` (o `swarm_result.success == False`) y retornar `ExecutionResult(success=False, ...)` preservando `data`.
  - En `CoreEngine.process()` y `CoreEngine.recover_state()`, cuando `not result.success`: emitir `MissionFailed` (nunca `MissionCompleted`), devolver `CoreStatus.ERROR` / `"FAILED"` y preservar `data=result.data` (necesario para `test_phase4_cognitive.py`).
- **Riesgos y mitigación:** Colisión de nombres con `test_phase3a_functional.py` o ruptura de `test_core.py`/`test_gateway.py`/`test_runtime.py`. Mitigado evitando registrar nombres mock en DI y preservando el texto `"Procesado exitosamente..."` únicamente cuando `last_result.success` es `True`.
- **Criterios de aceptación:** Toda capacidad desconocida o fallida genera `AgentFailed` + `MissionFailed` + `CoreStatus.ERROR` / `GatewayStatus.ERROR`; toda consulta válida ejecuta una capacidad real registrada.
- **Pruebas:** `tests/test_phase_a_stabilization.py` + `test_core.py`, `test_gateway.py`, `test_runtime.py`, `test_integration_agents.py`, `test_end_to_end_phase2.py`, `test_phase3a/3b/3c/4`, `test_phase13/15`.

#### `TASK-A2`: Memoria automática, `StepEngine.error_message` y guard `start_step >= max_steps`
- **Dependencias:** `TASK-A1` (mismo archivo `orchestrator.py`, ejecución secuencial).
- **Archivos afectados:** `codigo/jarvis/core/orchestrator.py`, `codigo/jarvis/agents/executor.py`, `codigo/jarvis/memory/subscriber.py`, `codigo/jarvis/agents/step_engine.py`.
- **Implementación mínima y segura:**
  - Extraer `query_text: str` válido en `Orchestrator.execute_plan()` para `MemoryQuery` (usando `raw_message` o `target_capability`) y sustituir `except Exception: pass` por `logging.warning(...)` manteniendo resiliencia fail-safe.
  - Emitir `"output": str(cap_output)` en el payload de `AgentCompleted` (`executor.py:134`) para que `MemorySubscriber` evalúe y persista salidas reales vía `MemoryPolicyEngine`.
  - Corregir `tool_res.error` -> `tool_res.error_message` en `StepEngine:112`.
  - Proteger `last_result is None` tras el bucle `while current_step < max_steps` en `Orchestrator`.
- **Riesgos y mitigación:** Incremento de memorias temporales si hay muchos outputs; mitigado porque toda escritura sigue gobernada por `MemoryPolicyEngine`.
- **Criterios de aceptación:** `StepEngine` emite `ToolFailed` sin `AttributeError`; `start_step >= 3` no crashea; `AgentCompleted -> MemorySubscriber -> Orchestrator` lee/escribe memoria real en el mismo workspace; errores de memoria quedan registrados en logs.
- **Pruebas:** Tests unitarios y de integración en `tests/test_phase_a_stabilization.py` + `test_phase5_memory.py`, `test_agents.py`, `test_arb6_event_lineage.py`.

#### `TASK-A3`: FastAPI `lifespan`, arranque de `CoreEngine` y corrección de deadlock en `SQLiteLogger`
- **Dependencias:** Ninguna (ejecutada tras A2 para limpieza incremental).
- **Archivos afectados:** `codigo/jarvis/gateway/api.py`, `codigo/jarvis/observability/logger.py`.
- **Implementación mínima y segura:**
  - Reemplazar `@app.on_event("startup"/"shutdown")` por `@asynccontextmanager async def lifespan(fastapi_app: FastAPI):` en `FastAPI(..., lifespan=lifespan)`.
  - Al iniciar el `lifespan`, resolver `get_container()`, iniciar `SystemEventBus` si no está activo e iniciar `CoreEngine.start()` si su estado es `UNINITIALIZED` o `SHUTDOWN`; en el `finally:`, apagar limpiamente solo los componentes iniciados por el propio `lifespan` (`core.shutdown()` antes de `bus.stop()`).
  - Contemplar `"MissionRejected"` en `GET /api/v1/missions/{mission_id}`.
  - En `SQLiteLogger._worker_loop()`, mover `self._queue.task_done()` a bloque `finally` con reporte de error a `sys.stderr` (patrón M3-A idéntico a `SQLiteMetricsEngine`).
- **Riesgos y mitigación:** Posible interferencia con fixtures legacy que inician/detienen manualmente `core`/`bus` alrededor de `TestClient` (`test_phase13_gateway.py`, `test_phase13_websocket.py`). Mitigado mediante banderas `started_bus`/`started_core` y comprobación de `core.state != CoreState.SHUTDOWN`.
- **Criterios de aceptación:** `TestClient(app)` con contenedor virgen ejecuta `POST /api/v1/missions` hasta `COMPLETED` con 0 warnings de deprecación; `SQLiteLogger` no se bloquea nunca en `get_logs_by_trace()` / `_queue.join()` tras fallo de `INSERT`.
- **Pruebas:** `tests/test_phase_a_stabilization.py` + `test_phase13_gateway.py`, `test_phase13_websocket.py`, `test_phase16_observability.py`, `test_sanitation_m3.py`.

#### `TASK-A4`: `pyproject.toml`, `.github/workflows/ci.yml`, imports, Ruff y encoding UTF-8
- **Dependencias:** `TASK-A1..A3`.
- **Archivos afectados:** `pyproject.toml`, `.github/workflows/ci.yml`, `codigo/jarvis/gateway/api.py`, `codigo/jarvis/core/{engine,task_router}.py`, `codigo/jarvis/agents/{executor,orchestration}.py`, `codigo/jarvis/agents/capabilities/llm.py`, `codigo/jarvis/bootstrap/constitution_validator.py`, `codigo/jarvis/events/exceptions.py`, `README.md`, `documentacion/02_ADR/ADR-013.MD`, `documentacion/02_ADR/ADR-014.MD`, `.gitignore`.
- **Implementación mínima y segura:**
  - Eliminar `W503` de `pyproject.toml`, añadir `pythonpath = ["codigo"]` en `[tool.pytest.ini_options]`, diferir `W291/W292/W293` (46 archivos legacy) y corregir los 10 errores reales de Ruff (`F821`, `F841`, `F541`, `E701`).
  - Retirar `continue-on-error: true` y la ruta inexistente `tests/test_security_integration.py` de `.github/workflows/ci.yml`; añadir verificación real de `compileall`, `ConstitutionValidator`, ARB-19 Gate 1, `test_security.py`, `pytest --cov=jarvis` y `ruff check codigo/`.
  - Eliminar el bloque `except ImportError: from codigo.bootstrap...` roto en `gateway/api.py`.
  - Convertir `README.md`, `ADR-013.MD`, `ADR-014.MD` y `.gitignore` a UTF-8 limpio sin BOM ni bytes nulos.
- **Criterios de aceptación:** `ruff check codigo/` retorna `0`; `python -m compileall codigo/ -q` retorna `0`; `pytest` sin `PYTHONPATH` externo resuelve el worktree local; 0 archivos clave en UTF-16LE o con bytes nulos.
- **Pruebas:** Ejecución completa de `pytest --cov=jarvis`, `ruff check codigo/`, `compileall`, `ConstitutionValidator` y verificación de encoding UTF-8.

---

### FASE B — Seguridad (`TASK-B1` a `TASK-B4`) — *Planificada, NO ejecutar en este ciclo*
- **`TASK-B2` (P0): Reescritura criptográfica de `codigo/jarvis/security/`**
  - *Dependencias:* `Gate A PASS`. *Archivos:* `security/{identity,secrets,signature}.py`, `pyproject.toml`.
  - *Objetivo:* Corregir account takeover (`identity.username == username`), migrar a `scrypt`/`argon2id` + `hmac.compare_digest`, añadir TTL y locks en `SessionManager`, cifrado autenticado (`Fernet`/AES-GCM) y `HMAC-SHA256` en `EventSigner`. *Pruebas:* Tests adversariales de suplantación, expiración y compatibilidad `TestEnterpriseSecurity`.
- **`TASK-B3` (P0): Remediación RCE / Command Injection / Path Traversal en Tools y Capabilities**
  - *Dependencias:* `Gate A PASS`. *Archivos:* `agents/tools/{exec_tools,file_tools}.py`, `agents/capabilities/file_read.py`.
  - *Objetivo:* Exigir `requires_confirmation = True` y sandbox/env mínimo en `ExecutePythonTool`, eliminar `shell=True` (`shlex.split` + allowlist) en `ShellCommandTool`, confinar `ReadFileTool`/`WriteFileTool`/`SearchFilesTool` y `WorkspaceScopedFileReadCapability` con `Path.resolve().is_relative_to()`.
- **`TASK-B1` (P0): Autenticación, RBAC y Hardening HTTP/WebSocket**
  - *Dependencias:* `TASK-A3`, `TASK-B2`. *Archivos:* `gateway/api.py`, `security/{identity,rbac}.py`, nuevo `tests/test_security_integration.py`, `.github/workflows/ci.yml`.
  - *Objetivo:* `verify_auth` (Bearer/JWT) fail-closed (`401`/`1008`), verificación `RBACManager` sobre `X-Workspace-ID`, rechazo de `"system"` externo (`403`), validación `Field(min_length=1, max_length=10000)`, sanitización de HTTP 500 y CORS restrictivo. Integrar `test_security_integration.py` en CI.
- **`TASK-B4` (P1): Gobernanza uniforme, `WorkspaceRegistry` persistente, `RateLimiter`/`Plugins`/`Starlette`/`ConstitutionValidator`**
  - *Dependencias:* `TASK-A3`, `TASK-B1`. *Archivos:* `governance/engine.py`, `events/workspace_registry.py`, `resilience/rate_limiter.py`, `plugins/{sandbox,loader}.py`, `bootstrap/constitution_validator.py`, `pyproject.toml`, `requirements.txt`.
  - *Objetivo:* Evaluar `ToolExecutionPolicy`/`ResourceQuotaPolicy` también en ejecución síncrona normal, respaldar `WorkspaceRegistry` en SQLite + `Lock`, validar workspace antes de `rate_limiter.acquire()` con TTL/LRU, prohibir `"*"` en `PluginSandbox`, actualizar `fastapi`/`starlette>=0.47.2` y cerrar bypasses en `ConstitutionValidator`.

### FASE C — Arquitectura (`TASK-C1` a `TASK-C3`) — *Planificada*
- **`TASK-C1` (P1): DAG estricto de subpaquetes (`agents <-> core`, `bootstrap <-> gateway`)**
  - *Dependencias:* `Gate A PASS`. *Objetivo:* Romper ciclos mediante contratos/protocols en `agents/contracts.py` y factory de app desacoplado; eliminar hacks `sys.path.insert` de `gateway/*.py`; test AST automático anti-ciclos.
- **`TASK-C2` (P1): Concurrencia real en `CoreEngine` e inmutabilidad real de `EnrichedContext`**
  - *Dependencias:* `TASK-C1`. *Objetivo:* Reemplazar transición global `READY -> RUNNING` por tracking thread-safe de misiones activas por `correlation_id`, usar `MappingProxyType` en `session_metadata` y usar `RuntimeEngine` en el ciclo de la API.
- **`TASK-C3` (P2): Unificar `BaseTool`/`BaseCapability`, eliminar duplicidad `AgentDispatcher`/`AgentRuntime` y resolver subpaquetes huérfanos**
  - *Dependencias:* `TASK-C1`, `TASK-B3`. *Objetivo:* Unificar extensión oficial en `BaseCapability` + `CapabilitySandbox`, conectar `SQLiteSnapshotEngine`/`ToolCache` (aislado por workspace) o retirar código muerto documentado por ADR.

### FASE D — Inteligencia Artificial (`TASK-D1` a `TASK-D3`) — *Planificada*
- **`TASK-D1` (P0): Cableado real de `CognitiveEngine` y adaptadores (`OpenAI`, `Anthropic`, `Ollama`)**
  - *Dependencias:* `Gate B PASS`, `Gate C PASS`. *Objetivo:* Inyectar adaptador configurado desde DI a `Orchestrator`, `ReasoningEngine`, `ReflectionEngine`, `InternalCritic` y `LLMCapability`; añadir soporte `ollama` y método público para `LearningEngine`.
- **`TASK-D2` (P1): Tool Calling estructurado, historial multi-turno y streaming en adaptadores**
  - *Dependencias:* `TASK-D1`. *Objetivo:* Extender `LLMRequest` con `messages`, `tools`, `response_format`, `stream` (conservando defaults retrocompatibles); exponer catálogo dinámico de capacidades autorizadas en `ReasoningEngine`.
- **`TASK-D3` (P1): `ModelRouter`, failover entre proveedores, control de tokens, context window y costes reales**
  - *Dependencias:* `TASK-D1`, `TASK-D2`. *Objetivo:* Crear `ModelRouter` implementando `BaseLLMAdapter`, recorte determinista de contexto, cálculo real de `cost_usd` en `EvaluationEngine` y cuotas de tokens/coste por workspace en `GovernanceEngine`.

### FASE E — Agentes y Automatización (`TASK-E1` a `TASK-E3`) — *Planificada*
- **`TASK-E2` (P1): Flujo completo de confirmación humana (ADR-002)**
  - *Dependencias:* `TASK-B1`, `TASK-C2`. *Objetivo:* Checkpoints pendientes en `SQLiteSnapshotEngine`, evento `ConfirmationRequested` y `POST /api/v1/missions/{id}/confirm` con TTL e idempotencia.
- **`TASK-E1` (P1): Agentes especializados reales (bucle ReAct acotado) y `SwarmOrchestrator` funcional**
  - *Dependencias:* `TASK-D2`, `TASK-C3`. *Objetivo:* Sustituir f-strings mock en `specialized_agents.py`, emitir `AgentProposed`/`AgentVoted` reales en Swarm, reparar `test_phase9_swarm.py` (`< 5s` total) y marcar/sustituir `OSToolCapability` como dev-only.
- **`TASK-E3` (P2): Sistema ejecutable de Skills declarativas y cliente/servidor MCP gobernado**
  - *Dependencias:* `TASK-B3`, `TASK-B4`, `TASK-D2`. *Objetivo:* Nuevos subpaquetes `codigo/jarvis/skills/` y `codigo/jarvis/mcp/` integrados con `GovernanceEngine` y `CapabilitySandbox` (allowlist y timeouts).

### FASE F — Memoria y ARB-19 (`TASK-F1` a `TASK-F2`) — *Planificada*
- **`TASK-F1` (P1): Completar ARB-19 (Gates 2, 3 y 4) y corregir `PersistentVectorProvider`**
  - *Dependencias:* `TASK-A2`, `TASK-B4`, `Gate C PASS`. *Objetivo:* `get_events_after_rowid` en `EventStore`, `workspace_id` + máquina de estados completa en `CognitiveMemoryStore.update_lifecycle()`, búsqueda `search_fts` BM25 aislada por tenant, integración de `CognitiveMemoryEngine` en `DependencyContainer`/`Orchestrator` con anti-prompt-injection y persistencia SQLite de `forget()` en `PersistentVectorProvider`.
- **`TASK-F2` (P2): Historial conversacional persistente y pipeline RAG híbrido**
  - *Dependencias:* `TASK-D2`, `TASK-F1`. *Objetivo:* Persistencia de sesiones multi-turno con presupuesto de tokens en `ContextManager` e ingestión/chunking/búsqueda híbrida (BM25 + coseno vectorial por workspace).

### FASE G — Testing y Certificación (`TASK-G1` a `TASK-G2`) — *Planificada*
- **`TASK-G1` (P1): Sanear tests engañosos (`test_closure_gates*`, `test_phase19_gate1_storage.py`, fugas `os.environ`/hilos)**
  - *Dependencias:* `Gate E PASS`, `Gate F PASS`. *Objetivo:* Convertir `run_gate_*` en `test_*` reales en `tmp_path`, corregir precedencia de paréntesis en `test_phase19_gate1_storage.py:214`, aislar `os.environ` con `monkeypatch` y detectar fugas de hilos en `conftest.py`. Suite total `< 30s`.
- **`TASK-G2` (P1): Cobertura crítica >= 90%, contract tests, concurrencia y benchmarks**
  - *Dependencias:* `TASK-B1`, `TASK-C2`, `TASK-D1`. *Objetivo:* Tests completos HTTP/WS auth, contract tests `OpenAI`/`Anthropic`/`Ollama`, pruebas multi-hilo deterministas (>=20 hilos) y benchmarks de carga (`1,000` misiones).

### FASE H — Rendimiento (`TASK-H1`) — *Planificada*
- **`TASK-H1` (P1): Acotar memoria, migrar HTTP a `httpx` async y cerrar recursos sin fugas**
  - *Dependencias:* `TASK-A3`, `TASK-D1`, `Gate C PASS`. *Objetivo:* `deque(maxlen=...)` en `EnterpriseLogger`, TTL/evicción en `RateLimiter`/`SessionManager`/`ResourceQuotaPolicy`, pool compartido en `CapabilitySandbox`, cierre completo de `EventBus`/SQLite en `RuntimeEngine.shutdown()` y migración de `urllib` a `httpx`.

### FASE I — Operación 24/7 (`TASK-I1`) — *Planificada*
- **`TASK-I1` (P1): `/healthz`, `/readyz`, `/metrics`, JSON stdout, `SystemSupervisor` activo y backups reales**
  - *Dependencias:* `Gate G PASS`, `Gate H PASS`. *Objetivo:* Probes reales (`503` si SQLite/EventBus caen), métricas Prometheus, logging estructurado sin PII/secretos, *self-healing* en `SystemSupervisor`, `sqlite3.Connection.backup()` con rotación y `recover_state()` automático al arrancar.

### FASE J — Producción (`TASK-J1`) — *Planificada*
- **`TASK-J1` (P1/P2): Empaquetado desplegable, Docker, CLI/Web UI y soak test 24–72h**
  - *Dependencias:* `Gate I PASS`. *Objetivo:* Añadir `uvicorn[standard]` y `websockets`, `[project.scripts] jarvis`, `Dockerfile` *non-root* + `docker-compose.yml` + `.env.example`, CLI/Web UI conectado a REST + WS + ADR-002, y certificación tras soak test continuo sin fugas ni crashes.

---

## 6. Puertas de Certificación (`Gate A` a `Gate J`)

Ninguna fase se cierra sin cumplir **todos** los criterios de su puerta:
- **Gate A (Estabilización):** `pytest` 100% PASS (sin fallos ni tests relajados), nuevos tests de regresión A1–A3 PASS, `ruff check codigo/` exit `0`, `compileall` exit `0`, ARB-19 Gate 1 `9/9 PASS`, `ConstitutionValidator` `5/5`, 0 warnings FastAPI `on_event`, CI sin rutas falsas ni `continue-on-error`, encoding UTF-8 limpio.
- **Gate B (Seguridad):** Suite adversarial HTTP/WS (`401`/`403`/`1008`), path traversal, RCE, account takeover, gobernanza estándar y `pip-audit` limpio.
- **Gate C (Arquitectura):** Test AST 0 ciclos entre subpaquetes, test de concurrencia >=20 hilos sin `CORE_NOT_READY`, modelo único de capacidades.
- **Gate D (IA):** 0 fallbacks a mocks en `JARVIS_INFRA_MODE=real`, contract tests multi-turno/tool-calling/streaming/failover PASS.
- **Gate E (Agentes/Automatización):** `test_phase9_swarm.py` `< 5s` con votos/propuestas reales, ADR-002 E2E PASS, MCP + Skills bajo sandbox/gobernanza PASS.
- **Gate F (Memoria/ARB-19):** Rebuild completo de `cognitive_memory.db` desde `PersistentEventStore`, FTS5 BM25 + vector RAG aislados por workspace, persistencia real de `forget()`.
- **Gate G (Testing):** 0 archivos con 0 tests, cobertura >=90% en todos los módulos críticos, suite <30s, 0 fugas de hilos o env vars.
- **Gate H (Rendimiento):** RSS estable (`<5%` crecimiento en 10,000 misiones), 0 hilos/descriptores colgados tras `shutdown()`.
- **Gate I (24/7):** `/readyz` verificado en fallos simulados, recuperación automática tras kill, backup/restore SQLite verificado.
- **Gate J (Producción):** Smoke test Docker, E2E UI/CLI y reporte favorable de soak test 24–72h.
