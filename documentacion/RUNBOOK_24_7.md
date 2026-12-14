# Runbook Operacional — JARVIS IA (`v1.0.0` Producción 24/7)

## 1. Arquitectura de Despliegue Soberano (`v1.0.0`)

- **API Backend (`jarvis-api`):** FastAPI + Uvicorn (`jarvis.runtime:create_runtime_api_app`) con `RuntimeEngine` y contenedor DI unificado (instancia única de `IntelligenceGateway`, `LocalRAGStore`, `CockpitTelemetryService`, `SyncNodeEndpoint`, `LocalVoicePipeline` y `AutonomyDaemonRunner`).
  - **Persistencia SQLite WAL:** todas las bases SQLite (`jarvis.db`, `vector.db`, `telemetry.db`, `rag_local.db`, `autonomy.db`, `sync_outbox.db`) operan con `PRAGMA journal_mode = WAL`, `busy_timeout = 5000`, `synchronous = NORMAL`, índices compuestos y paginación SQL `O(limit)`. Vectores en BLOB binario `float32` compacto y cursores E2EE persistentes en `sync_transport_cursors`.
  - **Resiliencia 24/7:** `CoreEngine` aísla fallos por misión con un `CircuitBreaker` de almacenamiento auto-recuperable (`HALF_OPEN`) sin congelar el servidor global en `CoreState.FAILED`, ejecuta `recover_state()` al arranque y protege el `SystemEventBus` con backpressure explícito (`HTTP 503` + `Retry-After`).
  - **Seguridad Fail-Closed (`JARVIS_ENV=production`):** exige `JARVIS_AUTH_ENABLED=true`, `JARVIS_SECRET_MASTER_KEY` externa (nunca bajo `/app/data`), `JARVIS_EVENT_SIGNING_KEY`, credenciales administrativas válidas, RBAC con permisos `approve` y `audit` separados de `execute`, planes **ADR-002** congelados y firmados en SQLite (bloqueando claves reservadas en `metadata`), bóveda HKDF particionada por `(workspace_id, user_id)` y `EventSigner` activo.
- **Consola Web PWA (`jarvis-web`):** Next.js `16.5.1` App Router standalone (`frontend/`, puerto `3000`, `manifest.webmanifest`, 0 CVEs en `npm audit --audit-level=high`).
  - Autenticación web mediante Cookies `HttpOnly; SameSite=Strict` + `X-CSRF-Token` (`GET /api/v1/auth/session` al recargar `F5`) y tickets efímeros single-use `POST /api/v1/auth/ws-ticket` (TTL 30 s, prohibido `?token=` en WebSockets) con reconexión exponencial (`1s → 2s → 5s → 15s`).
  - Vistas reales conectadas para **Documentos RAG (`ADR-029`)**, **Trazas de Herramientas (`ADR-031`)**, **Voz Local Offline (`ADR-028`)**, **Aprobaciones (`ADR-002`)** y **Centro Omnicanal** (validación estricta de `evt.origin` y URLs `^https?://`).
- **Puente WhatsApp Privado (`jarvis-whatsapp-bridge`):** Node.js 20 (`scripts/whatsapp_bridge/Dockerfile`, `npm ci --omit=dev`, usuario no-root `node`, sin `git`).
  - Expuesto **únicamente** en la red interna `jarvis_internal` (`expose: ["8090"]`, sin publicación en host).
  - Exige `X-Jarvis-Bridge-Token` (`crypto.timingSafeEqual`), firma webhooks hacia `jarvis-api` con `X-Jarvis-Webhook-Signature` (HMAC-SHA256 + ventana anti-replay 300 s), limita cuerpos a `2 MB`, aplica rate-limit token-bucket anti-ban y confina `send_media` vía `fs.realpathSync` dentro de `WA_MEDIA_STAGING_DIR` (bloqueando symlinks, extensiones no permitidas y > 16 MB; siempre exige aprobación **ADR-002**).
- **Agente Nativo Ligero Windows 11 (`jarvis_desktop`):** `python -m jarvis_desktop` / `jarvis-desktop` (~15 MB RAM, 0 imports de `sqlite3`/`jarvis.*`).
  - Keystore Windows DPAPI con prototipos Win64 explícitos y limpieza `ctypes.memset` (fallback autenticado `AESGCM` en Linux/macOS), `SingleInstanceGuard` con reclamación automática de lockfiles huérfanos por PID muerto, System Tray `Shell_NotifyIconW`, `RegisterHotKey` (`Ctrl+Alt+J` / `Ctrl+Alt+Space`) y `DoubleClapDetector` PCM en RAM enfocando una única ventana PWA.

---

## 2. Variables de Entorno Obligatorias y Opcionales

Ver plantilla completa en [.env.example](../.env.example).

