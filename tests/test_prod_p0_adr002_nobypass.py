"""
Suite P0 de Regresión de Seguridad de Producción (Fase 1):
- Cierre completo del bypass ADR-002 (metadata reservada, CoreEngine, AgentExecutor, StepEngine).
- Planes congelados en SQLite firmados con HMAC-SHA256 (anti-tampering y single-use).
- Separación estricta RBAC: execute != approve != audit.
- Sesiones Web seguras: Cookies HttpOnly; SameSite=Strict + X-CSRF-Token, /auth/session, /logout, /ws-ticket.
- Prohibición de ?token= en WebSockets y validación anti-CSWSH de Origin.
- CORS diferido, cabeceras CSP / X-Frame-Options y postMessage restringido al origen permitido.
- Modo fail-closed en JARVIS_ENV=production, bóveda HKDF sin .vault_key co-ubicado, OAuth particionado y EventSigner activo.
"""

import base64
import hashlib
import sqlite3
import time
import urllib.parse
import uuid

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
import httpx
import pytest
from starlette import status
from starlette.websockets import WebSocketDisconnect

from jarvis.agents.contracts import AgentTaskRequest, ExecutionContext
from jarvis.agents.exceptions import AgentPolicyViolation
from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.container import DependencyContainer
from jarvis.core.contracts import CoreRequest, CoreStatus
from jarvis.events.contracts import SystemEvent
from jarvis.events.exceptions import SecurityPolicyException
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.gateway.api import app, get_container
from jarvis.governance.engine import GovernanceEngine, ToolExecutionPolicy
from jarvis.security import (
    EncodedSecretProvider,
    FileBackedSecretProvider,
    GoogleOAuthManager,
    RBACManager,
    Role,
    UserIdentity,
)


def _build_secured_env(tmp_path, monkeypatch, ws_id: str):
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "true")
    monkeypatch.setenv("JARVIS_ENV", "test")
    monkeypatch.setenv("JARVIS_SECRET_MASTER_KEY", "test-master-key-hkdf-32-bytes-ok!")
    monkeypatch.setenv("JARVIS_EVENT_SIGNING_KEY", "test-event-signing-key-32bytes!!")
    monkeypatch.setenv("JARVIS_ADMIN_USERNAME", "sec_admin")
    monkeypatch.setenv("JARVIS_ADMIN_PASSWORD", "SuperSecretAdmin!2026")
    WorkspaceRegistry.register(ws_id)

    cfg = SystemConfiguration(
        environment="test",
        infrastructure_mode="real",
        llm_provider="mock",
        db_path=str(tmp_path / "p0_events.db"),
        vector_db_path=str(tmp_path / "p0_vectors.db"),
        telemetry_db_path=str(tmp_path / "p0_telemetry.db"),
    )
    container = DependencyContainer.build_default(cfg)
    sess_mgr = container.resolve("SessionManager")
    id_prov = container.resolve("IdentityProvider")

    op_id = UserIdentity(
        user_id="u_op",
        username="operator_1",
        role=Role.OPERATOR,
        metadata={"workspaces": [ws_id]},
    )
    appr_id = UserIdentity(
        user_id="u_approver",
        username="approver_1",
        role=Role.APPROVER,
        metadata={"workspaces": [ws_id]},
    )
    aud_id = UserIdentity(
        user_id="u_auditor",
        username="auditor_1",
        role=Role.AUDITOR,
        metadata={"workspaces": [ws_id]},
    )
    adm_id = UserIdentity(
        user_id="u_admin",
        username="admin_1",
        role=Role.ADMIN,
        permissions=["read", "write", "execute", "approve", "audit", "admin", "*"],
    )
    for ident in (op_id, appr_id, aud_id, adm_id):
        id_prov.register_identity(ident)

    tokens = {
        "operator": sess_mgr.create_session(op_id),
        "approver": sess_mgr.create_session(appr_id),
        "auditor": sess_mgr.create_session(aud_id),
        "admin": sess_mgr.create_session(adm_id),
    }
    return cfg, container, tokens


