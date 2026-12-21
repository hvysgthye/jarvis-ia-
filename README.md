# JARVIS IA — Cognitive Autonomous System (`v1.0.0`)

Plataforma cognitiva autónoma multi-tenant *event-driven* con arquitectura hexagonal en DAG estricto (`ConstitutionValidator`: 5/5 invariantes, 0 ciclos Tarjan SCC), enrutamiento híbrido **Ollama local + Google Gemini API** (`ModelRouter` + `CircuitBreaker`), confirmación humana **ADR-002** no eludible con planes firmados en servidor, sandbox de ejecución gobernada, memoria híbrida **FTS5 BM25 + Vector float32**, sincronización **E2EE**, voz local 100 % en RAM, consola web **Next.js 16.5.1 PWA** y agente nativo ligero **Windows 11 System Tray**.

---

## Arquitectura Soberana `v1.0.0`

| Componente | Tecnología y Rol | Superficie de Red / Seguridad |
| :--- | :--- | :--- |
| **`jarvis-api`** | FastAPI + Uvicorn (`RuntimeEngine` + DI unificado) | Puerto `8000`, `JARVIS_AUTH_ENABLED=true` fail-closed, Cookies `HttpOnly; SameSite=Strict` + `X-CSRF-Token`, WS tickets single-use (TTL 30 s, sin `?token=`), RBAC separado (`read`/`write`/`execute`/`approve`/`audit`). |
| **`jarvis-web`** | Next.js `16.5.1` App Router PWA (`frontend/`) | Puerto `3000`, `manifest.webmanifest`, cabeceras CSP/`X-Frame-Options: DENY`, 0 CVEs en `npm audit --audit-level=high`, paneles reales RAG (`ADR-029`), Trazas (`ADR-031`), Voz (`ADR-028`) y Aprobaciones (`ADR-002`). |
| **`jarvis-whatsapp-bridge`** | Node.js 20 + Baileys (`scripts/whatsapp_bridge/`) | Red privada interna **`jarvis_internal`** (`expose: ["8090"]`, sin puerto público en host), `X-Jarvis-Bridge-Token` (`timingSafeEqual`), webhooks firmados HMAC-SHA256 con ventana anti-replay de 300 s y staging anti-LFI `WA_MEDIA_STAGING_DIR`. |
| **`jarvis_desktop`** | Agente nativo ligero Windows 11 (`desktop/`) | `python -m jarvis_desktop` / `jarvis-desktop` (~15 MB RAM), `Shell_NotifyIconW` System Tray, `RegisterHotKey` (`Ctrl+Alt+J` / `Ctrl+Alt+Space`), `DoubleClapDetector` PCM, DPAPI Win64 con limpieza `memset` y 0 acceso a SQLite/`jarvis.*` (`ADR-030`). |
| **Voz Local Offline** | `FasterWhisper`, `Whisper.cpp`, `Piper` (`codigo/jarvis/voice/`) | 100 % en RAM volátil (0 archivos temporales en disco), *barge-in* real con terminación inmediata de subproceso y detección wake-word acústica/léxica (`LOCAL_ONLY`). |

---

## Instalación y Configuración Rápida

```bash
python -m pip install -e ".[dev]"
cp .env.example .env
```

Variables obligatorias en modo producción (`JARVIS_ENV=production`):
- **Seguridad fail-closed:** `JARVIS_AUTH_ENABLED=true`, `JARVIS_SECRET_MASTER_KEY` (>= 16 chars, siempre fuera de `/app/data`), `JARVIS_EVENT_SIGNING_KEY`, `JARVIS_AUTHORIZED_WORKSPACES=default_workspace`, y al menos `JARVIS_API_TOKEN` (>= 16 chars) o `JARVIS_ADMIN_USERNAME` + `JARVIS_ADMIN_PASSWORD` (>= 12 chars).
- **Puente WhatsApp privado:** `JARVIS_WA_BRIDGE_SECRET` (>= 16 chars) y `WA_MEDIA_STAGING_DIR=data/media_staging`.
- **IA Local / Híbrida:** `OLLAMA_BASE_URL` (ej. `http://127.0.0.1:11434` en local o `http://ollama:11434` en Docker), `JARVIS_OLLAMA_MODEL`, `JARVIS_TRUSTED_LOCAL_LLM_HOSTS=127.0.0.1,localhost,::1,ollama,host.docker.internal`, y opcionalmente `GEMINI_API_KEY`.

Ver catálogo completo de variables en [.env.example](.env.example) y procedimientos 24/7 en [documentacion/RUNBOOK_24_7.md](documentacion/RUNBOOK_24_7.md).

---

## Ejecución por Componente

