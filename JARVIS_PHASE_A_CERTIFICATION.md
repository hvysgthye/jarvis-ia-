# JARVIS IA — CERTIFICACIÓN DE FASE A (ESTABILIZACIÓN)

**Programa:** JARVIS IA — Master Remediation Program (Phase-Gated Engineering Execution)  
**Fase Certificada:** FASE A — Estabilización (`TASK-A1`, `TASK-A2`, `TASK-A3`, `TASK-A4`)  
**Rama Activa:** `audit_forensic_jarvis`  
**Commit Base:** `18799d7caef386cef9149b7db1ee6f28de23696d` (`18799d7`)  
**Plan Maestro:** [PLAN_MAESTRO_REMEDIACION_JARVIS_IA.md](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/audit_forensic_jarvis/PLAN_MAESTRO_REMEDIACION_JARVIS_IA.md)  
**Ledger de Remediación:** [JARVIS_REMEDIATION_LEDGER.md](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/audit_forensic_jarvis/JARVIS_REMEDIATION_LEDGER.md)

---

## 1. Resumen Ejecutivo

La **FASE A (Estabilización)** ha sido ejecutada de forma incremental y verificada contra el código fuente real sin implementar aún las Fases B–J.

- Se eliminó el falso positivo crítico por el cual `Orchestrator`, `CoreEngine.process()` y `CoreEngine.recover_state()` devolvían `SUCCESS` / `COMPLETED` y emitían `MissionCompleted` cuando una capacidad o agente fallaba (`TASK-A1`), enrutando además las intenciones estándar hacia la capacidad real `LLM_CAPABILITY`.
- Se reparó el pipeline automático de memoria (`Orchestrator` + `AgentExecutor` + `MemorySubscriber`), el `AttributeError` latente en `StepEngine` al fallar herramientas (`tool_res.error_message`), la protección ante `start_step >= max_steps` en `Orchestrator`, y el cierre multi-hilo determinista de conexiones SQLite en `PersistentEventStore.close()` expuesto durante el cierre de Gate A (`TASK-A2`).
- Se migró el Gateway HTTP (`codigo/jarvis/gateway/api.py`) al manejador `lifespan` de FastAPI arrancando/deteniendo `SystemEventBus` y `CoreEngine` (eliminando los `4` warnings de deprecación y evitando rechazos `CORE_NOT_READY`), y se eliminó el posible deadlock de `SQLiteLogger._worker_loop()` moviendo `task_done()` al bloque `finally:` (`TASK-A3`).
- Se reparó `pyproject.toml` (eliminación de `W503` inválido y adición de `pythonpath = ["codigo"]`), se corrigieron los `10` errores `E`/`F` reales reportados por Ruff en `codigo/jarvis/`, se saneó `.github/workflows/ci.yml` retirando `continue-on-error: true` y la ruta inexistente `tests/test_security_integration.py`, se eliminó el fallback roto `codigo.bootstrap` de `gateway/api.py` y se normalizaron a UTF-8 sin BOM limpio `README.md`, `ADR-013.MD`, `ADR-014.MD` y `.gitignore` (`TASK-A4`).

---

## 2. Causas Raíz Identificadas y Resueltas

