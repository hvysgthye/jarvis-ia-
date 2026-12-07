# JARVIS IA — Cognitive Autonomous System

Plataforma cognitiva autónoma multi-tenant *event-driven* con arquitectura hexagonal en DAG estricto (validación AST de invariantes y ciclos), soporte exclusivo de IA para **Google Gemini API** y **Ollama local** con failover (`ModelRouter` + `CircuitBreaker`), confirmación humana **ADR-002**, **Skills declarativas (`SKILL.md`)**, **cliente MCP**, memoria híbrida **FTS5 BM25 + Vector RRF (ARB-19)**, CLI y consola web separada en **Next.js / React TypeScript**.

---

## Estado y Alcance Verificado

- **Estado:** **Fase 11 — Cierre de Producción 24/7 (8 Compuertas Certificadas Localmente)** — Ver detalle histórico por dimensión en [AUDITORIA_FORENSE_JARVIS_IA.md](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/jarvis_forensic_audit/AUDITORIA_FORENSE_JARVIS_IA.md#L1145-L1200) y **Anexo 20** al final del mismo documento.
- **Verificado localmente post-edición:**
  - **Suite completa + cobertura (`JARVIS_AUTH_ENABLED=false`):** **`439 passed in 106.22s`**, **`85.72%`** cobertura sobre **`11,145`** sentencias (umbral `>= 85%`, `0` fallos).
  - **Seguridad fail-closed, OAuth2, Omnicanal y Cierre 24/7 (`JARVIS_AUTH_ENABLED=true`, 7 suites):** **`59 passed in 21.02s`** (incluyendo persistencia SQLite WAL de política WhatsApp, cola Copiloto, bóveda OAuth, sesiones de `/api/v1/auth/login` tras rotación de `JARVIS_API_TOKEN`, respaldos/restauración y RBAC `401/403/200`).
  - **Arquitectura AST & DAG (`test_constitution_validator.py` + `test_phase_c_architecture.py`):** **`10 passed in 6.65s`** (`5/5` invariantes, `0` ciclos DAG).
  - **Lint, Sintaxis y Centinela:** `python -m compileall -q codigo tests scripts/clap_sentinel.py` (`exit 0`), `python -m ruff check codigo/ tests/ scripts/clap_sentinel.py` (**`All checks passed!`**), `python scripts/clap_sentinel.py --self-test` (`[SELF-TEST PASS]`), `ROOT_DB_COUNT=0`.
  - **Frontend Dual (`Mission Control` <-> `Stark HUD`) y Prueba en Vivo:** `tsc --noEmit` (`0` errores) + `next build` standalone (`Route /: 21.3 kB`, `First Load JS: 108 kB`, `.next/standalone/server.js = True`), verificado en navegador vivo (`http://127.0.0.1:3000`) con `Monitor 24/7`, `Salud I/O: HEALTHY` (8 sondas), `Auto-Backup: ACTIVO`, respaldo SQLite (`OK`) y persistencia verificada tras reinicio de `jarvis-api`.
- **Docker y CI/CD:** Stack de 3 servicios en [docker-compose.yml](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/jarvis_forensic_audit/docker-compose.yml) (`jarvis-api`, `jarvis-web`, `jarvis-whatsapp-bridge` + perfil opcional `local-llm` Ollama) y pipeline [ci.yml](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/jarvis_forensic_audit/.github/workflows/ci.yml) (`test`, `lint`, `frontend`, `docker-smoke`). `docker` no está instalado localmente en este host Windows, por lo que la construcción y prueba E2E de los 3 contenedores se valida en el job `docker-smoke` de GitHub Actions.

---

## Instalación y Configuración

```bash
python -m pip install -e ".[dev]"
cp .env.example .env
```

Variables principales en `.env` (todas leídas directamente por el código):
- **IA:** `GEMINI_API_KEY`, `JARVIS_GEMINI_MODEL`, `JARVIS_GEMINI_EMBEDDING_MODEL`, `OLLAMA_BASE_URL` (también `OLLAMA_HOST`), `JARVIS_OLLAMA_MODEL`, `JARVIS_OLLAMA_EMBEDDING_MODEL`, `JARVIS_LLM_PROVIDER=router`.
- **Seguridad y Bootstrap (`JARVIS_AUTH_ENABLED=true`):**
  - `JARVIS_AUTHORIZED_WORKSPACES=default_workspace`
  - `JARVIS_API_TOKEN` (mínimo 16 caracteres) y/o `JARVIS_ADMIN_USERNAME` + `JARVIS_ADMIN_PASSWORD` (`>= 8` caracteres) para `POST /api/v1/auth/login`.

---

## CLI Oficial (`python -m jarvis` / `jarvis`)

```bash
# Bootstrap de workspace y token Bearer persistido en SQLite compartida
python -m jarvis workspace add ws_demo --db-path data/jarvis.db --json
python -m jarvis token create --user ops --role OPERATOR --workspaces ws_demo --db-path data/jarvis.db --json
python -m jarvis token revoke --token <token> --db-path data/jarvis.db --json

# Estado de salud, misiones y chat
python -m jarvis health --json
python -m jarvis mission --workspace ws_demo --intent "Resume los eventos recientes" --db-path data/jarvis.db --json
python -m jarvis chat --workspace ws_demo --once "Hola turno 1" --db-path data/jarvis.db

# API FastAPI + WebSockets (RuntimeEngine + from_env) y respaldos/restauración SQLite
python -m jarvis serve --host 127.0.0.1 --port 8000
python -m jarvis backup --db-path data/jarvis.db --out-dir data/backups --max-backups 7
python -m jarvis backup --restore data/backups/<archivo>.db --db-path data/jarvis.db
python -m jarvis mcp-serve
```

---

## Consola Web Separada (`frontend/` — Next.js 14 + TypeScript)

```bash
cd frontend
npm install
npm run typecheck
npm run build
npm run dev
```

Abrir `http://localhost:3000`, introducir `API Gateway URL`, `X-Workspace-ID` y el `Bearer Token` obtenido vía `jarvis token create`, `JARVIS_API_TOKEN` o `POST /api/v1/auth/login`. Incluye selector dual **Mission Control <-> Stark HUD**, **Centro Omnicanal** (WhatsApp QR, Gmail/Drive OAuth2, **Monitor 24/7**) y **Memoria, Skills & SRE** (sondas I/O `/api/v1/system/health/deep` y respaldos SQLite WAL).

---

## Docker Compose (3 Servicios + Perfil Ollama Opcional)

```bash
cp .env.example .env
docker compose up --build -d jarvis-api jarvis-web jarvis-whatsapp-bridge
# Con Ollama local incluido:
docker compose --profile local-llm up --build -d
```

Ver detalles operacionales, variables y endpoints en [RUNBOOK_24_7.md](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/jarvis_forensic_audit/documentacion/RUNBOOK_24_7.md).

---

## Autoarranque Opcional en Windows 11 (Sin Privilegios de Administrador)

```powershell
# Crear acceso directo reversible JARVIS_IA_AutoStart.lnk en Startup del usuario
powershell -ExecutionPolicy Bypass -File scripts/install_jarvis_autostart.ps1 -WithClapSentinel -NoStartNow

# Verificar previamente sin cambios reales (-DryRun) o desinstalar por completo
powershell -ExecutionPolicy Bypass -File scripts/install_jarvis_autostart.ps1 -DryRun -WithClapSentinel
powershell -ExecutionPolicy Bypass -File scripts/uninstall_jarvis_autostart.ps1
```

---

## Pruebas, Linter y Validación Arquitectónica

```bash
python -m compileall -q codigo tests scripts/clap_sentinel.py
python -m ruff check codigo/ tests/ scripts/clap_sentinel.py
python scripts/clap_sentinel.py --self-test
python -m pytest -q tests/test_constitution_validator.py tests/test_phase_c_architecture.py
JARVIS_AUTH_ENABLED=true python -m pytest -q tests/test_security_integration.py tests/test_phase_b_security.py tests/test_phase_e_agents_mcp_skills.py tests/test_phase_i_j_sre_cli.py tests/test_omnichannel_mcp_e2e.py tests/test_console_oauth_live_integrations.py tests/test_production_24_7_closure.py
JARVIS_AUTH_ENABLED=false python -m pytest -q tests/ --ignore=tests/test_security_integration.py --cov=jarvis --cov-fail-under=85
```
