"""
Pruebas de Integración Enterprise de la Fase III de JARVIS AI.
Verifica la unificación de Seguridad, Observabilidad, Plugins, Persistencia, Resiliencia y Performance.
"""

import sys
import unittest
import time
from pathlib import Path

# Añadir directorio 'codigo' al path
codigo_path = Path(__file__).resolve().parent.parent / "codigo"
if str(codigo_path) not in sys.path:
    sys.path.insert(0, str(codigo_path))

from jarvis.runtime import RuntimeEngine, RuntimeState
from jarvis.security import (
    AuthenticationManager,
    CredentialStore,
    EventSigner,
    IdentityProvider,
    RBACManager,
    Role,
    SessionManager,
    UserIdentity,
)
from jarvis.observability import (
    AlertManager,
    DistributedTracing,
    EnterpriseLogger,
    MetricsEngine,
)
from jarvis.plugins import PluginLoader, PluginManifest, PluginMetadata, PluginRegistry, PluginSignature
from jarvis.persistence import BackupManager, MissionPersistenceManager, SnapshotEngine
from jarvis.resilience import CircuitBreaker, RateLimiter, RetryEngine
from jarvis.performance import MissionScheduler, ToolCache


class TestPhase3EnterpriseIntegration(unittest.TestCase):

    def setUp(self):
        self.runtime = RuntimeEngine()
        self.runtime.bootstrap_and_start()

    def tearDown(self):
        if self.runtime.state != RuntimeState.STOPPED:
            self.runtime.shutdown()

    def test_01_enterprise_platform_full_stack_integration(self):
        """Verifica la orquestación simultánea de los 6 Programas de Ingeniería Enterprise."""
        # 1. Seguridad (RBAC & Event Signing)
        rbac = RBACManager()
        admin = UserIdentity(user_id="u_admin", username="admin", role=Role.ADMIN)
        self.assertTrue(rbac.has_permission(admin, "execute"))

        sec_event = EventSigner.sign_event("MissionStarted", "u_admin", "ws_enterprise", {"mission_id": "m_ent_001"})
        self.assertTrue(EventSigner.verify_event(sec_event))

        # 2. Observabilidad & Trazabilidad
        trace_ctx = DistributedTracing.create_trace_context(correlation_id=sec_event.event_id)
        logger = EnterpriseLogger()
        logger.info("Iniciando Misión Enterprise en Runtime", trace_ctx)
        
        metrics = MetricsEngine()
        metrics.record_metric("mission_execution_time", 45.0, unit="ms", tags={"trace_id": trace_ctx.trace_id})
        self.assertEqual(len(metrics.get_all_metrics()), 1)

        # 3. Plugins
        plugin_reg = PluginRegistry()
        plugin_loader = PluginLoader(plugin_reg)
        manifest = PluginManifest(
            metadata=PluginMetadata("p_ent", "Enterprise Plugin", "1.0.0", "Core Team"),
            signature=PluginSignature("p_ent", "1.0.0", "sig_hash", "Core Team"),
            permissions=["read"]
        )
        self.assertTrue(plugin_loader.load_plugin(manifest))

        # 4. Persistencia & Snapshots
        snap_engine = SnapshotEngine()
        snapshot = snap_engine.create_snapshot(self.runtime.runtime_id, self.runtime.state.name, {"active_plugins": 1})
        self.assertTrue(snapshot.snapshot_id.startswith("snap_"))

        # 5. Resiliencia
        cb = CircuitBreaker()
        self.assertEqual(cb.state.name, "CLOSED")

        # 6. Performance & Caching
        cache = ToolCache()
        cache.put("key_opt", "Valor Optimizado")
        self.assertEqual(cache.get("key_opt"), "Valor Optimizado")

    def test_02_runtime_report_with_enterprise_subsystems(self):
        """Verifica que el RuntimeReport refleje la salud de la plataforma Enterprise."""
        report = self.runtime.generate_report()
        self.assertEqual(report.global_status, "RUNNING")
        self.assertEqual(len(report.degraded_components), 0)

    def test_03_resilience_and_observability_integration(self):
        """Verifica la integración entre alertas de resiliencia y métricas de observabilidad."""
        alert_mgr = AlertManager()
        metrics = MetricsEngine()
        cb = CircuitBreaker()

        metrics.record_metric("circuit_breaker_state", 1.0, unit="state")
        alert = alert_mgr.raise_alert("WARNING", "CircuitBreaker", "Estado en observación")

        self.assertEqual(alert.severity, "WARNING")
        self.assertEqual(len(metrics.get_all_metrics()), 1)

    def test_04_persistence_and_security_audit_integration(self):
        """Verifica la persistencia de eventos de seguridad firmados."""
        mission_pers = MissionPersistenceManager()
        sec_event = EventSigner.sign_event("SecurityCheck", "u_admin", "ws_sec", {"passed": True})

        mission_pers.save_mission_report("m_sec_01", {"security_event": sec_event.event_id})
        report = mission_pers.get_mission_report("m_sec_01")
        self.assertEqual(report["security_event"], sec_event.event_id)


if __name__ == "__main__":
    unittest.main()