| Tarea | Causa Raíz Técnica Verificada en Código | Solución Aplicada |
| :--- | :--- | :--- |
| **`TASK-A1`** | 1) `IntentAnalyzer` asignaba `query_processor`, `memory_agent`, `workspace_agent` y `general_processor`, inexistentes en DI.<br>2) `CoreServices.create_default()` construía un `AgentEngine` sin capacidades registradas.<br>3) `Orchestrator` devolvía `"Procesado exitosamente..."` sin pasar `"prompt"` a `LLM_CAPABILITY` e ignoraba `last_result.success == False`.<br>4) `CoreEngine.process()` y `recover_state()` emitían `MissionCompleted` aunque `result.success == False`. | Mapeo de intenciones estándar a `LLM_CAPABILITY` preservando `IntentType`, `MISSION_HEALTH_CHECK` y `system_action` (ADR-002); registro por defecto en `CoreServices.create_default()` (sin afectar `AgentEngine()` vacío ni colisionar con `test_phase3a_functional.py`); propagación `prompt` y retorno estructurado `ExecutionResult(success=False)` -> `MissionFailed` + `CoreStatus.ERROR` preservando `data=result.data`. |
| **`TASK-A2`** | 1) `Orchestrator:51` pasaba `plan.intent` (`ParsedIntent`) en lugar de `str` a `MemoryQuery` y tragaba el fallo con `except Exception: pass`.<br>2) `AgentExecutor:134` omitía `"output"` en `AgentCompleted`, impidiendo que `MemorySubscriber` almacenara resultados.<br>3) `StepEngine:112` leía el atributo inexistente `tool_res.error` en lugar de `tool_res.error_message`.<br>4) `Orchestrator` fallaba con `AttributeError` si `start_step >= max_steps` (`last_result is None`).<br>5) `PersistentEventStore.close()` solo cerraba la conexión thread-local del hilo llamador, dejando handles SQLite abiertos en workers `EventBus-FAST-*` tras emitir `MemoryWritten` (`WinError 32` en `test_phase15_recovery.py` bajo `--cov`). | Extracción segura de `query_text: str` + log `WARNING` (manteniendo fail-safe); adición de `"output": str(cap_output)` en `AgentCompleted`; corrección a `tool_res.error_message`; guard `if last_result is None:`; y tracking de todas las conexiones bajo `threading.RLock()` con `_closed=True` y cierre completo en `PersistentEventStore.close()`. |
| **`TASK-A3`** | 1) `gateway/api.py` usaba `@app.on_event("startup"/"shutdown")` deprecados (4 warnings) y dejaba `CoreEngine` en `UNINITIALIZED` (`CORE_NOT_READY`).<br>2) `SQLiteLogger._worker_loop()` no invocaba `self._queue.task_done()` si fallaba el `INSERT`, provocando deadlock permanente en `get_logs_by_trace()`. | Migración a `@asynccontextmanager async def lifespan(...)` que inicia/cierra ordenadamente `SystemEventBus` y `CoreEngine` (sin interferir con fixtures que ya los arrancan) y soporta `MissionRejected` -> `REJECTED`; `self._queue.task_done()` trasladado a bloque `finally:` en `SQLiteLogger` con reporte a `sys.stderr`. |
| **`TASK-A4`** | 1) `pyproject.toml` contenía selector inválido `W503` que rompía `ruff` (exit 2) y no fijaba `pythonpath = ["codigo"]`.<br>2) `ruff` oculto revelaba `10` errores `E`/`F` reales y definición duplicada de `SecurityPolicyException`.<br>3) `.github/workflows/ci.yml` tenía `continue-on-error: true` y ejecutaba `tests/test_security_integration.py` (inexistente).<br>4) `gateway/api.py` tenía fallback roto `from codigo.bootstrap...`.<br>5) `README.md` contenía BOM UTF-8 + byte nulo `\x00` + escapes rotos; `ADR-013/014.MD` estaban en UTF-16LE BOM; `.gitignore:2` tenía mojibake. | Eliminación de `W503` y añadido `pythonpath = ["codigo"]`; corrección de los 10 errores `E701`/`F821`/`F841`/`F541` en 7 archivos `.py` (sin debilitar `ConstitutionValidator`); CI honesto sin `continue-on-error` y validando `compileall`, `ConstitutionValidator`, ARB-19 Gate 1, `test_security.py`, cobertura y Ruff; limpieza de imports en `api.py`; conversión estricta a UTF-8 sin BOM (LF). |

---

## 3. Archivos Modificados

