# Runbook Operacional 24/7 — JARVIS IA

## 1. Arquitectura de Despliegue
- **API Backend (`jarvis-api`):** FastAPI + Uvicorn servido sobre `jarvis.bootstrap:create_api_app --factory`, con SQLite en modo WAL (`jarvis.db`, `vector.db`, `telemetry.db`), `SystemSupervisor` watchdog activo, `ModelRouter` (`GeminiAdapter` + fallback `OllamaAdapter`) y autenticación fail-closed (`JARVIS_AUTH_ENABLED=true`).
- **Consola Web (`jarvis-web`):** Next.js App Router standalone en puerto `3000` conectada al Gateway vía REST + WebSockets (`/api/v1/ws/missions/{id}`) con soporte nativo para flujos **ADR-002** (`Approve`/`Reject`).
- **Modelo Local Opcional (`ollama`):** Perfil Compose `--profile local-llm` en `11434`.

## 2. SONDAS DE SALUD Y OBSERVABILIDAD (SRE)
| Endpoint | Autenticación | Propósito |
|---|---|---|
| `GET /healthz` (`/health`) | Pública | Liveness básico del proceso ASGI. |
| `GET /readyz` (`/health/ready`) | Pública | Readiness real: `CoreEngine.state == READY`, `SystemEventBus.is_running == True` y lectura SQLite (`503` si falla). |
| `GET /metrics` | Bearer `read` (o `JARVIS_METRICS_PUBLIC=true`) | Exportación Prometheus (`jarvis_core_ready`, `jarvis_eventbus_running`, `jarvis_llm_tokens_total`, `jarvis_llm_cost_usd_total` y métricas internas). |
| `GET /api/v1/system/status` | Bearer `read` + `X-Workspace-ID` | Telemetría de proveedores IA, consumo por workspace, Skills y servidores MCP. |

- **Logs JSON y Redacción de Secretos:** Configurar `JARVIS_LOG_JSON=true`. `EnterpriseLogger` y `SQLiteLogger` redactan automáticamente tokens `Bearer ...`, claves `AIza...` y secretos en texto o `extra`.

## 3. PROCEDIMIENTO DE RESPALDO Y RESTAURACIÓN SQLITE
- **Respaldo en caliente:**
  ```bash
  python -m jarvis backup --db-path data/jarvis.db --out-dir data/backups --max-backups 7
  ```
  Ejecuta `PRAGMA wal_checkpoint(TRUNCATE)`, copia atómica mediante `sqlite3.Connection.backup()`, verificación obligatoria `PRAGMA integrity_check == ok` y rotación de retención.
- **Verificación de archivo existente:**
  ```bash
  python -m jarvis backup --verify data/backups/<archivo>.db
  ```
- **Restauración:** Detener `jarvis-api`, restaurar con `BackupManager.restore_sqlite(backup_file, target_db)` y reiniciar el servicio verificando `/readyz == 200`.

## 4. RESPUESTA ANTE INCIDENTES
1. **`/readyz` responde `503`:** Revisar logs JSON de `RuntimeEngine` y comprobar si algún circuito LLM (`CircuitBreaker`) abrió por fallos en Gemini; confirmar conectividad hacia `OLLAMA_HOST` como fallback local.
2. **Misión detenida en `AWAITING_CONFIRMATION`:** El operador debe aprobar o rechazar en la consola Next.js o vía `POST /api/v1/missions/{id}/confirm` con payload `{"approved": true|false}`.
3. **Saturación de EventBus (`429` / `EventBusBackpressureException`):** Reducir ráfaga por workspace (rate limit por defecto: 10 req/s/workspace) o escalar almacenamiento SSD para WAL.