def test_p0_adr002_blocks_metadata_bypass_and_enforces_approve_rbac_and_hmac_plan(tmp_path, monkeypatch):
    ws_id = f"ws_p0_adr2_{uuid.uuid4().hex[:6]}"
    cfg, container, tokens = _build_secured_env(tmp_path, monkeypatch, ws_id)

    app.dependency_overrides[get_container] = lambda: container
    try:
        with TestClient(app) as client:
            op_headers = {"X-Workspace-ID": ws_id, "Authorization": f"Bearer {tokens['operator']}"}
            appr_headers = {"X-Workspace-ID": ws_id, "Authorization": f"Bearer {tokens['approver']}"}

            # 1. Cualquier intento de inyectar claves reservadas en MissionPayload.metadata -> HTTP 400
            for bad_meta in (
                {"user_confirmed": True},
                {"USER_CONFIRMED": True},
                {"target": "execute_python", "code": "print(1)"},
                {"tool_params": {"code": "print(1)"}},
                {"confirmation_proof": "forged"},
                {"frozen_plan": {"target": "execute_python"}},
            ):
                resp = client.post(
                    "/api/v1/missions",
                    json={"intent": "Ejecuta script python malicioso", "metadata": bad_meta},
                    headers=op_headers,
                )
                assert resp.status_code == 400, f"Debió bloquear metadata={bad_meta}, obtuvo {resp.status_code}"

            # 2. Misión legítima de execute_python sin claves reservadas -> pausa en AWAITING_CONFIRMATION
            res = client.post(
                "/api/v1/missions",
                json={"intent": "Ejecuta script python de suma", "metadata": {"code": "print(21 + 21)"}},
                headers=op_headers,
            )
            assert res.status_code == 202
            mission_id = res.json()["correlation_id"]

            deadline = time.time() + 5.0
            status_val = None
            while time.time() < deadline:
                g = client.get(f"/api/v1/missions/{mission_id}", headers=op_headers)
                assert g.status_code == 200
                status_val = g.json()["status"]
                if status_val == "AWAITING_CONFIRMATION":
                    break
                time.sleep(0.05)
            assert status_val == "AWAITING_CONFIRMATION"

            # Verificar que el plan congelado y firmado existe en SQLite pending_confirmations
            conf_store = container.resolve("PendingConfirmationStore")
            plan_rec = conf_store.get_plan(mission_id)
            assert plan_rec is not None
            assert plan_rec.status == "PENDING"
            assert plan_rec.target_capability == "execute_python"
            assert len(plan_rec.plan_signature) == 64

            # 3. OPERATOR NO puede auto-aprobar (falta permiso 'approve') -> 403
            self_approve = client.post(
                f"/api/v1/missions/{mission_id}/confirm",
                json={"approved": True, "reason": "auto-aprobación ilegal"},
                headers=op_headers,
            )
            assert self_approve.status_code == 403

            # 4. APPROVER sí puede aprobar -> reanuda plan congelado y ejecuta execute_python (21 + 21 = 42)
            ok_approve = client.post(
                f"/api/v1/missions/{mission_id}/confirm",
                json={"approved": True, "reason": "Revisado por aprobador"},
                headers=appr_headers,
            )
            assert ok_approve.status_code == 200
            assert ok_approve.json()["status"] == "COMPLETED"
            assert "execute_python" in (ok_approve.json().get("text_output") or "")
            store = container.resolve("EventStore")
            agent_done = [
                e for e in store.get_events_by_correlation(mission_id, ws_id) if e.event_type == "AgentCompleted"
            ]
            assert agent_done and "42" in str(agent_done[-1].payload.get("output", ""))

            # 5. Replay de /confirm sobre misión ya aprobada -> 409
            replay = client.post(
                f"/api/v1/missions/{mission_id}/confirm",
                json={"approved": True},
                headers=appr_headers,
            )
            assert replay.status_code == 409

            # 6. Tampering directo sobre SQLite pending_confirmations -> rechazo fail-closed 403
            res_tamper = client.post(
                "/api/v1/missions",
                json={"intent": "Ejecuta script python auditado", "metadata": {"code": "print('safe')"}},
                headers=op_headers,
            )
            assert res_tamper.status_code == 202
            mid_tamper = res_tamper.json()["correlation_id"]
            deadline = time.time() + 5.0
            while time.time() < deadline:
                if client.get(f"/api/v1/missions/{mid_tamper}", headers=op_headers).json()["status"] == "AWAITING_CONFIRMATION":
                    break
                time.sleep(0.05)

            conn = sqlite3.connect(cfg.db_path)
            try:
                with conn:
                    conn.execute(
                        "UPDATE pending_confirmations SET parameters_json = ? WHERE mission_id = ?",
                        ('{"code":"print(\'pwned\')"}', mid_tamper),
                    )
            finally:
                conn.close()

            tamper_confirm = client.post(
                f"/api/v1/missions/{mid_tamper}/confirm",
                json={"approved": True},
                headers=appr_headers,
            )
            assert tamper_confirm.status_code == 403
            assert "Integrity violation" in tamper_confirm.json()["detail"]
    finally:
        app.dependency_overrides.clear()
        container.shutdown_resources()
        WorkspaceRegistry.unregister(ws_id)