| Archivo | Propósito del Cambio |
| :--- | :--- |
| [core/intent_analyzer.py](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/audit_forensic_jarvis/codigo/jarvis/core/intent_analyzer.py) | Mapear intents estándar hacia `LLM_CAPABILITY` preservando `MISSION_HEALTH_CHECK`, `system_action` y `IntentType` (`TASK-A1`). |
| [core/services.py](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/audit_forensic_jarvis/codigo/jarvis/core/services.py) | Registrar `MissionHealthCheckCapability` y `LLMCapability` en `CoreServices.create_default()` (`TASK-A1`). |
| [core/orchestrator.py](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/audit_forensic_jarvis/codigo/jarvis/core/orchestrator.py) | Propagación real de fallos y `prompt` (`TASK-A1`), `MemoryQuery` con `str`, logging de errores, y guard `last_result is None` (`TASK-A2`). |
| [core/engine.py](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/audit_forensic_jarvis/codigo/jarvis/core/engine.py) | Emitir `MissionFailed` y retornar `CoreStatus.ERROR` / `"FAILED"` cuando `not result.success` en `process()` y `recover_state()` (`TASK-A1`); `List` import y `E701` (`TASK-A4`). |
| [agents/executor.py](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/audit_forensic_jarvis/codigo/jarvis/agents/executor.py) | Incluir `"output"` en `AgentCompleted` (`TASK-A2`) y corregir 2 `E701` (`TASK-A4`). |
| [agents/step_engine.py](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/audit_forensic_jarvis/codigo/jarvis/agents/step_engine.py) | Corregir `tool_res.error` -> `tool_res.error_message` (`TASK-A2`). |
| [memory/subscriber.py](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/audit_forensic_jarvis/codigo/jarvis/memory/subscriber.py) | Corregir comentario con mojibake (`TASK-A2`). |
| [events/persistent_event_store.py](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/audit_forensic_jarvis/codigo/jarvis/events/persistent_event_store.py) | Tracking con `RLock`, rechazo post-cierre (`EventStorageException`) y cierre completo multi-hilo en `close()` (`TASK-A2` / Gate A). |
| [gateway/api.py](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/audit_forensic_jarvis/codigo/jarvis/gateway/api.py) | Migrar a `lifespan` arrancando/deteniendo `EventBus` + `CoreEngine` y manejar `MissionRejected` (`TASK-A3`); eliminar fallback roto `codigo.bootstrap` (`TASK-A4`). |
| [observability/logger.py](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/audit_forensic_jarvis/codigo/jarvis/observability/logger.py) | Mover `task_done()` a `finally:` con salida a `sys.stderr` y quitar `import time` duplicado (`TASK-A3`). |
| [agents/orchestration.py](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/audit_forensic_jarvis/codigo/jarvis/agents/orchestration.py) | Añadir `if TYPE_CHECKING: from .engine import AgentEngine` para `F821` sin ciclo runtime (`TASK-A4`). |
| [agents/capabilities/llm.py](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/audit_forensic_jarvis/codigo/jarvis/agents/capabilities/llm.py) | Eliminar variable no usada `e` (`F841`) (`TASK-A4`). |
| [bootstrap/constitution_validator.py](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/audit_forensic_jarvis/codigo/jarvis/bootstrap/constitution_validator.py) | Eliminar variable local muerta `initial_len` en `validate_ast` (`F841`) sin alterar ninguna regla (`TASK-A4`). |
| [core/task_router.py](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/audit_forensic_jarvis/codigo/jarvis/core/task_router.py) | Eliminar prefijo `f` sin placeholders (`F541`) (`TASK-A4`). |
| [events/exceptions.py](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/audit_forensic_jarvis/codigo/jarvis/events/exceptions.py) | Eliminar definición duplicada de `SecurityPolicyException` y formato `E701` (`TASK-A4`). |
| [pyproject.toml](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/audit_forensic_jarvis/pyproject.toml) | Añadir `pythonpath = ["codigo"]`, quitar `W503` e ignorar únicamente `W291/W292/W293` legacy (`TASK-A4`). |
| [.github/workflows/ci.yml](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/audit_forensic_jarvis/.github/workflows/ci.yml) | Retirar `continue-on-error: true` y ruta inexistente `test_security_integration.py`; añadir `ConstitutionValidator` y ARB-19 Gate 1 (`TASK-A4`). |
| [README.md](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/audit_forensic_jarvis/README.md) | Eliminar BOM UTF-8, byte `\x00` y escapes rotos (`TASK-A4`). |
| [ADR-013.MD](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/audit_forensic_jarvis/documentacion/02_ADR/ADR-013.MD) | Convertir de UTF-16LE BOM a UTF-8 sin BOM (`TASK-A4`). |
| [ADR-014.MD](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/audit_forensic_jarvis/documentacion/02_ADR/ADR-014.MD) | Convertir de UTF-16LE BOM a UTF-8 sin BOM (`TASK-A4`). |
| [.gitignore](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/audit_forensic_jarvis/.gitignore) | Corregir mojibake en cabecera línea 2 (`TASK-A4`). |

---

## 4. Archivos Nuevos Creados

