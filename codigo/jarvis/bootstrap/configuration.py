"""
Carga y Gestin Inmutable de la Configuracin del Sistema (SystemConfiguration).

Responsabilidades:
- Definir la configuracin inmutable de runtime, seguridad, workspaces y subsistemas.

Dependencias Permitidas:
- dataclasses, os y typing nativos de Python.
"""
import os
from dataclasses import dataclass, field
from typing import Any, Dict, Optional


@dataclass(frozen=True)
class SystemConfiguration:
    """Configuracin global inmutable de JARVIS AI."""
    environment: str = "test"
    infrastructure_mode: str = "mock" # "mock" or "real"
    llm_provider: str = "mock" # "mock", "openai", "anthropic"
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
        llm_prov = os.environ.get("JARVIS_LLM_PROVIDER", "mock")
        db_path = os.environ.get("JARVIS_DB_PATH", "jarvis_events.db")
        vector_db_path = os.environ.get("JARVIS_VECTOR_DB_PATH", "jarvis_vectors.db")
        telemetry_db_path = os.environ.get("JARVIS_TELEMETRY_DB_PATH", "jarvis_telemetry.db")
        
        return cls(
            environment=env,
            infrastructure_mode=infra_mode,
            llm_provider=llm_prov,
            db_path=db_path,
            vector_db_path=vector_db_path,
            telemetry_db_path=telemetry_db_path
        )

    def validate_production_readiness(self):
        """Verifica que si estamos en produccion, esten todas las keys necesarias."""
        if self.infrastructure_mode == "real":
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