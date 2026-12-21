"""
Facade Principal (RuntimeEngine) del Subsistema de Runtime.

Responsabilidades:
- Gobernar el ciclo de vida del proceso ejecutable del sistema.
- Coordinar la inicialización, supervisión, generación de RuntimeReport y el apagado ordenado inverso.

Dependencias Permitidas:
- typing, time, uuid.
- .contracts, .health, .supervisor.
- bootstrap (DependencyContainer).
"""

import logging
import os
import sys
import time
import uuid
from typing import Any, Dict, Optional
from jarvis.bootstrap import DependencyContainer
from .contracts import HealthStatus, RuntimeReport, RuntimeState
from .health import CallableProbeHealthChecker, GenericComponentHealthChecker
from .supervisor import SystemSupervisor
from jarvis.events import SystemEvent, SystemEventBus
from jarvis.events.exceptions import EventStorageException, InvalidEventPayloadException
from jarvis.bootstrap.constitution_validator import ConstitutionValidator, ConstitutionViolationException

_logger = logging.getLogger(__name__)


class RuntimeEngine:
    """Motor central de runtime y observabilidad operacional de JARVIS AI."""

    def __init__(self, container: Optional[DependencyContainer] = None, event_bus: Optional[SystemEventBus] = None):
        self._runtime_id = f"rt_{uuid.uuid4().hex}"
        self._container = container or DependencyContainer.build_default()
        
        self._event_bus = event_bus or self._container.resolve("SystemEventBus")
        self._supervisor = SystemSupervisor()
        self._state = RuntimeState.CREATED
        self._start_time: float = 0.0
        self._started_bus: bool = False
        self._started_core: bool = False
        self._bound_gateway_tokens: list[str] = []
        self._bound_sync_ws: Optional[str] = None
        self._autonomy_daemon: Optional[Any] = None

    def _publish_event(self, event_type: str, payload: dict = None):
        if self._event_bus:
            event = SystemEvent(
                event_id=f"evt_{uuid.uuid4().hex}",
                timestamp=time.time(),
                correlation_id=self._runtime_id,
                causation_id=None,
                aggregate_id=self._runtime_id,
                aggregate_type="RuntimeEngine",
                event_type=event_type,
                payload=payload or {},
                metadata={},
                workspace_id="system"
            )
            self._event_bus.publish(event)

    @property
    def runtime_id(self) -> str:
        return self._runtime_id

    @property
    def state(self) -> RuntimeState:
        return self._state

    @property
    def container(self) -> DependencyContainer:
        return self._container

    def _resolve_optional(self, token: str) -> Any:
        try:
            return self._container.resolve(token)
        except Exception:  # noqa: BLE001
            return None

    def _bind_gateway_singletons(self) -> None:
        """Conecta en FastAPI las instancias únicas compartidas del DependencyContainer (Fase 3)."""
        from jarvis.gateway import api as gateway_api

        rag_store = self._resolve_optional("LocalRAGStore")
        if rag_store is not None and gateway_api._rag_store_override is None:
            gateway_api.register_rag_store(rag_store)
            self._bound_gateway_tokens.append("LocalRAGStore")

        igw = self._resolve_optional("IntelligenceGateway")
        if igw is not None and gateway_api._intelligence_gateway_override is None:
            gateway_api.register_intelligence_gateway(igw)
            self._bound_gateway_tokens.append("IntelligenceGateway")

        cockpit = self._resolve_optional("CockpitTelemetryService")
        if cockpit is not None and gateway_api._cockpit_service_override is None:
            gateway_api.register_cockpit_service(cockpit)
            self._bound_gateway_tokens.append("CockpitTelemetryService")

        voice_pipe = self._resolve_optional("LocalVoicePipeline")
        if voice_pipe is not None and gateway_api._voice_pipeline_override is None:
            gateway_api.register_voice_pipeline(voice_pipe)
            self._bound_gateway_tokens.append("LocalVoicePipeline")

        sync_ep = self._resolve_optional("SyncNodeEndpoint")
        if sync_ep is not None:
            ws = getattr(sync_ep, "workspace_id", "")
            if ws and ws not in gateway_api._sync_endpoints_registry:
                gateway_api.register_sync_endpoint(ws, sync_ep)
                self._bound_sync_ws = ws

    def _unbind_gateway_singletons(self) -> None:
        """Limpia únicamente las vinculaciones instaladas por este RuntimeEngine."""
        from jarvis.gateway import api as gateway_api

        for token in self._bound_gateway_tokens:
            if token == "IntelligenceGateway":
                gateway_api.register_intelligence_gateway(None)
            elif token == "LocalRAGStore":
                gateway_api.register_rag_store(None)
            elif token == "CockpitTelemetryService":
                gateway_api.register_cockpit_service(None)
            elif token == "LocalVoicePipeline":
                gateway_api.register_voice_pipeline(None)
        self._bound_gateway_tokens.clear()

        if self._bound_sync_ws:
            gateway_api.register_sync_endpoint(self._bound_sync_ws, None)
            self._bound_sync_ws = None

    def _start_autonomy_daemon(self) -> None:
        """Instancia, registra y arranca `AutonomyDaemonRunner` acoplado al `CockpitTelemetryService`."""
        cfg = self._container.config
        env_flag = os.environ.get("JARVIS_AUTONOMY_DAEMON_ENABLED", "").strip().lower()
        should_start = (
            env_flag in ("1", "true", "yes", "on")
            if env_flag
            else (cfg.infrastructure_mode == "real")
        )
        if not should_start:
            return

        from pathlib import Path
        import tempfile
        from .autonomy_daemon import AutonomyDaemonRunner

        existing = self._resolve_optional("AutonomyDaemonRunner")
        if existing is not None:
            daemon = existing
        else:
            explicit_db = os.environ.get("JARVIS_AUTONOMY_DB_PATH", "").strip()
            if explicit_db:
                autonomy_db = explicit_db
            elif (
                cfg.infrastructure_mode == "real"
                and cfg.db_path
                and cfg.db_path != ":memory:"
                and not str(cfg.db_path).startswith("file:")
                and os.path.dirname(cfg.db_path)
            ):
                autonomy_db = str(Path(cfg.db_path).parent / "autonomy.db")
            elif cfg.infrastructure_mode == "real":
                autonomy_db = str(Path("data") / "autonomy.db")
            else:
                autonomy_db = str(
                    Path(tempfile.gettempdir()) / "jarvis_runtime_ephemeral" / f"autonomy_{self._runtime_id}.db"
                )

            cockpit = self._resolve_optional("CockpitTelemetryService")
            trace_sink = cockpit.record_tool_trace if cockpit is not None else None
            ws_id = (getattr(cfg, "default_workspace_id", "default_workspace") or "default_workspace").strip()
            daemon = AutonomyDaemonRunner(
                workspace_id=ws_id,
                db_path=autonomy_db,
                owner_id=f"rt_{self._runtime_id}",
                trace_sink=trace_sink,
            )
            self._container.register_instance("AutonomyDaemonRunner", daemon)

        if daemon.state.value in ("INIT", "STOPPED"):
            daemon.bootstrap()
        self._autonomy_daemon = daemon

    def _register_deep_probes(
        self,
        event_store: Any,
        memory_engine: Any,
        model_router: Any,
        mcp_registry: Any,
    ) -> None:
        def _probe_event_store() -> Dict[str, Any]:
            if event_store is None:
                return {"status": "degraded", "reason": "EventStore not registered"}
            exists = event_store.check_correlation_exists("__health_probe__")
            return {
                "status": "healthy",
                "backend": type(event_store).__name__,
                "probe_hit": bool(exists),
            }

        def _probe_memory_engine() -> Dict[str, Any]:
            if memory_engine is None:
                return {"status": "degraded", "reason": "MemoryEngine not registered"}
            provider = getattr(memory_engine, "_provider", None)
            if provider is None:
                return {"status": "degraded", "reason": "MemoryEngine provider missing"}
            get_conn = getattr(provider, "_get_conn", None)
            if callable(get_conn):
                conn = get_conn()
                row = conn.execute("SELECT COUNT(*) FROM vector_memory").fetchone()
                return {
                    "status": "healthy",
                    "backend": type(provider).__name__,
                    "vector_count": int(row[0]) if row else 0,
                }
            retriever = getattr(memory_engine, "_retriever", None)
            if retriever is not None and callable(getattr(retriever, "retrieve", None)):
                from jarvis.memory.contracts import MemoryQuery

                res = retriever.retrieve(
                    MemoryQuery(
                        workspace_id="default_workspace",
                        query_text="__health_probe__",
                        limit=1,
                    )
                )
                return {
                    "status": "healthy",
                    "backend": type(provider).__name__,
                    "probe_hits": len(getattr(res, "items", ()) or ()),
                }
            return {"status": "healthy", "backend": type(provider).__name__}

        def _probe_model_router() -> Dict[str, Any]:
            if model_router is None:
                return {"status": "degraded", "reason": "ModelRouter not registered"}
            raw_adapters = getattr(model_router, "adapters", None)
            if isinstance(raw_adapters, (list, tuple)):
                names = [str(getattr(a, "provider_name", type(a).__name__)) for a in raw_adapters]
            elif hasattr(model_router, "provider_name"):
                names = [str(getattr(model_router, "provider_name"))]
            else:
                names = []
            return {
                "status": "healthy" if names else "degraded",
                "adapters": names,
                "adapter_count": len(names),
            }

        def _probe_mcp_registry() -> Dict[str, Any]:
            if mcp_registry is None:
                return {"status": "degraded", "reason": "MCPRegistry not registered"}
            list_srv = getattr(mcp_registry, "list_servers", None)
            list_tools = getattr(mcp_registry, "list_tools", None)
            servers = [str(s) for s in list_srv()] if callable(list_srv) else []
            tools = list(list_tools()) if callable(list_tools) else []
            return {
                "status": "healthy",
                "servers": servers,
                "server_count": len(servers),
                "tool_count": len(tools),
            }

        self._supervisor.register_checker(CallableProbeHealthChecker("EventStoreSQLite", _probe_event_store))
        self._supervisor.register_checker(CallableProbeHealthChecker("MemoryEngineStorage", _probe_memory_engine))
        self._supervisor.register_checker(CallableProbeHealthChecker("ModelRouterProbe", _probe_model_router))
        self._supervisor.register_checker(CallableProbeHealthChecker("MCPRegistryProbe", _probe_mcp_registry))

        igw = self._resolve_optional("IntelligenceGateway")
        if igw is not None:
            def _probe_igw() -> Dict[str, Any]:
                st = igw.health()
                return {
                    "status": "healthy" if st.status in ("healthy", "offline_ready", "degraded") else "degraded",
                    "gateway_status": st.status,
                    "local_valid": st.local_provider_loopback_valid,
                    "remote_configured": st.remote_provider_configured,
                }

            self._supervisor.register_checker(CallableProbeHealthChecker("IntelligenceGateway", _probe_igw))

        daemon = self._autonomy_daemon or self._resolve_optional("AutonomyDaemonRunner")
        if daemon is not None:
            def _probe_autonomy() -> Dict[str, Any]:
                return {
                    "status": "healthy" if daemon.state.value in ("RUNNING", "PAUSED") else "degraded",
                    "daemon_state": daemon.state.value,
                    "workspace_id": daemon.workspace_id,
                }

            self._supervisor.register_checker(CallableProbeHealthChecker("AutonomyDaemonRunner", _probe_autonomy))

    def bootstrap_and_start(self) -> None:
        """Proceso completo de arranque: Bootstrap -> Validator -> Containers -> Start Core & Gateway -> RUNNING."""
        from jarvis.core.lifecycle import CoreState

        self._state = RuntimeState.BOOTSTRAPPING
        if self._event_bus and not self._event_bus.is_running:
            self._event_bus.start()
            self._started_bus = True
        try:
            self._publish_event("RuntimeBootstrapping")
        except (EventStorageException, InvalidEventPayloadException) as e:
            self._state = RuntimeState.FAILED
            raise ConstitutionViolationException(f"Fallo catastrófico de infraestructura al iniciar Bootstrap: {e}") from e

        self._start_time = time.time()

        # 1. Validación Constitucional
        base_path = os.path.join(os.path.dirname(__file__), '..')
        validator = ConstitutionValidator(base_path=base_path)
        report = validator.validate()
        if not report.passed:
            self._state = RuntimeState.STOPPED
            self._publish_event("RuntimeStopped", payload={"reason": "CONSTITUTION_VIOLATION", "violations": report.violations})
            raise ConstitutionViolationException(f"El sistema ha violado {len(report.violations)} reglas constitucionales.\nDetalles: {report.violations}")

        self._state = RuntimeState.INITIALIZING
        core_engine = self._container.resolve("CoreEngine")
        gateway_engine = self._container.resolve("GatewayEngine")
        memory_engine = self._container.resolve("MemoryEngine")
        agent_engine = self._container.resolve("AgentEngine")
        event_store = self._resolve_optional("EventStore")
        model_router = self._resolve_optional("ModelRouter")
        mcp_registry = self._resolve_optional("MCPRegistry")

        # Unificar singletons DI en FastAPI y arrancar AutonomyDaemonRunner (Fase 3)
        self._bind_gateway_singletons()
        self._start_autonomy_daemon()

        # Registrar auditores de salud y sondas profundas I/O
        self._supervisor.register_checker(GenericComponentHealthChecker("GatewayEngine", gateway_engine))
        self._supervisor.register_checker(GenericComponentHealthChecker("CoreEngine", core_engine))
        self._supervisor.register_checker(GenericComponentHealthChecker("MemoryEngine", memory_engine))
        self._supervisor.register_checker(GenericComponentHealthChecker("AgentEngine", agent_engine))
        self._register_deep_probes(event_store, memory_engine, model_router, mcp_registry)

        # Iniciar subsistemas
        self._state = RuntimeState.READY
        try:
            self._publish_event("RuntimeReady")
        except (EventStorageException, InvalidEventPayloadException) as e:
            self._state = RuntimeState.FAILED
            raise ConstitutionViolationException(f"Fallo catastrófico de infraestructura al iniciar Ready: {e}") from e

        if core_engine.state in (CoreState.UNINITIALIZED, CoreState.SHUTDOWN):
            core_engine.start()
            self._started_core = True

        # Recuperación determinista de misiones pendientes al arranque (Fase 4)
        if (
            self._container.config.infrastructure_mode == "real"
            and os.environ.get("JARVIS_AUTO_RECOVER_ON_BOOT", "true").strip().lower() not in ("0", "false", "no")
        ):
            from jarvis.events.workspace_registry import WorkspaceRegistry

            for ws_id in WorkspaceRegistry.list_authorized(include_reserved=False):
                try:
                    core_engine.recover_state(workspace_id=ws_id)
                except Exception as rec_exc:  # noqa: BLE001
                    _logger.warning("Auto-recovery en arranque omitido para workspace '%s': %s", ws_id, rec_exc)

        self._state = RuntimeState.RUNNING
        try:
            self._publish_event("RuntimeRunning")
        except (EventStorageException, InvalidEventPayloadException) as e:
            self._state = RuntimeState.FAILED
            raise ConstitutionViolationException(f"Fallo catastrófico de infraestructura al iniciar Running: {e}") from e

        if os.environ.get("JARVIS_WATCHDOG_ENABLED", "false").strip().lower() in ("1", "true", "yes"):
            interval = float(os.environ.get("JARVIS_WATCHDOG_INTERVAL", "5.0"))
            self._supervisor.start_watchdog(interval_seconds=interval)

        if (
            "PYTEST_CURRENT_TEST" not in os.environ
            and "pytest" not in sys.modules
            and self._container.config.infrastructure_mode == "real"
        ):
            if os.environ.get("JARVIS_AUTO_BACKUP_ENABLED", "true").strip().lower() in ("1", "true", "yes"):
                backup_mgr = self._resolve_optional("BackupManager")
                if backup_mgr is not None and callable(getattr(backup_mgr, "start_periodic_backups", None)):
                    backup_interval = float(os.environ.get("JARVIS_AUTO_BACKUP_INTERVAL", "21600") or 21600)
                    backup_mgr.start_periodic_backups(backup_interval)
            proactive_flag = os.environ.get("JARVIS_PROACTIVE_MONITOR_ENABLED", "auto").strip().lower()
            if proactive_flag in ("1", "true", "yes", "auto"):
                monitor = self._resolve_optional("ProactiveOmnichannelMonitor")
                if monitor is not None and callable(getattr(monitor, "start", None)):
                    should_start = proactive_flag in ("1", "true", "yes")
                    if not should_start:
                        oauth_mgr = self._resolve_optional("GoogleOAuthManager")
                        has_google = False
                        if oauth_mgr is not None and callable(getattr(oauth_mgr, "get_status", None)):
                            try:
                                ws_id = getattr(self._container.config, "default_workspace_id", "default_workspace")
                                has_google = bool((oauth_mgr.get_status(workspace_id=ws_id) or {}).get("connected"))
                            except Exception:  # noqa: BLE001
                                has_google = False
                        has_wa = bool(os.environ.get("JARVIS_WA_BRIDGE_URL", "").strip())
                        should_start = has_google or has_wa
                    if should_start:
                        monitor.start()

    def shutdown(self) -> None:
        """Secuencia de apagado ordenado inverso: Watchdog -> Core -> Container -> EventBus -> STOPPED."""
        from jarvis.core.lifecycle import CoreState

        self._supervisor.stop_watchdog()

        if self._state == RuntimeState.STOPPED:
            return

        self._state = RuntimeState.SHUTTING_DOWN
        try:
            self._publish_event("RuntimeShuttingDown")
        except (EventStorageException, InvalidEventPayloadException):
            pass # We are shutting down anyway

        if self._autonomy_daemon is not None:
            try:
                self._autonomy_daemon.shutdown()
            except Exception as _exc:  # noqa: BLE001
                _logger.debug("AutonomyDaemonRunner.shutdown() raised during RuntimeEngine teardown: %s", _exc)
            self._autonomy_daemon = None

        self._unbind_gateway_singletons()

        try:
            core_engine = self._container.resolve("CoreEngine")
            if core_engine.state != CoreState.SHUTDOWN:
                core_engine.shutdown()
        except Exception as _exc:  # noqa: BLE001
            # Defensive: STOPPED must be reached even if CoreEngine.shutdown() fails.
            # This path executes during error recovery; silence is intentional but
            # we record the exception for observability (M3-B).
            _logger.debug("CoreEngine.shutdown() raised during RuntimeEngine teardown (non-critical): %s", _exc)

        self._state = RuntimeState.STOPPED
        try:
            self._publish_event("RuntimeStopped")
        except (EventStorageException, InvalidEventPayloadException):
            pass

        if self._started_bus and self._event_bus and self._event_bus.is_running:
            self._event_bus.stop()
            self._started_bus = False

        self._close_registered_instances()

    def _close_registered_instances(self) -> None:
        """Cierra instancias ya resueltas en el contenedor sin instanciar servicios nuevos."""
        registrations = getattr(self._container, "_registrations", None)
        if not isinstance(registrations, dict):
            return
        for token in (
            "AutonomyDaemonRunner",
            "LocalToolSandbox",
            "Logger",
            "MetricsEngine",
            "MemoryEngine",
            "EventStore",
            "SnapshotEngine",
            "ConversationStore",
            "ProactiveOmnichannelMonitor",
            "BackupManager",
            "WhatsAppChannelAdapter",
            "MCPRegistry",
        ):
            reg = registrations.get(token)
            instance = getattr(reg, "instance", None) if reg is not None else None
            if instance is None:
                continue
            for method_name in ("shutdown", "_shutdown", "close"):
                method = getattr(instance, method_name, None)
                if callable(method):
                    try:
                        method()
                    except Exception as _exc:  # noqa: BLE001
                        _logger.debug("%s.%s() raised during teardown: %s", token, method_name, _exc)
                    break

    def generate_report(self) -> RuntimeReport:
        """Genera el reporte inmutable de observabilidad operacional."""
        health_map = self._supervisor.inspect_all()
        uptime = time.time() - self._start_time if self._start_time > 0 else 0.0

        degraded = [cid for cid, ch in health_map.items() if ch.status != HealthStatus.HEALTHY]

        return RuntimeReport(
            runtime_id=self._runtime_id,
            global_status=self._state.name,
            uptime_seconds=uptime,
            active_components_count=len(health_map),
            degraded_components=degraded,
            restarts_history_count=self._supervisor.restarts_count,
            critical_errors_count=self._supervisor.critical_errors_count,
            health_map=health_map,
            timestamp=time.time()
        )

    def recover_state(self, workspace_id: str):
        """Recupera el estado de misiones pendientes a partir exclusivamente de eventos persistidos (ARB-13 Fase F)."""
        core_engine = self._container.resolve("CoreEngine")
        return core_engine.recover_state(workspace_id=workspace_id)