| Archivo | Propósito |
| :--- | :--- |
| [PLAN_MAESTRO_REMEDIACION_JARVIS_IA.md](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/audit_forensic_jarvis/PLAN_MAESTRO_REMEDIACION_JARVIS_IA.md) | Plan Maestro completo de 10 fases (`A`–`J`) con inventario `RISK-001..024`, dependencias, criterios y puertas de certificación. |
| [JARVIS_REMEDIATION_LEDGER.md](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/audit_forensic_jarvis/JARVIS_REMEDIATION_LEDGER.md) | Ledger auditable de línea base, estado de tareas, evidencias y cierre de Gate A. |
| [test_phase_a_stabilization.py](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/audit_forensic_jarvis/tests/test_phase_a_stabilization.py) | Suite de `11` tests reales de regresión cubriendo `TASK-A1` (`4`), `TASK-A2` (`5`) y `TASK-A3` (`2`). |
| [JARVIS_PHASE_A_CERTIFICATION.md](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/audit_forensic_jarvis/JARVIS_PHASE_A_CERTIFICATION.md) | Este documento formal de certificación de Fase A. |

---

## 5. Pruebas Ejecutadas (Comandos Exactos)

```powershell
# 1. Suite completa con cobertura (Gate A final, tras última edición de código)
$env:PYTHONPATH="codigo"
$env:COVERAGE_FILE="$env:TEMP\jarvis_phase_a_cov.db"
pytest -p no:cacheprovider --cov=jarvis --cov-report=term-missing -q

# 2. Linter, compilación, Constitución, ARB-19 Gate 1 y Seguridad unitaria (post-edición)
$env:PYTHONPATH="codigo"
ruff check codigo/
python -m compileall codigo/ -q
python -c "from jarvis.bootstrap.constitution_validator import ConstitutionValidator; r = ConstitutionValidator('codigo/jarvis').validate(); print(r); assert r.passed, r.violations"
pytest tests/test_phase19_gate1_storage.py tests/test_security.py -v

# 3. Verificación por tarea durante ejecución (referencia incremental)
# TASK-A1: pytest ... (99 items)
# TASK-A2: pytest ... (62 items) & verificación bajo --cov con test_phase15_recovery.py (16 items)
# TASK-A3: pytest ... (35 items)
# TASK-A4: pytest tests/test_phase_a_stabilization.py -v (sin PYTHONPATH explícito, 10 items previos al test #11) + escaneo UTF-8 de 155 archivos
```

---

## 6. Resultados Reales de Pruebas

- **Suite completa (`pytest -p no:cacheprovider --cov=jarvis --cov-report=term-missing -q`):**
  - **`355 passed in 260.71s (0:04:20)`** — `0` failed, `0` skipped, **`0` warnings** (`exit code 0`).
  - **Cobertura global en `codigo/jarvis`:** **`92%`** (`5,057` sentencias totales, `406` no cubiertas).
  - Nota de duración: ~125s de los 260.71s pertenecen al timeout preexistente de 12 tests en `tests/test_phase9_swarm.py` (`RISK-023`, planificado en Fase E/G).
- **Suite de estabilización (`tests/test_phase_a_stabilization.py`):** **`11/11 PASS`** integrados dentro de los `355 passed`.
- **Ruff (`ruff check codigo/`):** **`All checks passed!`** (`exit code 0`).
- **Compileall (`python -m compileall codigo/ -q`):** **`exit code 0`**.
- **ARB-19 Gate 1 (`tests/test_phase19_gate1_storage.py`):** **`9/9 PASS`** (en `15 passed in 0.84s` junto con `test_security.py`).
- **Seguridad unitaria (`tests/test_security.py`):** **`6/6 PASS`**.
- **ConstitutionValidator (`ConstitutionValidator('codigo/jarvis').validate()`):** **`passed=True, rules_checked=5, rules_passed=5, warnings=(), violations=()`**.
- **Auditoría UTF-8 sin BOM ni nulos (155 archivos):** **`errors: []` (`0` fallos)** y lectura limpia verificada en `README.md`, `ADR-013.MD`, `ADR-014.MD`.

---

## 7. Comparativa Antes vs Después (FASE A)

