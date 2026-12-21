FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/codigo \
    JARVIS_HOST=0.0.0.0 \
    JARVIS_PORT=8000 \
    JARVIS_INFRA_MODE=real \
    JARVIS_AUTH_ENABLED=true \
    JARVIS_LOG_JSON=true \
    JARVIS_WATCHDOG_ENABLED=true \
    JARVIS_DATA_DIR=/app/data \
    JARVIS_DB_PATH=/app/data/jarvis_events.db \
    JARVIS_VECTOR_DB_PATH=/app/data/jarvis_vectors.db \
    JARVIS_TELEMETRY_DB_PATH=/app/data/jarvis_telemetry.db \
    JARVIS_RAG_DB_PATH=/app/data/rag_local.db \
    JARVIS_SYNC_OUTBOX_DB_PATH=/app/data/sync_outbox.db \
    JARVIS_AUTONOMY_DB_PATH=/app/data/autonomy.db \
    JARVIS_APPROVALS_DB_PATH=/app/data/jarvis_approvals.db \
    JARVIS_NOTIFICATIONS_DB_PATH=/app/data/jarvis_notifications.db \
    JARVIS_COGNITIVE_MEMORY_DB_PATH=/app/data/jarvis_cognitive_memory.db \
    JARVIS_SECRETS_DB_PATH=/app/data/jarvis_secrets.db \
    JARVIS_SKILLS_DIR=/app/skills \
    JARVIS_MCP_CONFIG=/app/config/mcp_servers.json \
    JARVIS_MCP_ENABLED=true \
    JARVIS_AUTO_BACKUP_ENABLED=true

WORKDIR /app

COPY requirements.txt pyproject.toml ./
RUN pip install --no-cache-dir -r requirements.txt

COPY codigo ./codigo
COPY skills ./skills
COPY config ./config
RUN pip install --no-cache-dir --no-deps .

RUN groupadd --system jarvis && useradd --system --gid jarvis --home-dir /app jarvis \
    && mkdir -p /app/data/backups /app/logs \
    && chown -R jarvis:jarvis /app

USER jarvis

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3)" || exit 1

CMD ["uvicorn", "jarvis.runtime:create_runtime_api_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
