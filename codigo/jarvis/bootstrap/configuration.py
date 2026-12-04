"""
Carga y Gestión Inmutable de la Configuración del Sistema (SystemConfiguration).

Responsabilidades:
- Definir la configuración inmutable de runtime, seguridad, workspaces, proveedores LLM y subsistemas.

Dependencias Permitidas:
- dataclasses, os, urllib.parse y typing nativos de Python.
"""

import os
import sys
import urllib.parse
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple


_VALID_LLM_PROVIDERS = frozenset({"mock", "gemini", "ollama", "router"})


def load_dotenv_file(dotenv_path: Optional[str] = None, override: bool = False) -> Dict[str, str]:
    """Carga variables KEY=VALUE desde un archivo .env usando únicamente stdlib de Python."""
    path = dotenv_path or os.environ.get("JARVIS_DOTENV_PATH") or ".env"
    if not path or not os.path.isfile(path):
        return {}
    loaded: Dict[str, str] = {}
    with open(path, "r", encoding="utf-8") as fh:
        for raw_line in fh:
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[len("export "):].lstrip()
            if "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            if not key or any(c.isspace() for c in key):
                continue
            val = val.strip()
            if len(val) >= 2 and val[0] in ('"', "'"):
                quote = val[0]
                if val.endswith(quote):
                    val = val[1:-1]
                else:
                    end_q = val.find(quote, 1)
                    if end_q != -1:
                        val = val[1:end_q]
            else:
                hash_idx = val.find(" #")
                if hash_idx != -1:
                    val = val[:hash_idx].rstrip()
            if override or key not in os.environ:
                os.environ[key] = val
                loaded[key] = val
    return loaded


@dataclass(frozen=True)
class SystemConfiguration:
    """Configuración global inmutable de JARVIS AI."""

    environment: str = "test"
    infrastructure_mode: str = "mock"  # "mock" o "real"
    llm_provider: str = "mock"  # "mock", "gemini", "ollama", "router"
    llm_model: Optional[str] = None
    llm_fallback_provider: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    ollama_model: str = "llama3"
    ollama_host: str = "http://localhost:11434"
    max_context_tokens: int = 16000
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
    def from_env(cls, dotenv_path: Optional[str] = None) -> "SystemConfiguration":
        if dotenv_path is not None:
            load_dotenv_file(dotenv_path=dotenv_path, override=False)
        elif os.environ.get("JARVIS_DOTENV_PATH"):
            load_dotenv_file(dotenv_path=os.environ["JARVIS_DOTENV_PATH"], override=False)
        elif (
            "PYTEST_CURRENT_TEST" not in os.environ
            and "pytest" not in sys.modules
            and os.environ.get("JARVIS_SKIP_DOTENV", "").strip().lower() not in ("1", "true", "yes")
        ):
            load_dotenv_file(dotenv_path=".env", override=False)

        env = os.environ.get("JARVIS_ENV", "test")
        infra_mode = os.environ.get("JARVIS_INFRA_MODE", "mock")
        llm_prov = os.environ.get("JARVIS_LLM_PROVIDER", "mock").strip().lower()
        llm_model = os.environ.get("JARVIS_LLM_MODEL") or None
        fallback_prov = (
            os.environ.get("JARVIS_LLM_FALLBACK_PROVIDER")
            or os.environ.get("JARVIS_FALLBACK_PROVIDER")
            or ""
        ).strip().lower()
        gemini_model = os.environ.get("JARVIS_GEMINI_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"
        ollama_model = os.environ.get("JARVIS_OLLAMA_MODEL", "llama3").strip() or "llama3"
        ollama_host = (
            os.environ.get("OLLAMA_BASE_URL")
            or os.environ.get("OLLAMA_HOST")
            or os.environ.get("JARVIS_OLLAMA_HOST")
            or "http://localhost:11434"
        ).strip()
        max_ctx_raw = os.environ.get("JARVIS_MAX_CONTEXT_TOKENS", "16000").strip()
        max_ctx = int(max_ctx_raw) if max_ctx_raw.isdigit() else 16000
        raw_fallbacks = os.environ.get("JARVIS_LLM_FALLBACK_PROVIDERS", "")
        fallbacks = tuple(p.strip().lower() for p in raw_fallbacks.split(",") if p.strip())
        if not fallbacks and fallback_prov:
            fallbacks = (fallback_prov,)
        db_path = os.environ.get("JARVIS_DB_PATH", "jarvis_events.db")
        vector_db_path = os.environ.get("JARVIS_VECTOR_DB_PATH", "jarvis_vectors.db")
        telemetry_db_path = os.environ.get("JARVIS_TELEMETRY_DB_PATH", "jarvis_telemetry.db")

        return cls(
            environment=env,
            infrastructure_mode=infra_mode,
            llm_provider=llm_prov,
            llm_model=llm_model,
            llm_fallback_provider=fallback_prov,
            gemini_model=gemini_model,
            ollama_model=ollama_model,
            ollama_host=ollama_host,
            max_context_tokens=max_ctx,
            llm_fallback_providers=fallbacks,
            db_path=db_path,
            vector_db_path=vector_db_path,
            telemetry_db_path=telemetry_db_path,
        )

    @staticmethod
    def _validate_http_url(url_value: str, env_name: str) -> None:
        parsed = urllib.parse.urlparse(url_value or "")
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"{env_name} invalido: '{url_value}'. Debe usar esquema http o https.")

    def validate_production_readiness(self) -> None:
        """Verifica que en modo real/producción, el proveedor (Gemini/Ollama/Router) y credenciales sean válidos."""
        if self.infrastructure_mode == "real":
            if self.llm_provider in ("openai", "anthropic"):
                raise ValueError(
                    f"Proveedor '{self.llm_provider}' retirado de JARVIS IA. "
                    f"Proveedores activos soportados: gemini, ollama, router."
                )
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
            if self.llm_provider == "gemini" and not os.environ.get("GEMINI_API_KEY"):
                raise ValueError("GEMINI_API_KEY missing for real infrastructure")
            if self.llm_provider == "ollama":
                self._validate_http_url(self.ollama_host, "OLLAMA_BASE_URL")
            if self.llm_provider == "router":
                has_gemini = bool(os.environ.get("GEMINI_API_KEY"))
                has_ollama = bool(self.ollama_host)
                if not has_gemini and not has_ollama:
                    raise ValueError("Router requiere GEMINI_API_KEY o OLLAMA_BASE_URL configurado.")
                if has_ollama:
                    self._validate_http_url(self.ollama_host, "OLLAMA_BASE_URL")