| Indicador | Antes (Commit `18799d7`) | Después (Cierre Fase A) |
| :--- | :--- | :--- |
| **Fallo de capacidad en flujo E2E** | Devolvía `SUCCESS` y emitía `MissionCompleted` (`RISK-002`) | Emite `AgentFailed` + `MissionFailed` y retorna `CoreStatus.ERROR` / `GatewayStatus.ERROR` |
| **Intents estándar en `IntentAnalyzer`** | Apuntaban a 4 capacidades inexistentes | Apuntan a `LLM_CAPABILITY` registrada por defecto |
| **Lectura/escritura automática memoria** | Roto en `Orchestrator:51` (`ParsedIntent` + `pass`) y `AgentCompleted` sin `"output"` (`RISK-008`) | `AgentCompleted["output"] -> MemorySubscriber -> MemoryEngine -> Orchestrator` funcional + logging `WARNING` |
| **Fallo de `BaseTool` / `start_step >= 3`** | `AttributeError` en `tool_res.error` y `last_result.success` (`RISK-019`) | `ToolFailed` con `tool_res.error_message` y guard `last_result is None` sin crashes |
| **FastAPI startup / shutdown** | `@app.on_event` deprecado (4 warnings) y `CoreEngine` quedaba `UNINITIALIZED` (`RISK-003`) | `lifespan` moderno; arranca y apaga `EventBus` + `CoreEngine`; **0 warnings FastAPI** |
| **Deadlock `SQLiteLogger`** | Posible bloqueo infinito en `get_logs_by_trace()` tras error `INSERT` (`RISK-009`) | `task_done()` garantizado en `finally:` + reporte a `sys.stderr` |
| **Cierre SQLite multi-hilo en `PersistentEventStore`** | Fuga de conexiones en hilos worker tras `close()` (`WinError 32`) | Cierre determinista de todas las conexiones thread-local con `RLock` |
| **`ruff check codigo/`** | Crasheaba con `exit code 2` (`Unknown rule selector: W503`) | **`All checks passed!` (`exit code 0`)** |
| **`.github/workflows/ci.yml`** | Roto (`test_security_integration.py` inexistente y `continue-on-error: true`) (`RISK-015`) | Sin `continue-on-error`; todos los comandos existen y están verificados localmente |
| **Encoding `README.md` / ADRs / `.gitignore`** | UTF-16LE BOM, byte `\x00` en `README.md` y mojibake (`RISK-024`) | UTF-8 estricto sin BOM ni nulos en los 155 archivos inspeccionados |
| **Suite Pytest** | `344 passed, 4 warnings in 262.21s` | **`355 passed, 0 warnings in 260.71s`** |

---

## 8. Evidencia de Retrocompatibilidad

- Los **`344` tests preexistentes** de la línea base siguen pasando al 100% sin haber modificado ni relajado una sola aserción en ninguno de los archivos de test existentes (`git diff tests/` muestra **0 cambios** en tests legacy).
- Se respetó que `AgentEngine()` y `AgentExecutor()` directos mantengan el `CapabilityRegistry` vacío exigido por `tests/test_phase3b_r1.py` y `tests/test_phase3b_capabilities.py` (no se añadieron shims ni registros globales).
- No se registraron los nombres mock de `tests/test_phase3a_functional.py` en `SystemProviders`, evitando `DuplicateCapabilityException`.
- Se preservó `data=result.data` en `CoreResponse` ante fallos de capacidad para compatibilidad con `tests/test_phase4_cognitive.py`.
- `lifespan` de FastAPI detecta mediante banderas si el fixture de test ya inició `SystemEventBus`/`CoreEngine`, manteniendo compatibilidad intacta con `tests/test_phase13_gateway.py` y `tests/test_phase13_websocket.py`.

---

## 9. Estado de ARB-19 Gate 1

- No se realizaron modificaciones en `codigo/jarvis/memory/store.py`, `codigo/jarvis/memory/models.py`, `codigo/jarvis/memory/engine.py` ni `tests/test_phase19_gate1_storage.py`.
- Ejecución verificada tras el último cambio de código: **`9/9 passed`** (`test_t5_idempotency`, `test_t5b_idempotency_conflict`, `test_t6_full_read_model_recovery`, `test_t6b_forgotten_survives_replay`, `test_t9_atomic_projection_checkpoint`, `test_t10_exact_replay_identity`, `test_t11_semantic_collision`, `test_t6c_lifecycle_transitions`, `test_t6d_invalid_transitions`).
- Gates 2–4 permanecen diferidos a **Fase F (`TASK-F1`)** conforme al Plan Maestro.

---

## 10. Estado de `ConstitutionValidator`

- Todas las 5 reglas constitucionales permanecen íntegras y sin debilitar. En `validate_ast()` únicamente se retiró la variable local no leída `initial_len` (`F841`).
- Resultado verificado tras la última edición de código: **`passed=True, rules_checked=5, rules_passed=5, warnings=(), violations=()`**.

---

## 11. Riesgos Pendientes (Diferidos a Fases B–J)

