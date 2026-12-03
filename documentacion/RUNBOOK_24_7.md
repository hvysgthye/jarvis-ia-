# Runbook Operacional — JARVIS IA

## 1. Arquitectura de Despliegue y Estado de Verificación
- **API Backend (`jarvis-api`):** FastAPI + Uvicorn servido sobre `jarvis.runtime:create_runtime_api_app` (arranca `RuntimeEngine`, valida `ConstitutionValidator`, activa watchdog opcional y carga `SystemConfiguration.from_env()` con lectura automática de `.env` local vía stdlib cuando existe), SQLite en modo WAL con auto-creación de carpetas padre (`data/*.db`), `ModelRouter` (`GeminiAdapter` + fallback `OllamaAdapter` con modo JSON nativo), `SessionManager` con SQLite (`auth_sessions`, hash `SHA-256`) y autenticación fail-closed (`JARVIS_AUTH_ENABLED=true`).
- **Consola Web (`jarvis-web`):** Next.js 14 App Router standalone (`frontend/`) en puerto `3000` conectada al Gateway vía REST + WebSockets (`/api/v1/ws/missions/{id}`), con tarjeta **"Respuesta de JARVIS"**, panel de login/logout, administración de workspaces y soporte para **ADR-002** (`Approve`/`Reject`).
- **Contenedores (`Dockerfile`, `frontend/Dockerfile`, `docker-compose.yml`):** Manifiestos revisados estáticamente (`pip install --no-deps .` para CLI `jarvis`, rutas `/app/data/*` y `OLLAMA_BASE_URL=http://ollama:11434` en Compose), listos para construirse en un entorno con Docker Engine (no verificados en ejecución en este host Windows por ausencia de `docker`).
- **Supervisor y Watchdog (`SystemSupervisor`):** Hilo daemon periódico activable vía `JARVIS_WATCHDOG_ENABLED=true` que inspecciona estados y flags en proceso (`GenericComponentHealthChecker`); no realiza sondas I/O activas por subsistema externo más allá de la sonda SQLite de `/readyz`.

---

## 2. Bootstrap de Seguridad, Workspaces y Tokens (`JARVIS_AUTH_ENABLED=true`)
Con autenticación habilitada (valor por defecto en producción), toda ruta protegida exige `Authorization: Bearer <token>` y `X-Workspace-ID` autorizado:

1. **Vía Variables de Entorno al Arranque:**
   - `JARVIS_AUTHORIZED_WORKSPACES=default_workspace,ops_ws` autoriza workspaces iniciales.
   - `JARVIS_API_TOKEN` (>= 16 caracteres) purga tokens bootstrap previos (`purge_by_source("bootstrap_env")`) y registra una sesión `ADMIN` activa para rotación limpia.
   - `JARVIS_ADMIN_USERNAME` + `JARVIS_ADMIN_PASSWORD` (`>= 8` caracteres) registran un usuario administrador en `CredentialStore` para autenticarse con `POST /api/v1/auth/login` (`{"username": "...", "password": "..."}`).
2. **Vía CLI Compartiendo la Base SQLite (`JARVIS_DB_PATH`):**
   ```bash
   python -m jarvis workspace add ops_ws --db-path data/jarvis.db --json
   python -m jarvis token create --user operador1 --role OPERATOR --workspaces ops_ws --db-path data/jarvis.db --json
   python -m jarvis token revoke --token <token> --db-path data/jarvis.db --json
   ```
3. **Vía API (`/api/v1/auth/*`, `/api/v1/workspaces`):**
   - `POST /api/v1/auth/login` (emite Bearer token) y `POST /api/v1/auth/logout` (revoca token activo).
   - `POST /api/v1/workspaces` (`{"workspace_id": "nuevo_ws"}`) y `GET /api/v1/workspaces` (rol `ADMIN`).

---

