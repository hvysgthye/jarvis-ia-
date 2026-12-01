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

from typing import Any, Callable, Dict, Optional, Type
from .configuration import SystemConfiguration
from .registry import Scope, ServiceRegistration
from .providers import SystemProviders
from jarvis.events import InMemoryEventStore, SystemEventBus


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
                    except Exception:
                        pass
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
            
        container.register_factory("SystemEventBus", lambda c: SystemEventBus(store=c.resolve("EventStore")), Scope.SINGLETON)

        # 1.5 Registrar Subsistemas de Seguridad (TASK-B1 / TASK-B2)
        from jarvis.security import (
            AuthenticationManager,
            CredentialStore,
            IdentityProvider,
            RBACManager,
            SessionManager,
        )
        container.register_factory("CredentialStore", lambda c: CredentialStore(), Scope.SINGLETON)
        container.register_factory("IdentityProvider", lambda c: IdentityProvider(), Scope.SINGLETON)
        container.register_factory("SessionManager", lambda c: SessionManager(), Scope.SINGLETON)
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

        # 1.6 Conectar Subpaquetes de Persistencia y Caché Multi-Tenant en DI (TASK-C3)
        from jarvis.performance.cache import ToolCache
        from jarvis.persistence.snapshot import SnapshotEngine
        from jarvis.persistence.sqlite_snapshot_engine import SQLiteSnapshotEngine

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

        # 2. Registrar Subsistemas
        container.register_factory(
            "MemoryEngine",
            lambda c: SystemProviders.provide_memory_engine(
                c.resolve("SystemConfiguration"),
                c.resolve("SystemEventBus"),
            ),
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
            "AgentEngine",
            lambda c: SystemProviders.provide_agent_engine(
                c.resolve("SystemConfiguration"),
                c.resolve("SystemEventBus"),
                cognitive_engine=c.resolve("CognitiveEngine"),
                memory_engine=c.resolve("MemoryEngine"),
                tool_cache=c.resolve("ToolCache"),
            ),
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
            lambda c: SystemProviders.provide_mcp_registry(),
            Scope.SINGLETON,
        )

        # Learning Engine
        from jarvis.learning.engine import LearningEngine
        container.register_factory("LearningEngine", lambda c: LearningEngine(c.resolve("SystemEventBus"), c.resolve("MemoryEngine"), c.resolve("CognitiveEngine")), Scope.SINGLETON)

        container.register_factory("GatewayEngine", lambda c: SystemProviders.provide_gateway_engine(c.resolve("SystemConfiguration"), c.resolve("CoreEngine")), Scope.SINGLETON)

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


        
        # Start Learning Engine
        container.resolve("LearningEngine")

        return container