FASE A estabiliza el flujo y las herramientas, pero **JARVIS IA aún NO es apto para producción** hasta completar Fases B–J:
- **P0 Seguridad (Fase B):** `gateway/api.py` sigue sin autenticación/RBAC (`RISK-001`), `exec_tools.py`/`file_tools.py` tienen RCE y path traversal (`RISK-004`/`005`), `security/` tiene account takeover y criptografía rota (`RISK-006`/`012`), `starlette==0.38.6` sigue desactualizada (`RISK-014`).
- **P0 IA Real (Fase D):** `Orchestrator`, `LLMCapability` y `CognitiveEngine` siguen operando por defecto con `MockLLMAdapter`/`DummyLLMClient` (`RISK-007`).
- **P1/P2 Concurrencia, Arquitectura, ARB-19 y 24/7 (Fases C, E–J):** bloqueo por estado global `RUNNING` en `CoreEngine` (`RISK-011`), ciclos entre subpaquetes, `WorkspaceRegistry` solo en RAM (`RISK-016`), ARB-19 Gates 2–4 y `PersistentVectorProvider.forget()` (`RISK-017`/`020`), `test_phase9_swarm.py` con ~125s (`RISK-023`), y advertencias legacy de whitespace Ruff (`W291/W292/W293` en 46 archivos, diferidas a Fase C/G).

---

## 12. Resumen de `git diff` y Estado del Working Tree

- **Modificados (tracked):** `21` archivos (`15` archivos bajo `codigo/jarvis/` + `6` de configuración/documentación: `pyproject.toml`, `.github/workflows/ci.yml`, `.gitignore`, `README.md`, `documentacion/02_ADR/ADR-013.MD`, `documentacion/02_ADR/ADR-014.MD`, con `348 insertions(+), 158 deletions(-)` en archivos de texto).
- **Nuevos sin seguimiento (untracked):**
  - `AUDITORIA_FORENSE_JARVIS_IA.md` (preexistente, preservado intacto)
  - `PLAN_MAESTRO_REMEDIACION_JARVIS_IA.md`
  - `JARVIS_REMEDIATION_LEDGER.md`
  - `JARVIS_PHASE_A_CERTIFICATION.md`
  - `tests/test_phase_a_stabilization.py`
- **Residuos temporales:** `0` archivos `.db`, `.sqlite`, `.coverage` o temporales en el árbol de trabajo.
- **Estado Git:** Sin commits creados (`18799d7` intacto como HEAD para revisión).

---

## 13. Mensaje de Commit Recomendado

```text
fix(core,gateway,ci): complete Phase A stabilization (TASK-A1..A4)

- Propagate capability and agent failures from Orchestrator to CoreEngine
  (MissionFailed / CoreStatus.ERROR) preserving response data, and route
  standard intents to registered LLM_CAPABILITY while keeping legacy tests intact
- Fix automatic memory round-trip (str query_text in MemoryQuery, AgentCompleted
  output payload for MemorySubscriber), StepEngine error_message attribute bug,
  Orchestrator start_step >= max_steps guard, and multi-thread SQLite handle cleanup
  in PersistentEventStore.close()
- Migrate FastAPI Gateway lifecycle from deprecated @app.on_event to lifespan
  (starting/stopping SystemEventBus and CoreEngine) and prevent SQLiteLogger queue
  deadlocks on INSERT errors via finally task_done()
- Repair pyproject.toml Ruff/Pytest config (remove W503, set pythonpath=["codigo"]),
  resolve the 10 active E/F Ruff errors, fix CI workflow without continue-on-error,
  remove legacy codigo.bootstrap import fallback, and normalize UTF-8 without BOM
- Add Master Remediation Plan, Remediation Ledger, Phase A Certification, and
  11 regression tests in tests/test_phase_a_stabilization.py
```

---

## 14. Veredicto Formal de Certificación de Fase A

- **Veredicto:** **`PASS`**
- **Puerta Gate A:** **APROBADA** (`355 passed, 0 failed, 0 warnings`, cobertura `92%`, Ruff `0`, `compileall` `0`, ARB-19 Gate 1 `9/9`, `ConstitutionValidator` `5/5`, UTF-8 limpio).
- **Control de Alcance:** Se detiene formalmente la ejecución al término de la **FASE A**. No se ha iniciado ni modificado alcance perteneciente a las Fases B, C, D, E, F, G, H, I o J.