## 3. Sondas de Salud y Observabilidad (SRE)
| Endpoint | Autenticación | Propósito Real |
| :--- | :--- | :--- |
| `GET /healthz` (`/health`) | Pública | Liveness básico del proceso ASGI. |
| `GET /readyz` (`/health/ready`) | Pública | Verifica `CoreEngine.state == READY`, `SystemEventBus.is_running == True` y `check_correlation_exists` en SQLite (`503` si falla). |
| `GET /metrics` | Bearer `read` (o `JARVIS_METRICS_PUBLIC=true`) | Exportación Prometheus (`jarvis_core_ready`, `jarvis_eventbus_running`, `jarvis_llm_tokens_total`, `jarvis_llm_cost_usd_total` y métricas internas). |
| `GET /api/v1/system/status` | Bearer `read` + `X-Workspace-ID` | Proveedores del `ModelRouter` (`adapters`), uso por workspace (`get_workspace_usage`), skills y `mcp_servers` / `mcp_tools`. |
| `POST /api/v1/auth/login` | Pública (rate-limited) | Emite `access_token` Bearer validando usuario/contraseña (`scrypt`). |

- **Logs JSON y Redacción de Secretos:** Configurar `JARVIS_LOG_JSON=true`. `EnterpriseLogger` y `SQLiteLogger` redactan `Bearer ...`, claves `AIza...` y claves sensibles en texto o `extra`.

---

## 4. Variables de Entorno Activas en el Código
- **Gemini y Ollama:** `GEMINI_API_KEY`, `JARVIS_GEMINI_MODEL`, `JARVIS_GEMINI_EMBEDDING_MODEL`, `OLLAMA_BASE_URL` (también acepta `OLLAMA_HOST` / `JARVIS_OLLAMA_HOST`), `JARVIS_OLLAMA_MODEL`, `JARVIS_OLLAMA_EMBEDDING_MODEL`, `JARVIS_LLM_PROVIDER`, `JARVIS_PRIMARY_PROVIDER`, `JARVIS_LLM_FALLBACK_PROVIDER`, `JARVIS_DOTENV_PATH` (ruta alternativa a `.env`).
- **Seguridad y Almacenamiento:** `JARVIS_AUTH_ENABLED`, `JARVIS_API_TOKEN`, `JARVIS_ADMIN_USERNAME`, `JARVIS_ADMIN_PASSWORD`, `JARVIS_AUTHORIZED_WORKSPACES`, `JARVIS_METRICS_PUBLIC`, `JARVIS_CORS_ORIGINS`, `JARVIS_DB_PATH`, `JARVIS_VECTOR_DB_PATH`, `JARVIS_TELEMETRY_DB_PATH` (auto-crean subdirectorios padre al arrancar), `JARVIS_LOG_JSON`, `JARVIS_WATCHDOG_ENABLED`, `JARVIS_WATCHDOG_INTERVAL`.

---

## 5. Procedimiento de Respaldo y Restauración SQLite
```bash
# Crear respaldo en caliente (PRAGMA wal_checkpoint(TRUNCATE) + sqlite3.Connection.backup() + integrity_check)
python -m jarvis backup --db-path data/jarvis.db --out-dir data/backups --max-backups 7

# Verificar integridad de un archivo existente
python -m jarvis backup --verify data/backups/<archivo>.db
```
Para restaurar, detener `jarvis-api`, invocar `BackupManager.restore_sqlite(backup_file, target_db)` y reiniciar comprobando `/readyz == 200`.

---

## 6. Respuesta ante Incidentes
1. **`/readyz` responde `503`:** Revisar logs JSON y validar estado de `CoreEngine` / `SystemEventBus` / ruta SQLite WAL.
2. **Misión en `AWAITING_CONFIRMATION`:** Aprobar o rechazar desde la consola Next.js o vía `POST /api/v1/missions/{id}/confirm` con `{"approved": true|false}`.
3. **Saturación (`429`):** Limite por workspace configurado a `10` req / `1.0s` (`RateLimiter`). Ajustar tasa de envío del cliente.
