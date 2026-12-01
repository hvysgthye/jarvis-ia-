"""
Carga y Gestión Inmutable de la Configuración del Sistema (SystemConfiguration).

Responsabilidades:
- Definir la configuración inmutable de runtime, seguridad, workspaces, proveedores LLM y subsistemas.

Dependencias Permitidas:
- dataclasses, os y typing nativos de Python.
"""

import os
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple


_VALID_LLM_PROVIDERS = frozenset({"mock", "openai", "anthropic", "ollama"})


@dataclass(frozen=True)
class SystemConfiguration:
    """Configuración global inmutable de JARVIS AI."""

    environment: str = "test"
    infrastructure_mode: str = "mock"  # "mock" or "real"
    llm_provider: str = "mock"  # "mock", "openai", "anthropic", "ollama"
    llm_model: Optional[str] = None
    ollama_host: str = "http://localhost:11434"
    llm_fallback_providers: Tuple[str, ...] = field(default_factory=tuple)
    debug_mode: bool = False
    default_workspace_id: str = "default_workspace"
    max_agent_steps: int = 10
    execution_timeout_seconds: float = 30.0
    memory_enabled: bool = True
    event_bus_enabled: bool = True
    db_path: str = "sqlite.db"
    vector_db_path: str = "vector.db"
    telemetry_db_path: str = "telemetry.db"
    custom_settings: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def default(cls) -> "SystemConfiguration":
        return cls()

    @classmethod
    def from_env(cls) -> "SystemConfiguration":
        env = os.environ.get("JARVIS_ENV", "test")
        infra_mode = os.environ.get("JARVIS_INFRA_MODE", "mock")
        llm_prov = os.environ.get("JARVIS_LLM_PROVIDER", "mock").strip().lower()
        llm_model = os.environ.get("JARVIS_LLM_MODEL") or None
        ollama_host = os.environ.get("JARVIS_OLLAMA_HOST", "http://localhost:11434").strip()
        raw_fallbacks = os.environ.get("JARVIS_LLM_FALLBACK_PROVIDERS", "")
        fallbacks = tuple(p.strip().lower() for p in raw_fallbacks.split(",") if p.strip())
        db_path = os.environ.get("JARVIS_DB_PATH", "jarvis_events.db")
        vector_db_path = os.environ.get("JARVIS_VECTOR_DB_PATH", "jarvis_vectors.db")
        telemetry_db_path = os.environ.get("JARVIS_TELEMETRY_DB_PATH", "jarvis_telemetry.db")

        return cls(
            environment=env,
            infrastructure_mode=infra_mode,
            llm_provider=llm_prov,
            llm_model=llm_model,
            ollama_host=ollama_host,
            llm_fallback_providers=fallbacks,
            db_path=db_path,
            vector_db_path=vector_db_path,
            telemetry_db_path=telemetry_db_path,
        )

    def validate_production_readiness(self):
        """Verifica que si estamos en modo real/producción, el proveedor y credenciales sean válidos."""
        if self.infrastructure_mode == "real":
            if self.llm_provider not in _VALID_LLM_PROVIDERS:
                raise ValueError(
                    f"Proveedor LLM no soportado en modo real: '{self.llm_provider}'. "
                    f"Válidos: {sorted(_VALID_LLM_PROVIDERS)}"
                )
            if self.environment == "production" and self.llm_provider == "mock":
                raise ValueError(
                    "Configuracion inconsistente: JARVIS_INFRA_MODE=real en ambiente 'production' "
                    "no es compatible con JARVIS_LLM_PROVIDER=mock. "
                    "Use JARVIS_INFRA_MODE=mock para pruebas locales."
                )
            if self.llm_provider == "openai" and not os.environ.get("OPENAI_API_KEY"):
                raise ValueError("OPENAI_API_KEY missing for real infrastructure")
            if self.llm_provider == "anthropic" and not os.environ.get("ANTHROPIC_API_KEY"):
                raise ValueError("ANTHROPIC_API_KEY missing for real infrastructure")
            if self.llm_provider == "ollama" and not self.ollama_host:
                raise ValueError("JARVIS_OLLAMA_HOST missing for ollama provider")
