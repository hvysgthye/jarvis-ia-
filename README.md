# JARVIS IA — Cognitive Autonomous System

Plataforma cognitiva autónoma multi-tenant *event-driven* con arquitectura hexagonal estricta (DAG acíclico entre subpaquetes, contratos inmutables validados por AST), soporte exclusivo de IA para **Google Gemini API** y **Ollama local** con failover automático (`ModelRouter` + `CircuitBreaker`), flujo humano **ADR-002**, **Skills declarativas (`SKILL.md`)**, **cliente MCP**, memoria híbrida **FTS5 BM25 + Vector RRF (ARB-19)**, CLI oficial y consola web en **Next.js / React TypeScript**.

---

## Arquitectura Principal

- **Gateway HTTP + WebSocket (`codigo/jarvis/gateway/`)**: FastAPI + Uvicorn con autenticación Bearer/RBAC fail-closed (`JARVIS_AUTH_ENABLED=true`), aislamiento estricto por `X-Workspace-ID`, rate limiting por workspace, streaming en tiempo real (`/api/v1/ws/missions/{id}`), endpoints ADR-002 (`/api/v1/missions/{id}/confirm`), historial (`/api/v1/missions`), estado (`/api/v1/system/status`) y sondas SRE (`/healthz`, `/readyz`, `/metrics`).
- **Core & Orquestación (`codigo/jarvis/core/`)**: Enrutamiento cognitivo de intenciones, ejecución concurrente por misión sin bloqueos globales, flujo `AWAITING_CONFIRMATION` (ADR-002) y recuperación de estado persistida.
- **Proveedores IA (`codigo/jarvis/adapters/`)**: `GeminiAdapter` (Google Gemini API `/v1beta/models/...:generateContent` + tools + streaming SSE), `OllamaAdapter` (Ollama `/api/chat` + tools + streaming NDJSON) y `ModelRouter` con failover, recorte de contexto y telemetría de tokens/coste por workspace.
- **Agentes, Swarm, Skills & MCP (`codigo/jarvis/agents/`, `skills/`, `mcp/`)**: Bucle ReAct acotado en agentes especializados, `SwarmOrchestrator` orientado a eventos, cargador declarativo de `SKILL.md` (`SkillExecutionCapability`) y cliente MCP sobre `StdioMCPTransport` y `StreamableHTTPMCPTransport`.
- **Memoria Híbrida & Sesiones (`codigo/jarvis/memory/`)**: Persistencia WAL SQLite (`EventStore`, `PersistentVectorMemoryProvider` + tabla `FTS5`, `ConversationStore` multi-turno) con embeddings Gemini / Ollama / Determinista.
- **Observabilidad, Respaldo & Watchdog (`observability/`, `persistence/`, `runtime/`)**: Redacción automática de secretos en logs, logs JSON opcionales (`JARVIS_LOG_JSON=true`), métricas Prometheus, respaldo online SQLite (`PRAGMA wal_checkpoint` + `sqlite3.Connection.backup()` + `PRAGMA integrity_check`) y `SystemSupervisor` con watchdog periódico.

---

## Requisitos e Instalación Local

```bash
python -m pip install -e ".[dev]"
# Opcional: copiar variables base
cp .env.example .env
```

Configurar en `.env` o variables de entorno:
- `GEMINI_API_KEY`: Clave API para Google Gemini (`JARVIS_LLM_PROVIDER=gemini` o `router`).
- `OLLAMA_HOST`: URL local de Ollama (por defecto `http://127.0.0.1:11434`, `JARVIS_LLM_FALLBACK_PROVIDER=ollama`).
- `JARVIS_AUTH_ENABLED=true` (producción) o `false` (solo laboratorio/tests locales).

---

## Uso del CLI Oficial (`jarvis` / `python -m jarvis`)

```bash
# 1. Verificación de salud del runtime
python -m jarvis health --json

# 2. Ejecutar una misión única
python -m jarvis mission --workspace default_workspace --intent "Resume los eventos recientes" --json

# 3. Sesión conversacional multi-turno
python -m jarvis chat --workspace default_workspace --session-id demo_1

# 4. Iniciar API Gateway + WebSockets
python -m jarvis serve --host 127.0.0.1 --port 8000

# 5. Crear y verificar respaldo SQLite en caliente
python -m jarvis backup --db-path data/jarvis.db --out-dir data/backups --max-backups 7
```

---

## Consola Web Separada (`frontend/` — Next.js + React + TypeScript)

```bash
cd frontend
npm install
npm run typecheck
npm run build
npm run dev
```

Abrir `http://localhost:3000`, configurar `API Gateway URL`, `X-Workspace-ID` y (si aplica) `Bearer Token`, despachar misiones con `Session ID`, observar eventos WebSocket en vivo y aprobar/rechazar acciones sensibles **ADR-002** directamente desde la interfaz.

---

## Despliegue 24/7 con Docker Compose

```bash
cp .env.example .env
# Añadir GEMINI_API_KEY en .env (o activar perfil local-llm para Ollama)
docker compose up --build -d
# Con Ollama local incluido:
docker compose --profile local-llm up --build -d
```

Ver guía operacional completa en [RUNBOOK_24_7.md](file:///C:/Users/susig/.gemini/antigravity/worktrees/JARVIS%20IA/jarvis_forensic_audit/documentacion/RUNBOOK_24_7.md).

---

## Pruebas y Validación Arquitectónica

```bash
# Verificación de compilación, invariantes constitucionales (5/5) y DAG (0 ciclos)
python -m compileall -q codigo tests
python -m pytest tests/test_phase_c_architecture.py tests/test_constitution_validator.py -q

# Suite de seguridad fail-closed (AUTH=true)
JARVIS_AUTH_ENABLED=true python -m pytest tests/test_security.py tests/test_security_integration.py -q

# Suite completa + cobertura mínima >= 85%
JARVIS_AUTH_ENABLED=false python -m pytest tests/ --ignore=tests/test_security_integration.py --cov=jarvis --cov-fail-under=85 -q
```