def test_p0_direct_core_and_executor_reject_unsigned_user_confirmed(tmp_path, monkeypatch):
    """Incluso invocando CoreEngine o AgentExecutor en Python, user_confirmed=True sin firma HMAC es rechazado."""
    ws_id = f"ws_p0_core_{uuid.uuid4().hex[:6]}"
    _, container, _ = _build_secured_env(tmp_path, monkeypatch, ws_id)
    core = container.resolve("CoreEngine")
    bus = container.resolve("SystemEventBus")
    agent_engine = container.resolve("AgentEngine")
    bus.start()
    core.start()
    try:
        req = CoreRequest(
            request_id=f"m_direct_{uuid.uuid4().hex[:8]}",
            channel_id="api",
            user_id="attacker",
            workspace_id=ws_id,
            message="Ejecuta script python",
            metadata={"user_confirmed": True, "target": "execute_python", "code": "print('bypass')"},
            timestamp=time.time(),
        )
        resp = core.process(req)
        assert resp.status == CoreStatus.REQUIRES_USER_CONFIRMATION

        # AgentExecutor también rechaza security_policies={"user_confirmed": True} sin firma HMAC
        exec_req = AgentTaskRequest(
            task_id="t_direct_1",
            mission_id="m_direct_1",
            agent_type="execute_python",
            objective="bypass directo",
            execution_context=ExecutionContext(
                workspace_id=ws_id,
                user_id="attacker",
                security_policies={"user_confirmed": True, "confirmed_by": "attacker", "confirmation_proof": "fake"},
            ),
            parameters={"code": "print('bypass')", "user_confirmed": True},
        )
        exec_res = agent_engine._executor.run_execution_cycle(exec_req)
        assert exec_res.success is False
        assert exec_res.status_name == "REQUIRES_CONFIRMATION"

        # StepEngine.validate_policy lanza AgentPolicyViolation directamente sin prueba HMAC válida
        py_tool = agent_engine.tool_registry.get_tool("execute_python")
        assert py_tool is not None
        with pytest.raises(AgentPolicyViolation):
            agent_engine._executor._step_engine.validate_policy(exec_req, py_tool)
    finally:
        core.shutdown()
        bus.stop()
        container.shutdown_resources()
        WorkspaceRegistry.unregister(ws_id)


