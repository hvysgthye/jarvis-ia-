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

from jarvis.persistence.database_registry import CANONICAL_DB_FILENAMES, DatabaseRegistry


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
    gemini_model: str = "gemini-2.5-flash"
    ollama_model: str = "qwen3.5:9b"
    ollama_host: str = "http://localhost:11434"
    max_context_tokens: int = 16000
    llm_fallback_providers: Tuple[str, ...] = field(default_factory=tuple)
    debug_mode: bool = False
    personal_local_mode: bool = False
    default_workspace_id: str = "default_workspace"
    max_agent_steps: int = 10
    execution_timeout_seconds: float = 30.0
    memory_enabled: bool = True
    event_bus_enabled: bool = True
    data_dir: str = "data"
    db_path: str = "data/jarvis_events.db"
    vector_db_path: str = "data/jarvis_vectors.db"
    telemetry_db_path: str = "data/jarvis_telemetry.db"
    rag_db_path: str = "data/rag_local.db"
    autonomy_db_path: str = "data/autonomy.db"
    sync_outbox_db_path: str = "data/sync_outbox.db"
    approvals_db_path: str = "data/jarvis_approvals.db"
    notifications_db_path: str = "data/jarvis_notifications.db"
    cognitive_memory_db_path: str = "data/jarvis_cognitive_memory.db"
    secrets_db_path: str = "data/jarvis_secrets.db"
    allowed_folders: Tuple[str, ...] = field(default_factory=tuple)
    obsidian_vault_path: str = ""
    chrome_cdp_url: str = ""
    custom_settings: Dict[str, Any] = field(default_factory=dict)

    @property
    def database_registry(self) -> DatabaseRegistry:
        """Devuelve el DatabaseRegistry canónico alineado al directorio de datos activo."""
        anchor_dir = (self.data_dir or "data").strip() or "data"
        if (
            anchor_dir == "data"
            and self.db_path
            and self.db_path != ":memory:"
            and not str(self.db_path).startswith("file:")
        ):
            parent = os.path.dirname(self.db_path)
            if parent and os.path.normpath(parent) != "data":
                anchor_dir = parent

        field_map = {
            "events": self.db_path,
            "vector": self.vector_db_path,
            "telemetry": self.telemetry_db_path,
            "rag": self.rag_db_path,
            "sync_outbox": self.sync_outbox_db_path,
            "autonomy": self.autonomy_db_path,
            "approvals": self.approvals_db_path,
            "notifications": self.notifications_db_path,
            "cognitive_memory": self.cognitive_memory_db_path,
            "secrets": self.secrets_db_path,
        }
        overrides: Dict[str, Optional[str]] = {}
        for name, val in field_map.items():
            default_rel = f"data/{CANONICAL_DB_FILENAMES[name]}"
            if val and (val != default_rel or anchor_dir == "data"):
                overrides[name] = val
        return DatabaseRegistry.from_data_dir(data_dir=anchor_dir, overrides=overrides)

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
        raw_llm_prov = os.environ.get("JARVIS_LLM_PROVIDER", "").strip().lower()
        if raw_llm_prov:
            llm_prov = raw_llm_prov
        else:
            llm_prov = "router" if infra_mode.strip().lower() == "real" else "mock"
        llm_model = os.environ.get("JARVIS_LLM_MODEL") or None
        fallback_prov = (
            os.environ.get("JARVIS_LLM_FALLBACK_PROVIDER")
            or os.environ.get("JARVIS_FALLBACK_PROVIDER")
            or ""
        ).strip().lower()
        gemini_model = os.environ.get("JARVIS_GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash"
        ollama_model = os.environ.get("JARVIS_OLLAMA_MODEL", "qwen3.5:9b").strip() or "qwen3.5:9b"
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
        db_registry = DatabaseRegistry.from_env(default_data_dir="data")
        data_dir = db_registry.data_dir
        db_path = db_registry.events
        vector_db_path = db_registry.vector
        telemetry_db_path = db_registry.telemetry
        rag_db_path = db_registry.rag
        autonomy_db_path = db_registry.autonomy
        sync_outbox_db_path = db_registry.sync_outbox
        approvals_db_path = db_registry.approvals
        notifications_db_path = db_registry.notifications
        cognitive_memory_db_path = db_registry.cognitive_memory
        secrets_db_path = db_registry.secrets

        env_norm = (env or "").strip().lower()
        host_norm = os.environ.get("JARVIS_HOST", "127.0.0.1").strip().lower()
        raw_personal = os.environ.get("JARVIS_PERSONAL_LOCAL_MODE", "").strip().lower()
        if env_norm == "production":
            personal_local_mode = False
        elif raw_personal in ("true", "1", "yes", "on"):
            personal_local_mode = True
        elif raw_personal in ("false", "0", "no", "off"):
            personal_local_mode = False
        else:
            personal_local_mode = (
                env_norm == "development" and host_norm in ("127.0.0.1", "::1", "localhost")
            )

        raw_allowed = os.environ.get("JARVIS_ALLOWED_FOLDERS", "").strip()
        if raw_allowed:
            sep = ";" if ";" in raw_allowed else ("|" if "|" in raw_allowed else ",")
            allowed_folders = tuple(p.strip() for p in raw_allowed.split(sep) if p.strip())
        else:
            user_home = os.path.expanduser("~")
            allowed_folders = (
                os.path.join(user_home, "Desktop"),
                os.path.join(user_home, "Documents"),
                os.path.join(user_home, "Downloads"),
                r"C:\JARVIS",
            )

        obsidian_vault_path = os.environ.get("JARVIS_OBSIDIAN_VAULT_PATH", "").strip()
        chrome_cdp_url = os.environ.get("JARVIS_CHROME_CDP_URL", "").strip()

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
            personal_local_mode=personal_local_mode,
            data_dir=data_dir,
            db_path=db_path,
            vector_db_path=vector_db_path,
            telemetry_db_path=telemetry_db_path,
            rag_db_path=rag_db_path,
            autonomy_db_path=autonomy_db_path,
            sync_outbox_db_path=sync_outbox_db_path,
            approvals_db_path=approvals_db_path,
            notifications_db_path=notifications_db_path,
            cognitive_memory_db_path=cognitive_memory_db_path,
            secrets_db_path=secrets_db_path,
            allowed_folders=allowed_folders,
            obsidian_vault_path=obsidian_vault_path,
            chrome_cdp_url=chrome_cdp_url,
        )

    @staticmethod
    def _validate_http_url(url_value: str, env_name: str) -> None:
        parsed = urllib.parse.urlparse(url_value or "")
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"{env_name} invalido: '{url_value}'. Debe usar esquema http o https.")

    def validate_production_readiness(self) -> None:
        """Verifica que en modo real/producción, proveedor LLM, seguridad, bóveda y credenciales sean válidos (fail-closed)."""
        is_production = (self.environment or "").strip().lower() == "production"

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
            if is_production and self.llm_provider == "mock":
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

        if is_production:
            # 1. Autenticación HTTP/WS obligatoria en producción (jamás permitir disable silencioso)
            raw_auth = os.environ.get("JARVIS_AUTH_ENABLED", "true").strip().lower()
            if raw_auth in ("false", "0", "no", "off"):
                raise ValueError(
                    "Configuracion insegura en production: JARVIS_AUTH_ENABLED debe ser 'true' (fail-closed)."
                )

            # 2. Clave maestra externa obligatoria fuera del directorio de datos (/app/data)
            master_key = os.environ.get("JARVIS_SECRET_MASTER_KEY", "").strip()
            if not master_key or len(master_key) < 16:
                raise ValueError(
                    "JARVIS_SECRET_MASTER_KEY es obligatorio en production (>= 16 caracteres) y debe proveerse externamente."
                )
            key_file_env = os.environ.get("JARVIS_SECRET_MASTER_KEY_FILE", "").strip()
            if key_file_env:
                norm_key_file = os.path.normcase(os.path.abspath(key_file_env))
                data_dirs = [os.path.normcase(os.path.abspath("/app/data"))]
                if self.db_path and self.db_path != ":memory:" and not str(self.db_path).startswith("file:"):
                    db_dir = os.path.dirname(os.path.abspath(self.db_path))
                    if db_dir:
                        data_dirs.append(os.path.normcase(db_dir))
                for d_dir in data_dirs:
                    try:
                        common = os.path.commonpath([d_dir, norm_key_file])
                    except ValueError:
                        continue
                    if common == d_dir:
                        raise ValueError(
                            "JARVIS_SECRET_MASTER_KEY_FILE no puede residir dentro del volumen de datos (/app/data)."
                        )

            # 3. Al menos una credencial administrativa fuerte configurada (evitar lockout silencioso)
            api_token = os.environ.get("JARVIS_API_TOKEN", "").strip()
            has_valid_token = (
                bool(api_token)
                and api_token != "change-me-strong-bootstrap-token"
                and len(api_token) >= 16
            )
            admin_user = os.environ.get("JARVIS_ADMIN_USERNAME", "").strip()
            admin_pass = os.environ.get("JARVIS_ADMIN_PASSWORD", "")
            if admin_user and admin_pass and len(admin_pass) < 12:
                raise ValueError(
                    "JARVIS_ADMIN_PASSWORD en production debe tener al menos 12 caracteres."
                )
            has_valid_admin = bool(admin_user and len(admin_pass) >= 12)
            if not has_valid_token and not has_valid_admin:
                raise ValueError(
                    "Configuracion incompleta en production: define JARVIS_API_TOKEN (>= 16 chars) "
                    "o JARVIS_ADMIN_USERNAME + JARVIS_ADMIN_PASSWORD (>= 12 chars)."
                )
