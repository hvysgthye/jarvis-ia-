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
    JARVIS_DB_PATH=/app/data/jarvis.db \
    JARVIS_VECTOR_DB_PATH=/app/data/vector.db \
    JARVIS_TELEMETRY_DB_PATH=/app/data/telemetry.db \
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
