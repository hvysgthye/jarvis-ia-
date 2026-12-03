# JARVIS IA — Cognitive Autonomous System

Plataforma cognitiva autónoma multi-tenant *event-driven* con arquitectura hexagonal en DAG estricto (validación AST de invariantes y ciclos), soporte exclusivo de IA para **Google Gemini API** y **Ollama local** con failover (`ModelRouter` + `CircuitBreaker`), confirmación humana **ADR-002**, **Skills declarativas (`SKILL.md`)**, **cliente MCP**, memoria híbrida **FTS5 BM25 + Vector RRF (ARB-19)**, CLI y consola web separada en **Next.js / React TypeScript**.

---

## Estado y Alcance Verificado

- **Estado:** **PREPRODUCCIÓN (`87.57 / 100`)** — Ver detalle completo por dimensión en [AUDITORIA_FORENSE_JARVIS_IA.md](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/jarvis_forensic_audit/AUDITORIA_FORENSE_JARVIS_IA.md#L1145-L1199).
- **Verificado localmente con pruebas automáticas:** Suite completa (`426 passed in 105.35s`, `88.50%` cobertura sobre `8,558` sentencias), seguridad/auth fail-closed + E2E Gemini/`.env` (`JARVIS_AUTH_ENABLED=true`, `30 passed in 13.33s`), rendimiento + DAG (`14 passed in 3.40s`, `0` ciclos), arranque real `create_runtime_api_app()` con carga automática de `.env` y directorios SQLite anidados, rotación/revocación/logout de tokens SQLite, tarjeta **"Respuesta de JARVIS"**, login y gestión de workspaces en UI Next.js (`tsc --noEmit` + `next build` standalone `exit 0`), respaldos SQLite WAL y `0` residuales `.db*`.
- **Pendiente fuera de este entorno:** Construcción/ejecución real de `Dockerfile` y `docker-compose.yml` (Docker Engine no instalado en este host Windows) y pruebas continuas en vivo contra APIs externas Gemini/Ollama (validadas mediante `httpx.MockTransport` con `responseMimeType: application/json` y `format: json`).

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

# API FastAPI + WebSockets (RuntimeEngine + from_env) y respaldos SQLite
python -m jarvis serve --host 127.0.0.1 --port 8000
python -m jarvis backup --db-path data/jarvis.db --out-dir data/backups --max-backups 7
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

Abrir `http://localhost:3000`, introducir `API Gateway URL`, `X-Workspace-ID` y el `Bearer Token` obtenido vía `jarvis token create`, `JARVIS_API_TOKEN` o `POST /api/v1/auth/login`.

---

## Docker Compose (Requiere Host con Docker Engine)

```bash
cp .env.example .env
docker compose up --build -d
# Con Ollama local incluido:
docker compose --profile local-llm up --build -d
```

Ver detalles operacionales y endpoints en [RUNBOOK_24_7.md](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/jarvis_forensic_audit/documentacion/RUNBOOK_24_7.md).

---

## Pruebas y Validación Arquitectónica

```bash
python -m compileall -q codigo tests
python -m pytest tests/test_performance.py tests/test_phase_c_architecture.py tests/test_constitution_validator.py -q
JARVIS_AUTH_ENABLED=true python -m pytest tests/test_phase_b_security.py tests/test_phase_i_j_sre_cli.py -q
JARVIS_AUTH_ENABLED=false python -m pytest --cov=jarvis --cov-fail-under=85 -q
```
