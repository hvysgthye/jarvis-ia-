# Runbook Operacional — JARVIS IA (24/7)

## 1. Arquitectura de Despliegue y Estado de Verificación
- **API Backend (`jarvis-api`):** FastAPI + Uvicorn servido sobre `jarvis.runtime:create_runtime_api_app` (arranca `RuntimeEngine`, valida `ConstitutionValidator`, activa watchdog, respaldos periódicos y monitor proactivo opcionales, y carga `SystemConfiguration.from_env()` desde `.env`), SQLite en modo WAL (`EventStore`, `MemoryEngine`, `SessionManager`, `WhatsAppChannelAdapter` con políticas y cola Copiloto persistentes), `FileBackedSecretProvider` cifrado con Fernet (`oauth_vault.json` para OAuth2 PKCE), y autenticación fail-closed (`JARVIS_AUTH_ENABLED=true`).
- **Consola Web (`jarvis-web`):** Next.js 14 App Router standalone (`frontend/`) en puerto `3000` en modo dual (**Mission Control <-> Stark HUD**), con chat multi-turno (`web_session_*`), soporte **ADR-002** (`Approve`/`Reject`), **Centro Omnicanal** (QR WhatsApp, Gmail/Drive OAuth2 y control **Monitor 24/7**) y panel **Respaldos SQLite WAL & Sondas I/O Profundas (24/7)**. Por higiene XSS, el token Bearer permanece exclusivamente en memoria React (no en `localStorage`).
- **Puente WhatsApp (`jarvis-whatsapp-bridge`):** Servicio Node.js 20 (`scripts/whatsapp_bridge/Dockerfile`, usuario no-root `node`, puerto `8090`, volumen persistente `whatsapp_auth:/app/auth_info_baileys`) conectado vía `JARVIS_WA_BRIDGE_URL` y webhook RBAC.
- **Supervisor y Sondas I/O Profundas (`CallableProbeHealthChecker`):** Evalúa en `/api/v1/system/health/deep` latencia (`latency_ms`) e I/O real sobre `EventStore`, `MemoryEngine`, `CoreEngine`, `SystemEventBus`, `ModelRouter`, `MCPRegistry`, `BackupManager` y `ProactiveOmnichannelMonitor`.
- **Autonomía 24/7 Idempotente:**
  - `BackupManager.start_periodic_backups()` ejecuta respaldos SQLite WAL cada `JARVIS_AUTO_BACKUP_INTERVAL` s (`21600` = 6h por defecto cuando `JARVIS_AUTO_BACKUP_ENABLED=true`) fuera de `pytest` en modo `real`, con retención (`JARVIS_BACKUP_RETENTION=7`) y verificación `PRAGMA integrity_check`.
  - `ProactiveOmnichannelMonitor` inicia y se detiene idempotentemente vía `POST /api/v1/integrations/omnicanal/monitor/{start|stop}` o mediante `JARVIS_PROACTIVE_MONITOR_ENABLED=true` (`JARVIS_PROACTIVE_MONITOR_INTERVAL=300`).
  - `RuntimeEngine.shutdown()` detiene limpiamente `ProactiveOmnichannelMonitor`, `BackupManager`, `WhatsAppChannelAdapter`, `MemoryEngine`, `EventStore` y `SystemEventBus`.

---

## 2. Bootstrap de Seguridad, Workspaces y Sesiones (`JARVIS_AUTH_ENABLED=true`)
Con autenticación habilitada (valor por defecto en producción), toda ruta protegida exige `Authorization: Bearer <token>` y `X-Workspace-ID` autorizado:

1. **Vía Variables de Entorno al Arranque:**
   - `JARVIS_AUTHORIZED_WORKSPACES=default_workspace,ops_ws` autoriza workspaces iniciales.
   - `JARVIS_API_TOKEN` (>= 16 caracteres) registra un token estático con `metadata={"source": "bootstrap_env"}` y rota tokens bootstrap previos vía `purge_by_source("bootstrap_env")`.
   - `JARVIS_ADMIN_USERNAME` + `JARVIS_ADMIN_PASSWORD` (`>= 8` caracteres) registran la identidad `admin_<username>` con `metadata={"source": "admin_login"}` para `POST /api/v1/auth/login`. Las sesiones interactivas (`sess_...`) persisten en `auth_sessions` (SQLite WAL) y sobreviven reinicios de `jarvis-api` incluso si rota `JARVIS_API_TOKEN`.