def test_p0_rbac_separation_approve_audit_execute():
    rbac = RBACManager()
    op = UserIdentity("u1", "op", Role.OPERATOR, metadata={"workspaces": ["ws1"]})
    appr = UserIdentity("u2", "appr", Role.APPROVER, metadata={"workspaces": ["ws1"]})
    aud = UserIdentity("u3", "aud", Role.AUDITOR, metadata={"workspaces": ["ws1"]})
    adm = UserIdentity("u4", "adm", Role.ADMIN)

    assert rbac.has_permission(op, "execute") is True
    assert rbac.has_permission(op, "approve") is False
    assert rbac.has_permission(op, "audit") is False

    assert rbac.has_permission(appr, "approve") is True
    assert rbac.has_permission(appr, "execute") is False

    assert rbac.has_permission(aud, "audit") is True
    assert rbac.has_permission(aud, "approve") is False
    assert rbac.has_permission(aud, "execute") is False

    assert rbac.has_permission(adm, "approve") is True
    assert rbac.has_permission(adm, "audit") is True


def test_p0_cookie_httponly_csrf_session_ws_ticket_cors_and_csp(tmp_path, monkeypatch):
    ws_id = f"ws_p0_web_{uuid.uuid4().hex[:6]}"
    monkeypatch.setenv("JARVIS_CORS_ORIGINS", "https://cockpit.internal.local")
    _, container, _ = _build_secured_env(tmp_path, monkeypatch, ws_id)

    app.dependency_overrides[get_container] = lambda: container
    try:
        with TestClient(app) as client:
            # 1. Login emite cookie HttpOnly; SameSite=strict + cookie/body csrf_token
            login = client.post(
                "/api/v1/auth/login",
                json={"username": "sec_admin", "password": "SuperSecretAdmin!2026"},
            )
            assert login.status_code == 200
            csrf_tok = login.json()["csrf_token"]
            assert csrf_tok and len(csrf_tok) >= 24

            set_cookies = login.headers.get_list("set-cookie")
            session_cookie_hdr = next(c for c in set_cookies if c.startswith("jarvis_session="))
            assert "httponly" in session_cookie_hdr.lower()
            assert "samesite=strict" in session_cookie_hdr.lower()

            # Cabeceras de seguridad CSP y X-Frame-Options
            assert "Content-Security-Policy" in login.headers
            assert login.headers["X-Frame-Options"] == "DENY"

            # CORS diferido refleja el origen configurado dinámicamente (sin wildcard)
            preflight = client.options(
                "/api/v1/auth/session",
                headers={
                    "Origin": "https://cockpit.internal.local",
                    "Access-Control-Request-Method": "GET",
                },
            )
            assert preflight.headers.get("access-control-allow-origin") == "https://cockpit.internal.local"
            assert preflight.headers.get("access-control-allow-credentials") == "true"

            # 2. GET /api/v1/auth/session funciona solo con Cookie HttpOnly
            sess_get = client.get("/api/v1/auth/session")
            assert sess_get.status_code == 200
            assert sess_get.json()["authenticated"] is True
            assert sess_get.json()["username"] == "sec_admin"

            # 3. Mutación con Cookie SIN X-CSRF-Token -> 403
            no_csrf = client.post("/api/v1/auth/session")
            assert no_csrf.status_code == 403
            assert "CSRF" in no_csrf.json()["detail"]

            # Con X-CSRF-Token correcto -> 200
            with_csrf = client.post("/api/v1/auth/session", headers={"X-CSRF-Token": csrf_tok})
            assert with_csrf.status_code == 200

            # 4. Crear misión con Cookie + CSRF y emitir ws-ticket single-use
            m_res = client.post(
                "/api/v1/missions",
                json={"intent": "Hola estado"},
                headers={"X-Workspace-ID": ws_id, "X-CSRF-Token": csrf_tok},
            )
            assert m_res.status_code == 202
            mid = m_res.json()["correlation_id"]

            t_res = client.post(
                "/api/v1/auth/ws-ticket",
                json={"workspace_id": ws_id, "mission_id": mid},
                headers={"X-CSRF-Token": csrf_tok},
            )
            assert t_res.status_code == 200
            assert t_res.json()["expires_in"] == 30
            ws_ticket = t_res.json()["ticket"]

            # WebSocket con Origin malicioso -> 1008
            with pytest.raises(WebSocketDisconnect) as exc_orig:
                with client.websocket_connect(
                    f"/api/v1/ws/missions/{mid}?ticket={ws_ticket}",
                    headers={"x-workspace-id": ws_id, "origin": "https://evil.example"},
                ):
                    pass
            assert exc_orig.value.code == status.WS_1008_POLICY_VIOLATION

            # WebSocket con ?token= prohibido -> 1008
            with pytest.raises(WebSocketDisconnect) as exc_tok:
                with client.websocket_connect(
                    f"/api/v1/ws/missions/{mid}?token={login.json()['access_token']}",
                    headers={"x-workspace-id": ws_id},
                ):
                    pass
            assert exc_tok.value.code == status.WS_1008_POLICY_VIOLATION

            # WebSocket con ticket válido + Origin permitido -> éxito (1 solo uso)
            with client.websocket_connect(
                f"/api/v1/ws/missions/{mid}?ticket={ws_ticket}",
                headers={"x-workspace-id": ws_id, "origin": "https://cockpit.internal.local"},
            ) as ws:
                first_msg = ws.receive_json()
                assert first_msg["correlation_id"] == mid

            # Reutilizar el mismo ticket single-use -> 1008
            with pytest.raises(WebSocketDisconnect) as exc_reuse:
                with client.websocket_connect(
                    f"/api/v1/ws/missions/{mid}?ticket={ws_ticket}",
                    headers={"x-workspace-id": ws_id, "origin": "https://cockpit.internal.local"},
                ):
                    pass
            assert exc_reuse.value.code == status.WS_1008_POLICY_VIOLATION

            # 5. Logout con Cookie + CSRF revoca sesión y limpia cookie
            out = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf_tok})
            assert out.status_code == 200
            assert client.get("/api/v1/auth/session").status_code == 401
    finally:
        app.dependency_overrides.clear()
        container.shutdown_resources()
        WorkspaceRegistry.unregister(ws_id)