| Grupo | Variables | Notas de Producción |
| :--- | :--- | :--- |
| **Modo y Auth** | `JARVIS_ENV=production`, `JARVIS_INFRA_MODE=real`, `JARVIS_AUTH_ENABLED=true` | Modo fail-closed; prohíbe `DummyLLMClient` y `DeterministicEmbeddingProvider`. |
| **Secretos** | `JARVIS_SECRET_MASTER_KEY`, `JARVIS_EVENT_SIGNING_KEY`, `JARVIS_WA_BRIDGE_SECRET` | Obligatorios (>= 16 chars). Jamás guardar `.vault_key` dentro de `/app/data`. |
| **Operadores** | `JARVIS_API_TOKEN`, `JARVIS_ADMIN_USERNAME`, `JARVIS_ADMIN_PASSWORD`, `JARVIS_AUTHORIZED_WORKSPACES` | Contraseña admin >= 12 chars en producción. |
| **IA Local/Remota** | `OLLAMA_BASE_URL`, `JARVIS_OLLAMA_MODEL`, `JARVIS_OLLAMA_EMBEDDING_MODEL`, `JARVIS_TRUSTED_LOCAL_LLM_HOSTS`, `GEMINI_API_KEY` | En Docker Compose usar `OLLAMA_BASE_URL=http://ollama:11434`. |
| **Bases SQLite** | `JARVIS_DB_PATH`, `JARVIS_VECTOR_DB_PATH`, `JARVIS_TELEMETRY_DB_PATH`, `JARVIS_RAG_DB_PATH`, `JARVIS_AUTONOMY_DB_PATH`, `JARVIS_SYNC_OUTBOX_DB_PATH` | Todas en `/app/data/` sobre volumen persistente `jarvis_data`. |
| **WhatsApp & Staging** | `JARVIS_WA_BRIDGE_URL`, `WA_MEDIA_STAGING_DIR`, `JARVIS_WA_OWNER_PHONE`, `JARVIS_WA_WHITELIST` | En Docker Compose: `JARVIS_WA_BRIDGE_URL=http://jarvis-whatsapp-bridge:8090`. |
| **Voz Local Offline** | `JARVIS_FASTER_WHISPER_MODEL`, `JARVIS_WHISPER_CPP_BIN`, `JARVIS_WHISPER_CPP_MODEL`, `JARVIS_PIPER_BIN`, `JARVIS_PIPER_MODEL` | Sin pesos locales configurados, reporta `BLOCKED` honesto (0 fallback a nube bajo `LOCAL_ONLY`). |

---

## 3. Endpoints de Salud, Seguridad y Observabilidad (SRE)

| Endpoint | Autenticación / Permiso | Propósito |
| :--- | :--- | :--- |
| `GET /healthz` | Pública | Liveness del proceso ASGI. |
| `GET /readyz` | Pública | Verifica `CoreEngine == READY`, `SystemEventBus` activo y acceso SQLite (`503` si falla). |
| `GET /v1/intelligence/health` | Pública | Estado del `IntelligenceGateway`, modo offline y guardia `LOCAL_ONLY`. |
| `GET /api/v1/system/health/deep` | Auth `read` + `X-Workspace-ID` | Sondas I/O profundas (`latency_ms`) de los subsistemas centrales. |
| `GET /v1/sync/status` | Auth `read` + `X-Workspace-ID` | Estado del endpoint E2EE Sync (`device_id`, pares confiables, outbox pendiente). |
| `GET /v1/intelligence/voice/status` | Auth `read` + `X-Workspace-ID` | Disponibilidad real (`PASS`/`BLOCKED`) de STT/TTS y bytes en RAM volátil. |
| `GET /v1/intelligence/tools/traces` | Auth `read` + `X-Workspace-ID` | Trazas sanitizadas de ejecución en `LocalToolSandbox` (`ADR-031`). |
| `POST /api/v1/auth/login` / `GET /api/v1/auth/session` / `POST /api/v1/auth/logout` | Rate-limited / Cookie `HttpOnly` + `X-CSRF-Token` | Ciclo de vida de sesiones web sin exponer tokens en `localStorage`. |
| `POST /api/v1/auth/ws-ticket` | Auth `read` + `X-Workspace-ID` | Emite ticket WebSocket efímero single-use (TTL 30 s). |
| `POST /api/v1/missions/{id}/confirm` | Auth **`approve`** + `X-Workspace-ID` | Aprueba/rechaza el plan **ADR-002** congelado y firmado en servidor. |
| `GET` / `POST /api/v1/system/backups` | Auth `read` / `write` + `X-Workspace-ID` | Lista respaldos verificados o dispara un respaldo online inmediato. |
| `GET /metrics` | Auth `read` (o `JARVIS_METRICS_PUBLIC=true`) | Métricas Prometheus (`jarvis_core_ready`, tokens, costes, colas). |

---

## 4. Procedimiento de Respaldo y Restauración Multi-DB (Sin `WinError 32`)