2. **Vía CLI Compartiendo la Base SQLite (`JARVIS_DB_PATH`):**
   ```bash
   python -m jarvis workspace add ops_ws --db-path data/jarvis.db --json
   python -m jarvis token create --user operador1 --role OPERATOR --workspaces ops_ws --db-path data/jarvis.db --json
   python -m jarvis token revoke --token <token> --db-path data/jarvis.db --json
   ```
3. **Vía API (`/api/v1/auth/*`, `/api/v1/workspaces`):**
   - `POST /api/v1/auth/login` (emite Bearer token `sess_...`) y `POST /api/v1/auth/logout` (revoca token activo).
   - `POST /api/v1/workspaces` (`{"workspace_id": "nuevo_ws"}`) y `GET /api/v1/workspaces` (rol `ADMIN`).

---

## 3. Sondas de Salud, Monitor 24/7 y Observabilidad (SRE)
| Endpoint | Autenticación | Propósito Real |
| :--- | :--- | :--- |
| `GET /healthz` (`/health`) | Pública | Liveness básico del proceso ASGI. |
| `GET /readyz` (`/health/ready`) | Pública | Verifica `CoreEngine.state == READY`, `SystemEventBus.is_running == True` y `check_correlation_exists` en SQLite (`503` si falla). |
| `GET /api/v1/system/health/deep` | Bearer `read` + `X-Workspace-ID` | Ejecuta sondas I/O profundas (`deep_io_probe`, `latency_ms`) de los 8 componentes centrales. |
| `GET /metrics` | Bearer `read` (o `JARVIS_METRICS_PUBLIC=true`) | Exportación Prometheus (`jarvis_core_ready`, `jarvis_eventbus_running`, `jarvis_llm_tokens_total`, `jarvis_llm_cost_usd_total` y métricas internas). |
| `GET /api/v1/system/status` | Bearer `read` + `X-Workspace-ID` | Proveedores del `ModelRouter` (`adapters`), uso por workspace, skills y `mcp_servers` / `mcp_tools`. |
| `GET` / `POST /api/v1/system/backups` | Bearer `read` / `write` + `X-Workspace-ID` | Lista respaldos verificados y estado del scheduler; `POST` genera respaldo online inmediato con `PRAGMA integrity_check`. |
| `POST /api/v1/integrations/omnicanal/monitor/{action}` | Bearer `write` + `X-Workspace-ID` | Inicia (`start`) o detiene (`stop`) de forma idempotente `ProactiveOmnichannelMonitor`. |
| `POST /api/v1/auth/login` | Pública (rate-limited) | Emite `access_token` Bearer validando usuario/contraseña (`scrypt`). |

- **Logs JSON y Redacción de Secretos:** Configurar `JARVIS_LOG_JSON=true`. `EnterpriseLogger` y `SQLiteLogger` redactan `Bearer ...`, claves `AIza...`, `AQ.` y secretos sensibles en texto o `extra`.

---

