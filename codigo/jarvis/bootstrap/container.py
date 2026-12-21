"""
Contenedor IoC y de Inyección de Dependencias (DependencyContainer).

Responsabilidades:
- Administrar el ciclo de vida SINGLETON vs TRANSIENT.
- Resolver dependencias en orden topológico estricto y prevenir ciclos.
- Permitir overrides de proveedores para testing o reemplazo de subsistemas.

Dependencias Permitidas:
- typing y dict nativos.
- .configuration, .registry, .providers.
"""

import os
from pathlib import Path
from typing import Any, Callable, Dict, Optional
from .configuration import SystemConfiguration
from .registry import Scope, ServiceRegistration
from .providers import SystemProviders
from jarvis.events import SystemEventBus
import logging

_logger = logging.getLogger(__name__)


class DependencyContainerException(Exception):
    """Excepción para errores de resolución o configuración en el DependencyContainer."""
    pass


class DependencyContainer:
    """Contenedor de Inyección de Dependencias oficial de JARVIS AI."""

    def __init__(self, config: Optional[SystemConfiguration] = None):
        self._config = config or SystemConfiguration.default()
        self._registrations: Dict[str, ServiceRegistration] = {}
        self._resolving_stack: set = set()

    @property
    def config(self) -> SystemConfiguration:
        return self._config

    def register_factory(self, token: str, factory: Callable[..., Any], scope: Scope = Scope.SINGLETON) -> None:
        """Registra una fábrica de instanciación para un token de servicio."""
        self._registrations[token] = ServiceRegistration(
            token=token,
            factory=factory,
            scope=scope
        )

    def register_instance(self, token: str, instance: Any) -> None:
        """Registra una instancia concreta fija (SINGLETON)."""
        reg = ServiceRegistration(
            token=token,
            factory=lambda *args: instance,
            scope=Scope.SINGLETON,
            instance=instance
        )
        self._registrations[token] = reg

    def override_provider(self, token: str, factory: Callable[..., Any], scope: Scope = Scope.SINGLETON) -> None:
        """Reemplaza la especificación de un proveedor (ideal para mocks/tests)."""
        self.register_factory(token, factory, scope)

    def resolve(self, token: str) -> Any:
        """Resuelve recursivamente la instancia registrada para un token de servicio."""
        if token in self._resolving_stack:
            raise DependencyContainerException(f"Dependencia circular detectada al resolver '{token}'.")

        reg = self._registrations.get(token)
        if not reg:
            raise DependencyContainerException(f"Servicio '{token}' no registrado en el contenedor.")

        if reg.scope == Scope.SINGLETON and reg.instance is not None:
            return reg.instance

        self._resolving_stack.add(token)
        try:
            instance = reg.factory(self)
            if reg.scope == Scope.SINGLETON:
                from .registry import ServiceRegistration
                new_reg = ServiceRegistration(
                    token=reg.token,
                    factory=reg.factory,
                    scope=reg.scope,
                    instance=instance
                )
                self._registrations[token] = new_reg
            return instance
        finally:
            self._resolving_stack.remove(token)

    def shutdown_resources(self) -> None:
        """Cierra de forma ordenada todas las instancias resueltas que expongan shutdown o close."""
        seen_ids = set()
        for reg in reversed(list(self._registrations.values())):
            instance = reg.instance
            if instance is None or id(instance) in seen_ids:
                continue
            seen_ids.add(id(instance))
            for method_name in ("stop", "shutdown", "close"):
                method = getattr(instance, method_name, None)
                if callable(method):
                    try:
                        method()
                    except Exception as _exc:
                        _logger.debug("Suppressed non-fatal exception: %s", _exc)
                    break

    @classmethod
    def build_default(cls, config: Optional[SystemConfiguration] = None) -> "DependencyContainer":
        """Construye e inicializa el grafo oficial de dependencias de JARVIS AI."""
        container = cls(config=config)
        cfg = container.config

        # 1. Registrar Configuracion y Observabilidad
        container.register_instance("SystemConfiguration", cfg)
        cfg.validate_production_readiness()
        
        if cfg.infrastructure_mode == 'real':
            from jarvis.events.persistent_event_store import PersistentEventStore
            from jarvis.events.workspace_registry import WorkspaceRegistry
            from jarvis.observability.metrics import SQLiteMetricsEngine
            from jarvis.observability.logger import SQLiteLogger
            WorkspaceRegistry.configure_persistence(cfg.db_path)
            container.register_instance('EventStore', PersistentEventStore(db_path=cfg.db_path))
            container.register_instance('MetricsEngine', SQLiteMetricsEngine(db_path=getattr(cfg, "telemetry_db_path", "telemetry.db")))
            container.register_instance('Logger', SQLiteLogger(db_path=getattr(cfg, "telemetry_db_path", "telemetry.db")))
        else:
            from jarvis.events import InMemoryEventStore
            from jarvis.observability.metrics import MetricsEngine
            from jarvis.observability.logger import EnterpriseLogger
            container.register_instance('EventStore', InMemoryEventStore())
            container.register_instance('MetricsEngine', MetricsEngine())
            container.register_instance('Logger', EnterpriseLogger())
            
        from jarvis.security import (
            AuthenticationManager,
            CredentialStore,
            EncodedSecretProvider,
            EventSigner,
            FileBackedSecretProvider,
            GoogleOAuthManager,
            IdentityProvider,
            RBACManager,
            Role,
            SessionManager,
            UserIdentity,
        )
        container.register_factory(
            "SystemEventBus",
            lambda c: SystemEventBus(store=c.resolve("EventStore"), event_signer=EventSigner),
            Scope.SINGLETON,
        )

        # 1.5 Registrar Subsistemas de Seguridad (TASK-B1 / TASK-B2 + Bootstrap Auth/Workspaces)
        from jarvis.events.workspace_registry import WorkspaceRegistry
        default_ws = (cfg.default_workspace_id or "default_workspace").strip()
        if default_ws and default_ws not in ("system", "system_security") and not WorkspaceRegistry.is_authorized(default_ws):
            WorkspaceRegistry.register(default_ws)
        raw_workspaces = os.environ.get("JARVIS_AUTHORIZED_WORKSPACES", "").strip()
        for ws_item in raw_workspaces.split(","):
            ws_clean = ws_item.strip()
            if ws_clean and ws_clean not in ("system", "system_security"):
                WorkspaceRegistry.register(ws_clean)

        cred_store = CredentialStore()
        id_provider = IdentityProvider()
        session_db = cfg.db_path if (cfg.infrastructure_mode == "real" and cfg.db_path) else None
        sess_manager = SessionManager(db_path=session_db)
        sess_manager.purge_by_source("bootstrap_env")

        is_production = (cfg.environment or "").strip().lower() == "production"
        min_admin_pass_len = 12 if is_production else 8
        admin_user = os.environ.get("JARVIS_ADMIN_USERNAME", "").strip()
        admin_pass = os.environ.get("JARVIS_ADMIN_PASSWORD", "")
        if admin_user and admin_pass:
            if len(admin_pass) < min_admin_pass_len:
                if is_production:
                    raise ValueError(
                        f"JARVIS_ADMIN_PASSWORD debe tener al menos {min_admin_pass_len} caracteres en production."
                    )
            else:
                cred_store.register_user(admin_user, admin_pass)
                admin_identity = UserIdentity(
                    user_id=admin_user,
                    username=admin_user,
                    role=Role.ADMIN,
                    permissions=["read", "write", "execute", "approve", "audit", "admin", "*"],
                    metadata={"source": "admin_login", "workspaces": [default_ws]},
                )
                id_provider.register_identity(admin_identity)

        if getattr(cfg, "personal_local_mode", False) and not is_production:
            local_owner = admin_user or "hector"
            if id_provider.get_identity_by_username(local_owner) is None:
                local_identity = UserIdentity(
                    user_id=local_owner,
                    username=local_owner,
                    role=Role.ADMIN,
                    permissions=["read", "write", "execute", "approve", "audit", "admin", "*"],
                    metadata={"source": "personal_local_mode", "workspaces": [default_ws]},
                )
                id_provider.register_identity(local_identity)

        bootstrap_token = os.environ.get("JARVIS_API_TOKEN", "").strip()
        if bootstrap_token and bootstrap_token != "change-me-strong-bootstrap-token" and len(bootstrap_token) >= 16:
            bootstrap_admin = UserIdentity(
                user_id="bootstrap_admin",
                username="admin",
                role=Role.ADMIN,
                permissions=["read", "write", "execute", "approve", "audit", "admin", "*"],
                metadata={"source": "bootstrap_env"},
            )
            id_provider.register_identity(bootstrap_admin)
            sess_manager.register_token(bootstrap_token, bootstrap_admin, ttl_seconds=31536000.0)

        container.register_instance("CredentialStore", cred_store)
        container.register_instance("IdentityProvider", id_provider)
        container.register_instance("SessionManager", sess_manager)
        container.register_factory(
            "AuthenticationManager",
            lambda c: AuthenticationManager(
                c.resolve("CredentialStore"),
                c.resolve("IdentityProvider"),
                c.resolve("SessionManager"),
            ),
            Scope.SINGLETON,
        )
        container.register_factory("RBACManager", lambda c: RBACManager(), Scope.SINGLETON)

        if cfg.infrastructure_mode == "real":
            env_vault_path = os.environ.get("JARVIS_OAUTH_VAULT_PATH", "").strip()
            if env_vault_path:
                vault_path = env_vault_path
            elif (
                cfg.db_path
                and cfg.db_path != ":memory:"
                and not str(cfg.db_path).startswith("file:")
                and os.path.dirname(cfg.db_path)
            ):
                vault_path = str(Path(cfg.db_path).parent / "oauth_vault.json")
            else:
                vault_path = "data/oauth_vault.json"
            container.register_factory(
                "SecretVault",
                lambda c, _vp=vault_path: FileBackedSecretProvider(vault_path=_vp),
                Scope.SINGLETON,
            )
        else:
            container.register_factory("SecretVault", lambda c: EncodedSecretProvider(), Scope.SINGLETON)

        container.register_factory(
            "GoogleOAuthManager",
            lambda c: GoogleOAuthManager(secret_vault=c.resolve("SecretVault")),
            Scope.SINGLETON,
        )

        # 1.6 Conectar Subpaquetes de Persistencia y Caché Multi-Tenant en DI (TASK-C3)
        from jarvis.performance.cache import ToolCache
        from jarvis.persistence.backup import BackupManager
        from jarvis.persistence.snapshot import SnapshotEngine
        from jarvis.persistence.sqlite_snapshot_engine import SQLiteSnapshotEngine

        backup_retention = int(os.environ.get("JARVIS_BACKUP_RETENTION", "7") or 7)
        if cfg.infrastructure_mode == "real":
            extra_dbs = {
                "vector": cfg.vector_db_path,
                "telemetry": getattr(cfg, "telemetry_db_path", "telemetry.db"),
                "rag": SystemProviders._resolve_sqlite_sibling(cfg, "JARVIS_RAG_DB_PATH", "rag_local.db"),
                "sync_outbox": SystemProviders._resolve_sqlite_sibling(
                    cfg, "JARVIS_SYNC_OUTBOX_DB_PATH", "sync_outbox.db"
                ),
            }
            bm_vault_path = vault_path
        else:
            extra_dbs = {}
            bm_vault_path = None
        container.register_factory(
            "BackupManager",
            lambda c, _ret=backup_retention, _extra=extra_dbs, _vp=bm_vault_path: BackupManager(
                db_path=cfg.db_path if cfg.infrastructure_mode == "real" else None,
                max_backups=_ret,
                extra_db_paths=_extra,
                vault_path=_vp,
            ),
            Scope.SINGLETON,
        )

        container.register_factory("ToolCache", lambda c: ToolCache(capacity=256, ttl_seconds=60.0), Scope.SINGLETON)
        from jarvis.memory.conversation_store import ConversationStore
        container.register_factory(
            "ConversationStore",
            lambda c: ConversationStore(db_path=cfg.db_path if cfg.infrastructure_mode == "real" else None),
            Scope.SINGLETON,
        )
        if cfg.infrastructure_mode == "real":
            container.register_factory(
                "SnapshotEngine",
                lambda c: SQLiteSnapshotEngine(db_path=cfg.db_path),
                Scope.SINGLETON,
            )
        else:
            container.register_factory("SnapshotEngine", lambda c: SnapshotEngine(), Scope.SINGLETON)

        # 2. Registrar Subsistemas Unificados (Fase 3 — Cero Split-Brain DI)
        container.register_factory(
            "LocalToolSandbox",
            lambda c: SystemProviders.provide_local_tool_sandbox(c.resolve("SystemConfiguration")),
            Scope.SINGLETON,
        )
        container.register_factory(
            "CockpitTelemetryService",
            lambda c: SystemProviders.provide_cockpit_service(),
            Scope.SINGLETON,
        )
        container.register_factory(
            "LocalRAGStore",
            lambda c: SystemProviders.provide_rag_store(
                c.resolve("SystemConfiguration"),
                secret_vault=c.resolve("SecretVault"),
            ),
            Scope.SINGLETON,
        )
        container.register_factory(
            "IntelligenceGateway",
            lambda c: SystemProviders.provide_intelligence_gateway(
                c.resolve("SystemConfiguration"),
                rag_store=c.resolve("LocalRAGStore"),
            ),
            Scope.SINGLETON,
        )
        container.register_factory(
            "SyncOutbox",
            lambda c: SystemProviders.provide_sync_outbox(c.resolve("SystemConfiguration")),
            Scope.SINGLETON,
        )
        container.register_factory(
            "SyncNodeEndpoint",
            lambda c: SystemProviders.provide_sync_endpoint(
                c.resolve("SystemConfiguration"),
                outbox=c.resolve("SyncOutbox"),
            ),
            Scope.SINGLETON,
        )
        container.register_factory(
            "LocalVoicePipeline",
            lambda c: SystemProviders.provide_voice_pipeline(c.resolve("SystemConfiguration")),
            Scope.SINGLETON,
        )
        container.register_factory(
            "SwarmDirectorFactory",
            lambda c: SystemProviders.provide_swarm_director_factory(
                cockpit_service=c.resolve("CockpitTelemetryService"),
                tool_sandbox=c.resolve("LocalToolSandbox"),
                rag_store=c.resolve("LocalRAGStore"),
            ),
            Scope.SINGLETON,
        )
        container.register_factory(
            "MemoryEngine",
            lambda c: SystemProviders.provide_memory_engine(
                c.resolve("SystemConfiguration"),
                c.resolve("SystemEventBus"),
            ),
            Scope.SINGLETON,
        )
        container.register_factory(
            "IdentityContextStore",
            lambda c: SystemProviders.provide_identity_context_store(c.resolve("SystemConfiguration")),
            Scope.SINGLETON,
        )
        container.register_factory(
            "UnifiedApprovalService",
            lambda c: SystemProviders.provide_unified_approval_service(c.resolve("SystemConfiguration")),
            Scope.SINGLETON,
        )
        container.register_factory(
            "NotificationStore",
            lambda c: SystemProviders.provide_notification_store(c.resolve("SystemConfiguration")),
            Scope.SINGLETON,
        )
        container.register_factory(
            "ModelRouter",
            lambda c: SystemProviders.provide_model_router(c.resolve("SystemConfiguration")),
            Scope.SINGLETON,
        )
        container.register_factory(
            "CognitiveEngine",
            lambda c: SystemProviders.provide_cognitive_engine(
                c.resolve("SystemConfiguration"),
                adapter=c.resolve("ModelRouter"),
            ),
            Scope.SINGLETON,
        )
        container.register_factory(
            "DesktopToolRegistry",
            lambda c: SystemProviders.provide_desktop_tool_registry(c.resolve("SystemConfiguration")),
            Scope.SINGLETON,
        )
        container.register_factory(
            "AgentEngine",
            lambda c: SystemProviders.provide_agent_engine(
                c.resolve("SystemConfiguration"),
                c.resolve("SystemEventBus"),
                cognitive_engine=c.resolve("CognitiveEngine"),
                memory_engine=c.resolve("MemoryEngine"),
                tool_cache=c.resolve("ToolCache"),
                secret_vault=c.resolve("SecretVault"),
                tool_sandbox=c.resolve("LocalToolSandbox"),
                trace_sink=c.resolve("CockpitTelemetryService").record_tool_trace,
                desktop_registry=c.resolve("DesktopToolRegistry"),
            ),
            Scope.SINGLETON,
        )
        from jarvis.core.confirmation_store import PendingConfirmationStore
        container.register_factory(
            "PendingConfirmationStore",
            lambda c: PendingConfirmationStore(db_path=cfg.db_path if cfg.infrastructure_mode == "real" else None),
            Scope.SINGLETON,
        )
        container.register_factory(
            "CoreEngine",
            lambda c: SystemProviders.provide_core_engine(
                c.resolve("SystemConfiguration"),
                c.resolve("AgentEngine"),
                c.resolve("SystemEventBus"),
                c.resolve("MemoryEngine"),
                cognitive_engine=c.resolve("CognitiveEngine"),
                logger=c.resolve("Logger"),
                metrics_engine=c.resolve("MetricsEngine"),
                snapshot_engine=c.resolve("SnapshotEngine"),
                conversation_store=c.resolve("ConversationStore"),
                confirmation_store=c.resolve("PendingConfirmationStore"),
                trace_sink=c.resolve("CockpitTelemetryService").record_tool_trace,
                identity_store=c.resolve("IdentityContextStore"),
            ),
            Scope.SINGLETON,
        )
        container.register_factory(
            "HubAgentService",
            lambda c: SystemProviders.provide_hub_agent_service(
                c.resolve("SystemConfiguration"),
                llm_adapter=c.resolve("ModelRouter"),
                conversation_store=c.resolve("ConversationStore"),
                approval_service=c.resolve("UnifiedApprovalService"),
                memory_engine=c.resolve("MemoryEngine"),
                rag_store=c.resolve("LocalRAGStore"),
                agent_engine=c.resolve("AgentEngine"),
                desktop_registry=c.resolve("DesktopToolRegistry"),
                integration_registry=c.resolve("IntegrationToolRegistry"),
            ),
            Scope.SINGLETON,
        )
        container.register_factory(
            "SkillLoader",
            lambda c: SystemProviders.provide_skill_loader(
                c.resolve("SystemConfiguration"),
                c.resolve("AgentEngine"),
                cognitive_engine=c.resolve("CognitiveEngine"),
            ),
            Scope.SINGLETON,
        )
        container.register_factory(
            "MCPRegistry",
            lambda c: SystemProviders.provide_mcp_registry(
                c.resolve("SystemConfiguration"),
                c.resolve("AgentEngine"),
            ),
            Scope.SINGLETON,
        )

        # Learning Engine
        from jarvis.learning.engine import LearningEngine
        container.register_factory("LearningEngine", lambda c: LearningEngine(c.resolve("SystemEventBus"), c.resolve("MemoryEngine"), c.resolve("CognitiveEngine")), Scope.SINGLETON)

        container.register_factory("GatewayEngine", lambda c: SystemProviders.provide_gateway_engine(c.resolve("SystemConfiguration"), c.resolve("CoreEngine")), Scope.SINGLETON)

        from jarvis.gateway.proactive_monitor import ProactiveOmnichannelMonitor
        from jarvis.gateway.whatsapp_adapter import WhatsAppChannelAdapter

        container.register_factory(
            "WhatsAppChannelAdapter",
            lambda c: WhatsAppChannelAdapter(
                gateway_engine=c.resolve("GatewayEngine"),
                core_engine=c.resolve("CoreEngine"),
                whatsapp_capability=c.resolve("AgentEngine").capability_registry.resolve("WHATSAPP_CAPABILITY"),
                memory_engine=c.resolve("MemoryEngine"),
                llm_adapter=c.resolve("ModelRouter"),
                db_path=cfg.db_path if cfg.infrastructure_mode == "real" else None,
            ),
            Scope.SINGLETON,
        )
        container.register_factory(
            "IntegrationToolRegistry",
            lambda c: SystemProviders.provide_integration_tool_registry(
                c.resolve("SystemConfiguration"),
                agent_engine=c.resolve("AgentEngine"),
                whatsapp_adapter=c.resolve("WhatsAppChannelAdapter"),
                notification_store=c.resolve("NotificationStore"),
            ),
            Scope.SINGLETON,
        )
        container.register_factory(
            "ProactiveOmnichannelMonitor",
            lambda c: ProactiveOmnichannelMonitor(
                gmail_capability=c.resolve("AgentEngine").capability_registry.resolve("GMAIL_CAPABILITY"),
                gdrive_capability=c.resolve("AgentEngine").capability_registry.resolve("GDRIVE_CAPABILITY"),
                whatsapp_adapter=c.resolve("WhatsAppChannelAdapter"),
                workspace_id=c.resolve("SystemConfiguration").default_workspace_id,
                notification_store=c.resolve("NotificationStore"),
            ),
            Scope.SINGLETON,
        )

        # 3. Inicializar MemorySubscriber y CoreEngine subscriptions
        from jarvis.memory.subscriber import MemorySubscriber
        bus = container.resolve("SystemEventBus")
        
        # ARB-18: Governance Engine
        from jarvis.governance.engine import GovernanceEngine, WorkspaceBoundaryPolicy, ToolExecutionPolicy, ResourceQuotaPolicy
        gov_engine = GovernanceEngine([WorkspaceBoundaryPolicy(), ToolExecutionPolicy(forbidden_tools=["destroy_data"]), ResourceQuotaPolicy(max_steps_per_mission=30, max_swarm_rounds=15)])
        bus.set_governance_engine(gov_engine)
        
        mem_sub = MemorySubscriber(container.resolve("MemoryEngine"))
        bus.subscribe("AgentCompleted", mem_sub)
        bus.subscribe("MissionCompleted", mem_sub)
        
        core_engine = container.resolve("CoreEngine")
        bus.subscribe("MissionReceived", core_engine)


        
        # Start Learning Engine & registrar Skills / MCP
        container.resolve("LearningEngine")
        container.resolve("SkillLoader")
        container.resolve("MCPRegistry")

        return container