`BackupManager` respalda atómicamente todas las bases SQLite activas (`jarvis.db`, `vector.db`, `telemetry.db`, `rag_local.db`), `.tombstones.jsonl` y `oauth_vault.json` (excluyendo siempre `JARVIS_SECRET_MASTER_KEY`) en un bundle verificado con `manifest.json` (SHA-256 + `PRAGMA integrity_check`), y restaura en vivo mediante `sqlite3.Connection.backup()` + `PRAGMA wal_checkpoint(TRUNCATE)` evitando bloqueos `WinError 32` en Windows e inodos huérfanos en Linux.

### Vía CLI (base principal)
```bash
python -m jarvis backup --db-path data/jarvis.db --out-dir data/backups --max-backups 7
python -m jarvis backup --verify data/backups/<archivo>.db
python -m jarvis backup --restore data/backups/<archivo>.db --db-path data/jarvis.db
```

### Vía Bundle Multi-DB Atómico (todas las DBs + tombstones + vault)
```bash
python -c "
from jarvis.persistence.backup import BackupManager
bm = BackupManager('data/jarvis.db', backup_dir='data/backups')
bundle = bm.create_multi_db_bundle(
    extra_db_paths={
        'vector': 'data/vector.db',
        'telemetry': 'data/telemetry.db',
        'rag': 'data/rag_local.db',
    },
    vault_path='data/oauth_vault.json',
)
print(bundle)
"
```

Para restaurar un bundle verificado (re-aplicando automáticamente los tombstones **ADR-016**):
```bash
python -c "
from jarvis.persistence.backup import BackupManager
bm = BackupManager('data/jarvis.db', backup_dir='data/backups')
print(bm.restore_bundle('data/backups/<bundle_dir>'))
"
```
Validar siempre al finalizar que `/readyz` responde `200` y `/api/v1/system/health/deep` devuelve `HEALTHY`.

---

## 5. Operación en Docker Compose y Windows 11

```bash
# Levantar stack completo (3 servicios)
docker compose up --build -d jarvis-api jarvis-web jarvis-whatsapp-bridge

# Comprobar estado y logs estructurados JSON
docker compose ps
docker compose logs -f --tail=100 jarvis-api
```

Agente nativo Windows 11 y scripts locales endurecidos:
```powershell
# Diagnóstico del agente Desktop (DPAPI 64-bit + instancia única + Gateway)
python -m jarvis_desktop --check --disable-clap

# Inicio local respetando JARVIS_AUTH_ENABLED=true de .env
powershell -ExecutionPolicy Bypass -File scripts/start_jarvis_local.ps1

# Detención segura (valida ProcessName y CommandLine antes de Stop-Process)
powershell -ExecutionPolicy Bypass -File scripts/stop_jarvis_stack.ps1
```

---

## 6. Resolución de Incidentes

1. **`jarvis-api` no arranca en `JARVIS_ENV=production`:** verificar que `JARVIS_SECRET_MASTER_KEY` (>= 16 chars, no ubicada dentro de `/app/data`), `JARVIS_AUTH_ENABLED=true` y `JARVIS_API_TOKEN` o `JARVIS_ADMIN_USERNAME`/`JARVIS_ADMIN_PASSWORD` (>= 12 chars) estén definidos en `.env`.
2. **Error `403 CSRF token missing or invalid` en consola web:** recargar con `F5` (`GET /api/v1/auth/session` refresca `csrf_token`) o volver a iniciar sesión en **Auth & Workspaces**; comprobar que `JARVIS_CORS_ORIGINS` incluya exactamente el origen de la PWA (`http://127.0.0.1:3000`).
3. **Error `403 Insufficient permissions` al aprobar una misión ADR-002 o purgar RAG ADR-016:** el rol requiere permiso `approve` (roles `ADMIN` o `APPROVER`; el permiso `execute` ya no permite auto-aprobar).
4. **WebSocket cerrado con `1008`:** nunca enviar `?token=` en query string; usar `POST /api/v1/auth/ws-ticket` (TTL 30 s single-use).
5. **Puente WhatsApp devuelve `401` o rechaza `send_media`:** verificar que `JARVIS_WA_BRIDGE_SECRET` coincida entre `jarvis-api` y `jarvis-whatsapp-bridge`, y que el archivo adjunto esté físicamente dentro de `WA_MEDIA_STAGING_DIR` sin symlinks, con extensión permitida y tamaño <= 16 MB.
6. **Lockfile huérfano tras cierre abrupto en Windows 11:** `SingleInstanceGuard` detecta automáticamente PIDs muertos mediante `OpenProcess`/`GetExitCodeProcess` y reclama el lock en el siguiente inicio de `python -m jarvis_desktop`.
7. **Degradación temporal de almacenamiento SQLite:** `CoreEngine` abre su `CircuitBreaker` de almacenamiento por misión sin bloquear el servidor completo y transiciona a `HALF_OPEN` automáticamente tras el cooldown para auto-recuperarse.