## 4. Variables de Entorno Activas en el Código
- **Gemini y Ollama:** `GEMINI_API_KEY`, `JARVIS_GEMINI_MODEL`, `JARVIS_GEMINI_EMBEDDING_MODEL`, `OLLAMA_BASE_URL` (también `OLLAMA_HOST` / `JARVIS_OLLAMA_HOST`), `JARVIS_OLLAMA_MODEL`, `JARVIS_OLLAMA_EMBEDDING_MODEL`, `JARVIS_LLM_PROVIDER`, `JARVIS_PRIMARY_PROVIDER`, `JARVIS_LLM_FALLBACK_PROVIDER`, `JARVIS_DOTENV_PATH`.
- **Seguridad y Almacenamiento:** `JARVIS_AUTH_ENABLED`, `JARVIS_API_TOKEN`, `JARVIS_ADMIN_USERNAME`, `JARVIS_ADMIN_PASSWORD`, `JARVIS_AUTHORIZED_WORKSPACES`, `JARVIS_METRICS_PUBLIC`, `JARVIS_CORS_ORIGINS`, `JARVIS_SECRET_MASTER_KEY`, `JARVIS_OAUTH_VAULT_PATH`, `JARVIS_DB_PATH`, `JARVIS_VECTOR_DB_PATH`, `JARVIS_TELEMETRY_DB_PATH`, `JARVIS_LOG_JSON`, `JARVIS_WATCHDOG_ENABLED`, `JARVIS_WATCHDOG_INTERVAL`.
- **Autonomía, Respaldos, Skills, MCP y Omnicanal:** `JARVIS_AUTO_BACKUP_ENABLED`, `JARVIS_AUTO_BACKUP_INTERVAL`, `JARVIS_BACKUP_RETENTION`, `JARVIS_PROACTIVE_MONITOR_ENABLED`, `JARVIS_PROACTIVE_MONITOR_INTERVAL`, `JARVIS_SKILLS_DIR`, `JARVIS_MCP_CONFIG`, `JARVIS_MCP_ENABLED`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `JARVIS_WA_BRIDGE_URL`, `JARVIS_WA_OWNER_PHONE`, `JARVIS_WA_WHITELIST`.

---

## 5. Procedimiento de Respaldo y Restauración SQLite
```bash
# Crear respaldo en caliente (PRAGMA wal_checkpoint(TRUNCATE) + sqlite3.Connection.backup() + integrity_check)
python -m jarvis backup --db-path data/jarvis.db --out-dir data/backups --max-backups 7

# Verificar integridad de un archivo existente
python -m jarvis backup --verify data/backups/<archivo>.db

# Restaurar un respaldo verificado (escritura atómica vía archivo temporal + os.replace)
python -m jarvis backup --restore data/backups/<archivo>.db --db-path data/jarvis.db
```
Para restaurar en producción, detener primero el servicio (`docker compose stop jarvis-api` o detener proceso local), ejecutar `--restore` validando `"integrity_ok": true` y volver a iniciar comprobando `/readyz == 200` y `/api/v1/system/health/deep`.

---

## 6. Docker Compose (3 Servicios) y Autoarranque en Windows 11
- **Docker Compose:** `docker compose up --build -d jarvis-api jarvis-web jarvis-whatsapp-bridge` levanta el backend (`8000`, usuario no-root `jarvis`, con `skills/` y `config/` incluidos), la consola web (`3000`) y el puente WhatsApp (`8090`, usuario no-root `node`), conservando datos en los volúmenes `jarvis_data` (`/app/data`) y `whatsapp_auth` (`/app/auth_info_baileys`).
- **Autoarranque Opcional Windows 11 (sin privilegios de Administrador):**
  - Instalar acceso directo reversible `JARVIS_IA_AutoStart.lnk` en `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup`:
    ```powershell
    powershell -ExecutionPolicy Bypass -File scripts/install_jarvis_autostart.ps1 -WithClapSentinel -NoStartNow
    ```
  - Desinstalar (elimina `.lnk` y cualquier `.vbs` heredado):
    ```powershell
    powershell -ExecutionPolicy Bypass -File scripts/uninstall_jarvis_autostart.ps1
    ```
  - Ambos scripts soportan `-DryRun` para previsualización segura sin modificar archivos.

---

## 7. Respuesta ante Incidentes
1. **`/readyz` responde `503`:** Revisar logs JSON y validar `/api/v1/system/health/deep`, permisos sobre `/app/data` (usuario `jarvis` en Docker) y ruta SQLite WAL.
2. **Misión en `AWAITING_CONFIRMATION`:** Aprobar o rechazar desde la consola Next.js, **Centro Omnicanal** (cola Copiloto WhatsApp) o vía `POST /api/v1/missions/{id}/confirm` con `{"approved": true|false}`.
3. **Saturación (`429`):** Límite por workspace configurado a `10` req / `1.0s` (`RateLimiter`). Ajustar tasa de envío del cliente.
