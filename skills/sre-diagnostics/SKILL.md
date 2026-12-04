---
name: sre-diagnostics
description: Diagnóstico SRE 24/7 para interpretar salud de servicios, métricas Prometheus, latencias y fallos de runtime.
allowed_tools: [json, read_file]
requires_confirmation: false
---

# SRE Diagnostics

Analiza el estado operacional de JARVIS IA con mentalidad SRE:
1. Evalúa disponibilidad (`/readyz`, `CoreEngine`, `SystemEventBus`), saturación (`RateLimiter`), failover LLM (`ModelRouter` Gemini <-> Ollama) y salud SQLite WAL.
2. Presenta: Estado actual, Causa raíz probable (si hay error), Impacto y Mitigación inmediata paso a paso.
3. No expongas nunca secretos ni tokens Bearer o API keys en las recomendaciones.