### 1. Stack Soberano con Docker Compose (Recomendado para 24/7)
```bash
cp .env.example .env
# Rellenar secretos en .env antes de iniciar
docker compose up --build -d jarvis-api jarvis-web jarvis-whatsapp-bridge

# Con servidor Ollama local incluido en la red privada jarvis_internal:
docker compose --profile local-llm up --build -d
```
Ver definición completa en [docker-compose.yml](docker-compose.yml).

### 2. CLI Oficial (`python -m jarvis` / `jarvis`)
```bash
python -m jarvis workspace add ws_demo --db-path data/jarvis.db --json
python -m jarvis token create --user ops --role OPERATOR --workspaces ws_demo --db-path data/jarvis.db --json
python -m jarvis serve --host 127.0.0.1 --port 8000
python -m jarvis health --json
python -m jarvis backup --db-path data/jarvis.db --out-dir data/backups --max-backups 7
python -m jarvis backup --restore data/backups/<archivo>.db --db-path data/jarvis.db
```

### 3. Consola Web PWA (`frontend/` — Next.js `16.5.1`)
```bash
cd frontend
npm ci
npm audit --audit-level=high
npm run lint
npm run typecheck
npm run build
npm run start
```
Abrir `http://127.0.0.1:3000` (instalable como PWA vía `manifest.webmanifest`). Al cargar, la consola consulta `/api/v1/auth/session`: cuando la autenticación fail-closed está activa (`JARVIS_AUTH_ENABLED=true`) y no existe sesión válida, muestra el modal de inicio de sesión con usuario y contraseña (Cookie `HttpOnly` + `X-CSRF-Token`, persistente tras pulsar `F5`). Una vez autenticado, el selector de workspace activo (con opción para registrar nuevos workspaces) y el botón de cierre de sesión están disponibles en la barra superior del Cockpit.

### 4. Agente Nativo Windows 11 (`python -m jarvis_desktop` / `jarvis-desktop`)
```powershell
# Diagnóstico rápido sin bloquear (verifica instancia única, DPAPI Win64 y salud del Gateway)
python -m jarvis_desktop --check --disable-clap

# Iniciar residente ligero en System Tray con hotkeys globales y Clap Sentinel
python -m jarvis_desktop --gateway-url http://127.0.0.1:8000 --pwa-url http://127.0.0.1:3000
```

Autoarranque opcional en Windows 11 sin privilegios de Administrador:
```powershell
powershell -ExecutionPolicy Bypass -File scripts/install_jarvis_autostart.ps1 -WithClapSentinel -NoStartNow
powershell -ExecutionPolicy Bypass -File scripts/uninstall_jarvis_autostart.ps1
```

---

## Verificación, Calidad y CI/CD

El pipeline multi-SO en [.github/workflows/ci.yml](.github/workflows/ci.yml) ejecuta:
- **`test` (Ubuntu, Python 3.11/3.12):** `compileall`, `ConstitutionValidator` (`5/5`, `0` ciclos Tarjan SCC), suites auth-first (`JARVIS_AUTH_ENABLED=true`) incluyendo Fases 12–14 y P0/P1, y suite completa con cobertura combinada (`--cov=jarvis --cov=jarvis_desktop`).
- **`windows-desktop` (Windows Server, Python 3.12):** `python -m jarvis_desktop --check --disable-clap`, DPAPI 64-bit, lockfile huérfano, ADR-030 y benchmark G19.
- **`lint`:** `ruff check codigo/ desktop/ tests/ scripts/clap_sentinel.py` en modo estricto (`F401`/`E402`/`F811` activos).
- **`frontend`:** `npm audit --audit-level=high`, `npm run lint`, `npm run typecheck`, `npm run build` en `frontend/` + `npm audit --audit-level=high` y `node --check server.js` en `scripts/whatsapp_bridge/`.
- **`docker-smoke`:** levantamiento real de los 3 contenedores, verificación de aislamiento del puerto `:8090` fuera del host, autenticación privada del puente WhatsApp, `/v1/intelligence/health`, `/v1/sync/status`, persistencia tras reinicio y backup/restore multi-DB.

Comandos locales de verificación:
```bash
python -m compileall -q codigo desktop scripts/clap_sentinel.py
python -m ruff check codigo desktop tests scripts/clap_sentinel.py
python -c "from jarvis.bootstrap.constitution_validator import ConstitutionValidator; r = ConstitutionValidator('codigo/jarvis').validate(); print(r); assert r.passed"
JARVIS_AUTH_ENABLED=true python -m pytest -q tests/test_prod_*.py tests/test_phase_c_architecture.py
JARVIS_AUTH_ENABLED=false python -m pytest -q
```

Referencias adicionales:
- [documentacion/RUNBOOK_24_7.md](documentacion/RUNBOOK_24_7.md) — Operación 24/7, seguridad, backup/restore multi-DB y respuesta ante incidentes.
- [AUDITORIA_FORENSE_JARVIS_IA.md](AUDITORIA_FORENSE_JARVIS_IA.md) — Histórico de auditorías previas.