def test_p0_production_fail_closed_hkdf_vault_oauth_partition_and_event_signer(tmp_path, monkeypatch):
    # 1. Configuration fail-closed en JARVIS_ENV=production
    monkeypatch.setenv("JARVIS_ENV", "production")
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "false")
    monkeypatch.setenv("JARVIS_SECRET_MASTER_KEY", "prod-master-key-external-32bytes!")
    monkeypatch.setenv("JARVIS_API_TOKEN", "prod-api-token-32bytes-secret-ok")
    cfg_prod = SystemConfiguration(
        environment="production",
        infrastructure_mode="real",
        llm_provider="ollama",
        ollama_host="http://127.0.0.1:11434",
        db_path=str(tmp_path / "prod.db"),
    )
    with pytest.raises(ValueError, match="JARVIS_AUTH_ENABLED"):
        cfg_prod.validate_production_readiness()

    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "true")
    monkeypatch.delenv("JARVIS_SECRET_MASTER_KEY", raising=False)
    with pytest.raises(ValueError, match="JARVIS_SECRET_MASTER_KEY"):
        cfg_prod.validate_production_readiness()

    # FileBackedSecretProvider prohíbe .vault_key en producción
    with pytest.raises(ValueError, match="co-located .vault_key"):
        FileBackedSecretProvider(vault_path=str(tmp_path / "prod_vault.json"))
    assert not (tmp_path / ".vault_key").exists()

    # Clave en volumen de datos (/app/data o db_dir) rechazada
    monkeypatch.setenv("JARVIS_SECRET_MASTER_KEY", "prod-master-key-external-32bytes!")
    monkeypatch.setenv("JARVIS_SECRET_MASTER_KEY_FILE", str(tmp_path / ".vault_key"))
    with pytest.raises(ValueError, match="volumen de datos"):
        cfg_prod.validate_production_readiness()
    monkeypatch.delenv("JARVIS_SECRET_MASTER_KEY_FILE", raising=False)

    # Credenciales admin faltantes o contraseña < 12 chars -> ValueError
    monkeypatch.delenv("JARVIS_API_TOKEN", raising=False)
    monkeypatch.setenv("JARVIS_ADMIN_USERNAME", "admin")
    monkeypatch.setenv("JARVIS_ADMIN_PASSWORD", "short890")
    with pytest.raises(ValueError, match="12 caracteres"):
        cfg_prod.validate_production_readiness()

    monkeypatch.setenv("JARVIS_ADMIN_PASSWORD", "StrongAdminPass!2026")
    cfg_prod.validate_production_readiness()  # Ahora sí pasa

    # 2. HKDF en EncodedSecretProvider + migración transparente desde clave SHA-256 legacy
    monkeypatch.setenv("JARVIS_ENV", "test")
    passphrase = "my-custom-non-fernet-passphrase"
    vault_hkdf = EncodedSecretProvider(master_key=passphrase)
    vault_hkdf.set_secret("k1", "valor_hkdf")
    assert vault_hkdf.get_secret("k1") == "valor_hkdf"
    legacy_fernet = Fernet(base64.urlsafe_b64encode(hashlib.sha256(passphrase.encode("utf-8")).digest()))
    vault_hkdf._vault["legacy_k"] = legacy_fernet.encrypt(b"valor_legacy").decode("utf-8")
    assert vault_hkdf.get_secret("legacy_k") == "valor_legacy"

    # 3. GoogleOAuthManager: partición (workspace_id, user_id), redirect_uri allowlist y postMessage seguro
    vault_oauth = EncodedSecretProvider(master_key="oauth-vault-key-32-bytes-secure!")

    def fake_oauth_transport(request: httpx.Request) -> httpx.Response:
        if "oauth2.googleapis.com/token" in str(request.url):
            return httpx.Response(200, json={"access_token": "tok_u1", "refresh_token": "ref_u1"})
        return httpx.Response(200, json={"email": "u1@acme.test"})

    mgr = GoogleOAuthManager(
        secret_vault=vault_oauth,
        default_redirect_uri="http://127.0.0.1:8000/api/v1/integrations/google/oauth/callback",
        transport=httpx.MockTransport(fake_oauth_transport),
    )
    mgr.save_client_credentials("cid_1", "csec_1", workspace_id="ws_a", user_id="user_1")
    with pytest.raises(ValueError, match="Unauthorized redirect_uri"):
        mgr.start_authorization(workspace_id="ws_a", user_id="user_1", redirect_uri="https://evil.example/cb")

    st = mgr.start_authorization(workspace_id="ws_a", user_id="user_1")
    cb = mgr.handle_callback("code123", st["state"])
    assert cb["workspace_id"] == "ws_a" and cb["user_id"] == "user_1"
    assert mgr.get_access_token("ws_a", "user_1") == "tok_u1"
    assert mgr.get_access_token("ws_a", "user_2") is None
    assert mgr.get_access_token("ws_b", "user_1") is None

    # Verificar que /oauth/callback NO emite postMessage(..., '*')
    ws_cb = f"ws_p0_cb_{uuid.uuid4().hex[:6]}"
    monkeypatch.setenv("JARVIS_CORS_ORIGINS", "https://jarvis.local:3000")
    _, cb_container, cb_tokens = _build_secured_env(tmp_path / "cb", monkeypatch, ws_cb)
    oauth_in_c = cb_container.resolve("GoogleOAuthManager")
    oauth_in_c._transport = httpx.MockTransport(fake_oauth_transport)
    app.dependency_overrides[get_container] = lambda: cb_container
    try:
        with TestClient(app) as client:
            hdrs = {"X-Workspace-ID": ws_cb, "Authorization": f"Bearer {cb_tokens['admin']}"}
            assert client.post(
                "/api/v1/integrations/google/oauth/config",
                json={"client_id": "cid", "client_secret": "csec"},
                headers=hdrs,
            ).status_code == 200
            start_r = client.get("/api/v1/integrations/google/oauth/start", headers=hdrs)
            assert start_r.status_code == 200
            cb_r = client.get(
                f"/api/v1/integrations/google/oauth/callback?code=c1&state={urllib.parse.quote(start_r.json()['state'])}"
            )
            assert cb_r.status_code == 200
            assert "postMessage(" in cb_r.text
            assert ",'*')" not in cb_r.text
            assert '"https://jarvis.local:3000"' in cb_r.text
            assert "nonce-" in cb_r.headers.get("Content-Security-Policy", "")
    finally:
        app.dependency_overrides.clear()
        cb_container.shutdown_resources()
        WorkspaceRegistry.unregister(ws_cb)

    # 4. EventSigner activo en SystemEventBus (firma SecurityAlert y eventos críticos)
    ws_sig = f"ws_p0_sig_{uuid.uuid4().hex[:6]}"
    sig_cfg, sig_container, _ = _build_secured_env(tmp_path / "sig", monkeypatch, ws_sig)
    bus = sig_container.resolve("SystemEventBus")
    store = sig_container.resolve("EventStore")
    bus.set_governance_engine(GovernanceEngine(policies=[ToolExecutionPolicy(forbidden_tools={"destroy_data"})]))
    bus.start()
    try:
        evt_ok = SystemEvent(
            event_id=f"evt_{uuid.uuid4().hex}",
            timestamp=time.time(),
            correlation_id="corr_sig_1",
            causation_id="corr_sig_1",
            aggregate_id="core",
            aggregate_type="CoreEngine",
            event_type="MissionCompleted",
            payload={"text_output": "ok"},
            metadata={"user_id": "u_admin"},
            workspace_id=ws_sig,
        )
        bus.publish(evt_ok)
        stored = store.get_events_by_correlation("corr_sig_1", ws_sig)
        assert len(stored) == 1
        assert stored[0].metadata.get("integrity_hash")
        assert bus.verify_event_signature(stored[0]) is True

        # Bloqueo de gobernanza -> SecurityAlert firmado y persistido en SQLite bajo system_security
        bad_evt = SystemEvent(
            event_id=f"evt_{uuid.uuid4().hex}",
            timestamp=time.time(),
            correlation_id="corr_sig_alert",
            causation_id="corr_sig_alert",
            aggregate_id="core",
            aggregate_type="CoreEngine",
            event_type="MissionAccepted",
            payload={"intent": "rm -rf /"},
            metadata={"user_id": "attacker"},
            workspace_id=ws_sig,
        )
        with pytest.raises(SecurityPolicyException):
            bus.publish(bad_evt)

        import json

        conn_sig = sqlite3.connect(sig_cfg.db_path)
        try:
            row = conn_sig.execute(
                "SELECT event_id, timestamp, payload, metadata FROM system_events WHERE workspace_id = 'system_security' AND correlation_id = ? AND event_type = 'SecurityAlert'",
                ("corr_sig_alert",),
            ).fetchone()
        finally:
            conn_sig.close()
        assert row is not None
        alert_id, alert_ts, alert_payload_json, alert_meta_json = row
        alert_payload = json.loads(alert_payload_json)
        alert_meta = json.loads(alert_meta_json)
        assert alert_meta.get("integrity_hash")
        assert alert_meta.get("signature_alg") == "HMAC-SHA256"
        reconstructed = SystemEvent(
            event_id=alert_id,
            timestamp=float(alert_ts),
            correlation_id="corr_sig_alert",
            causation_id=bad_evt.event_id,
            aggregate_id="corr_sig_alert",
            aggregate_type="Security",
            event_type="SecurityAlert",
            payload=alert_payload,
            metadata=alert_meta,
            workspace_id="system_security",
        )
        assert bus.verify_event_signature(reconstructed) is True
    finally:
        bus.stop()
        sig_container.shutdown_resources()
        WorkspaceRegistry.unregister(ws_sig)
