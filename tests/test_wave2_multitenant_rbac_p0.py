"""
Suite de regresión Oleada 2 (Aislamiento Multi-Tenant y RBAC P0):
- P0-3: POST /api/v1/system/backups/restore exige permiso 'admin' (rechaza APPROVER/OPERATOR con 403)
        y emite evento de auditoría firmado (EventSigner HMAC-SHA256) con el user_id del administrador.
- P0-4: GET /api/v1/system/status aísla get_policy_state(workspace_id=ws_id) y list_pending(workspace_id=ws_id)
        sin fugas cross-tenant, y enmascara owner_phone (PII) para identidades sin permiso 'admin'.
- P0-5: PendingConfirmationStore usa PRIMARY KEY (workspace_id, mission_id) (con migración legacy) y tupla
        (workspace_id, mission_id) en RAM, prohíbe sobrescribir confirmaciones terminadas, y POST /api/v1/missions
        rechaza con HTTP 409 cualquier colisión de X-Idempotency-Key perteneciente a otro workspace_id.
"""

from pathlib import Path
import sqlite3
import time
import uuid

from fastapi.testclient import TestClient
import pytest

from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.container import DependencyContainer
from jarvis.core.confirmation_store import PendingConfirmationStore
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.gateway import api as gateway_api
from jarvis.gateway.whatsapp_adapter import WhatsAppPendingItemState
from jarvis.security.contracts import Role, SecurityEvent, UserIdentity
from jarvis.security.signature import EventSigner


def _register_session(container: DependencyContainer, identity: UserIdentity) -> str:
    session_mgr = container.resolve("SessionManager")
    return session_mgr.create_session(identity)


# ==============================================================================
# P0-3: Privilegio admin y auditoría firmada en POST /api/v1/system/backups/restore
# ==============================================================================


def test_p0_3_backup_restore_rejects_non_admin_and_emits_signed_audit_for_admin(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_id = f"ws_p03_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "true")
    monkeypatch.setenv("JARVIS_BACKUP_DIR", str(tmp_path / "backups"))

    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    cfg = SystemConfiguration(
        environment="test",
        infrastructure_mode="real",
        llm_provider="mock",
        default_workspace_id=ws_id,
        db_path=str(data_dir / "jarvis.db"),
        vector_db_path=str(data_dir / "vector_memory.db"),
        telemetry_db_path=str(data_dir / "telemetry.db"),
    )
    container = DependencyContainer.build_default(cfg)
    bus = container.resolve("SystemEventBus")
    ev_store = container.resolve("EventStore")
    bm = container.resolve("BackupManager")

    # Crear bundle multi-DB real
    bundle = bm.create_multi_db_bundle()
    bundle_id = bundle["bundle_id"]

    approver_tok = _register_session(
        container,
        UserIdentity(
            user_id="approver_tenant_01",
            username="approver_user",
            role=Role.APPROVER,
            permissions=["read", "approve"],
            metadata={"workspaces": [ws_id]},
        ),
    )
    operator_tok = _register_session(
        container,
        UserIdentity(
            user_id="operator_tenant_01",
            username="operator_user",
            role=Role.OPERATOR,
            permissions=["read", "write", "execute"],
            metadata={"workspaces": [ws_id]},
        ),
    )
    admin_tok = _register_session(
        container,
        UserIdentity(
            user_id="admin_root_01",
            username="admin_user",
            role=Role.ADMIN,
            permissions=["*"],
            metadata={"workspaces": [ws_id]},
        ),
    )

    orig_overrides = dict(gateway_api.app.dependency_overrides)
    gateway_api.app.dependency_overrides[gateway_api.get_container] = lambda: container
    try:
        client = TestClient(gateway_api.app)

        # 1. Sin autenticación -> 401
        r_unauth = client.post(
            "/api/v1/system/backups/restore",
            json={"bundle_id": bundle_id},
            headers={"X-Workspace-ID": ws_id},
        )
        assert r_unauth.status_code == 401

        # 2. APPROVER de tenant -> 403 (antes podía restaurar todas las BD globales)
        r_approver = client.post(
            "/api/v1/system/backups/restore",
            json={"bundle_id": bundle_id},
            headers={"X-Workspace-ID": ws_id, "Authorization": f"Bearer {approver_tok}"},
        )
        assert r_approver.status_code == 403

        # 3. OPERATOR -> 403
        r_operator = client.post(
            "/api/v1/system/backups/restore",
            json={"bundle_id": bundle_id},
            headers={"X-Workspace-ID": ws_id, "Authorization": f"Bearer {operator_tok}"},
        )
        assert r_operator.status_code == 403

        # 4. ADMIN -> 200 OK + evento de auditoría firmado verificable
        r_admin = client.post(
            "/api/v1/system/backups/restore",
            json={"bundle_id": bundle_id},
            headers={"X-Workspace-ID": ws_id, "Authorization": f"Bearer {admin_tok}"},
        )
        assert r_admin.status_code == 200, r_admin.text
        body = r_admin.json()
        assert body["integrity_ok"] is True
        audit = body["audit_event"]
        assert audit["event_type"] == "SystemBackupRestored"
        assert audit["user_id"] == "admin_root_01"
        assert audit["workspace_id"] == ws_id
        assert audit["details"]["bundle_id"] == bundle_id
        assert audit["details"]["admin_user_id"] == "admin_root_01"
        assert len(audit["integrity_hash"]) == 64

        sec_evt = SecurityEvent(
            event_id=audit["event_id"],
            event_type=audit["event_type"],
            user_id=audit["user_id"],
            workspace_id=audit["workspace_id"],
            details=audit["details"],
            integrity_hash=audit["integrity_hash"],
            timestamp=audit["timestamp"],
        )
        assert EventSigner.verify_event(sec_evt) is True

        # Confirmar persistencia del evento de auditoría en EventStore
        stored_events = ev_store.get_events_by_correlation(f"restore_{bundle_id}", ws_id)
        assert any(
            e.event_type == "SystemBackupRestored"
            and e.payload.get("user_id") == "admin_root_01"
            and e.payload.get("integrity_hash") == audit["integrity_hash"]
            for e in stored_events
        )
    finally:
        gateway_api.app.dependency_overrides.clear()
        gateway_api.app.dependency_overrides.update(orig_overrides)
        if bus.is_running:
            bus.stop()
        ev_store.close()
        WorkspaceRegistry.unregister(ws_id)


# ==============================================================================
# P0-4: Aislamiento de workspace y enmascaramiento PII en GET /api/v1/system/status
# ==============================================================================


def test_p0_4_system_status_isolates_whatsapp_by_workspace_and_masks_owner_phone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_a = f"ws_p04_a_{uuid.uuid4().hex[:6]}"
    ws_b = f"ws_p04_b_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_a)
    WorkspaceRegistry.register(ws_b)
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "true")

    cfg = SystemConfiguration(
        environment="test",
        infrastructure_mode="mock",
        llm_provider="mock",
        default_workspace_id=ws_a,
    )
    container = DependencyContainer.build_default(cfg)
    wa_adapter = container.resolve("WhatsAppChannelAdapter")

    # Configurar política y 2 pendientes EXCLUSIVAMENTE en ws_a (default_workspace)
    wa_adapter.update_policy(
        owner_phone="5215512349876",
        whitelist_phones=["5215500001111"],
        copilot_default=True,
        knowledge_workspace_id=ws_a,
        workspace_id=ws_a,
    )
    for idx in range(2):
        wa_adapter._enqueue_pending(
            WhatsAppPendingItemState(
                item_id=f"wa_pend_a_{idx}",
                kind="COPILOT_DRAFT",
                recipient_phone="5215588887777",
                proposed_reply="Borrador privado tenant A",
                reason="copilot",
                workspace_id=ws_a,
                user_id="user_a",
                mission_id=f"m_wa_{idx}",
                original_message="Hola",
                sender_name="Cliente A",
                created_at=time.time(),
                status="PENDING",
            )
        )

    guest_b_tok = _register_session(
        container,
        UserIdentity(
            user_id="guest_b",
            username="guest_b",
            role=Role.GUEST,
            permissions=["read"],
            metadata={"workspaces": [ws_b]},
        ),
    )
    guest_a_tok = _register_session(
        container,
        UserIdentity(
            user_id="guest_a",
            username="guest_a",
            role=Role.GUEST,
            permissions=["read"],
            metadata={"workspaces": [ws_a]},
        ),
    )
    admin_a_tok = _register_session(
        container,
        UserIdentity(
            user_id="admin_a",
            username="admin_a",
            role=Role.ADMIN,
            permissions=["*"],
            metadata={"workspaces": [ws_a, ws_b]},
        ),
    )

    orig_overrides = dict(gateway_api.app.dependency_overrides)
    gateway_api.app.dependency_overrides[gateway_api.get_container] = lambda: container
    try:
        client = TestClient(gateway_api.app)

        # 1. Usuario GUEST de ws_b NO debe ver owner_phone ni pendientes de ws_a
        r_b = client.get(
            "/api/v1/system/status",
            headers={"X-Workspace-ID": ws_b, "Authorization": f"Bearer {guest_b_tok}"},
        )
        assert r_b.status_code == 200
        omni_b = r_b.json()["omnichannel"]
        assert omni_b["whatsapp_configured"] is False
        assert omni_b["owner_phone"] == ""
        assert omni_b["pending_count"] == 0
        assert omni_b["whitelist_count"] == 0

        # 2. Usuario GUEST de ws_a ve sus contadores pero con owner_phone PII enmascarado
        r_a_guest = client.get(
            "/api/v1/system/status",
            headers={"X-Workspace-ID": ws_a, "Authorization": f"Bearer {guest_a_tok}"},
        )
        assert r_a_guest.status_code == 200
        omni_a_guest = r_a_guest.json()["omnichannel"]
        assert omni_a_guest["whatsapp_configured"] is True
        assert omni_a_guest["pending_count"] == 2
        assert omni_a_guest["whitelist_count"] == 1
        assert omni_a_guest["owner_phone"] == "*********9876"
        assert "521551234" not in omni_a_guest["owner_phone"]

        # 3. Usuario ADMIN de ws_a recibe el owner_phone completo de ws_a
        r_a_admin = client.get(
            "/api/v1/system/status",
            headers={"X-Workspace-ID": ws_a, "Authorization": f"Bearer {admin_a_tok}"},
        )
        assert r_a_admin.status_code == 200
        omni_a_admin = r_a_admin.json()["omnichannel"]
        assert omni_a_admin["owner_phone"] == "5215512349876"
        assert omni_a_admin["pending_count"] == 2
    finally:
        gateway_api.app.dependency_overrides.clear()
        gateway_api.app.dependency_overrides.update(orig_overrides)
        WorkspaceRegistry.unregister(ws_a)
        WorkspaceRegistry.unregister(ws_b)


# ==============================================================================
# P0-5: Composite PK (workspace_id, mission_id), no overwrite y HTTP 409 en API
# ==============================================================================


@pytest.mark.parametrize("use_sqlite", [False, True])
def test_p0_5_confirmation_store_isolates_workspaces_and_forbids_overwriting_terminated(
    tmp_path: Path,
    use_sqlite: bool,
) -> None:
    db_path = str(tmp_path / "conf_p05.db") if use_sqlite else None
    store = PendingConfirmationStore(db_path=db_path)

    # Guardar mismo mission_id en dos workspaces distintos: no deben sobrescribirse
    rec_a = store.save_pending_plan(
        mission_id="m_shared_01",
        workspace_id="ws_a",
        user_id="user_a",
        channel_id="api",
        message="accion tenant A",
        target_capability="execute_python",
        intent_type="ACTION_EXECUTION",
        parameters={"code": "print('A')"},
        metadata={},
        reason="ADR-002 A",
    )
    rec_b = store.save_pending_plan(
        mission_id="m_shared_01",
        workspace_id="ws_b",
        user_id="user_b",
        channel_id="api",
        message="accion tenant B",
        target_capability="write_file",
        intent_type="ACTION_EXECUTION",
        parameters={"path": "b.txt"},
        metadata={},
        reason="ADR-002 B",
    )

    loaded_a = store.get_plan("m_shared_01", workspace_id="ws_a")
    loaded_b = store.get_plan("m_shared_01", workspace_id="ws_b")
    assert loaded_a is not None and loaded_a.target_capability == "execute_python"
    assert loaded_b is not None and loaded_b.target_capability == "write_file"
    assert loaded_a.plan_signature == rec_a.plan_signature
    assert loaded_b.plan_signature == rec_b.plan_signature
    assert store.has_plan_in_other_workspace("m_shared_01", "ws_a") is True
    assert store.has_plan_in_other_workspace("m_shared_01", "ws_c") is True

    # Workspace C sin plan propio recibe PermissionError al intentar consumir
    with pytest.raises(PermissionError):
        store.consume_and_verify(
            mission_id="m_shared_01",
            workspace_id="ws_c",
            approved=True,
            decided_by="attacker",
            decided_reason="steal",
        )

    # Aprobar ws_a -> status APPROVED
    approved_a = store.consume_and_verify(
        mission_id="m_shared_01",
        workspace_id="ws_a",
        approved=True,
        decided_by="approver_a",
        decided_reason="ok",
    )
    assert approved_a is not None and approved_a.status == "APPROVED"

    # Intentar sobrescribir/resetear a PENDING una confirmación ya terminada -> ValueError
    with pytest.raises(ValueError, match="Cannot overwrite terminated"):
        store.save_pending_plan(
            mission_id="m_shared_01",
            workspace_id="ws_a",
            user_id="user_a",
            channel_id="api",
            message="reset attempt",
            target_capability="execute_python",
            intent_type="ACTION_EXECUTION",
            parameters={},
            metadata={},
            reason="reset",
        )

    # El plan de ws_b sigue PENDING intacto y consumible
    approved_b = store.consume_and_verify(
        mission_id="m_shared_01",
        workspace_id="ws_b",
        approved=False,
        decided_by="approver_b",
        decided_reason="denied",
    )
    assert approved_b is not None and approved_b.status == "REJECTED"


def test_p0_5_confirmation_store_migrates_legacy_single_pk_table(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_confirm.db"
    # Crear tabla legacy con `mission_id TEXT PRIMARY KEY`
    conn = sqlite3.connect(str(db_path))
    try:
        with conn:
            conn.execute(
                """
                CREATE TABLE pending_confirmations (
                    mission_id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    channel_id TEXT NOT NULL,
                    message TEXT NOT NULL,
                    target_capability TEXT NOT NULL,
                    intent_type TEXT NOT NULL,
                    parameters_json TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    plan_signature TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'PENDING',
                    decided_by TEXT,
                    decided_reason TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                INSERT INTO pending_confirmations (
                    mission_id, workspace_id, user_id, channel_id, message,
                    target_capability, intent_type, parameters_json, metadata_json,
                    reason, plan_signature, status, decided_by, decided_reason,
                    created_at, updated_at
                ) VALUES (
                    'm_legacy_1', 'ws_legacy_a', 'u1', 'api', 'old msg',
                    'execute_python', 'ACTION_EXECUTION', '{}', '{}',
                    'legacy', '00', 'PENDING', NULL, NULL, 1700000000.0, 1700000000.0
                )
                """
            )
    finally:
        conn.close()

    # Al abrir PendingConfirmationStore debe migrar a PRIMARY KEY (workspace_id, mission_id) preservando datos
    store = PendingConfirmationStore(db_path=str(db_path))
    preserved = store.get_plan("m_legacy_1", workspace_id="ws_legacy_a")
    assert preserved is not None and preserved.message == "old msg"

    # Ahora otro workspace puede coexistir sin sobrescribir la fila migrada
    store.save_pending_plan(
        mission_id="m_legacy_1",
        workspace_id="ws_legacy_b",
        user_id="u2",
        channel_id="api",
        message="new msg B",
        target_capability="write_file",
        intent_type="ACTION_EXECUTION",
        parameters={},
        metadata={},
        reason="new",
    )
    still_a = store.get_plan("m_legacy_1", workspace_id="ws_legacy_a")
    got_b = store.get_plan("m_legacy_1", workspace_id="ws_legacy_b")
    assert still_a is not None and still_a.message == "old msg"
    assert got_b is not None and got_b.message == "new msg B"


def test_p0_5_create_mission_returns_409_on_cross_workspace_idempotency_key_collision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_a = f"ws_p05_a_{uuid.uuid4().hex[:6]}"
    ws_b = f"ws_p05_b_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_a)
    WorkspaceRegistry.register(ws_b)
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "true")

    cfg = SystemConfiguration(
        environment="test",
        infrastructure_mode="mock",
        llm_provider="mock",
        default_workspace_id=ws_a,
    )
    container = DependencyContainer.build_default(cfg)
    bus = container.resolve("SystemEventBus")
    bus.start()

    tok_a = _register_session(
        container,
        UserIdentity(
            user_id="op_a",
            username="op_a",
            role=Role.OPERATOR,
            permissions=["read", "write", "execute"],
            metadata={"workspaces": [ws_a]},
        ),
    )
    tok_b = _register_session(
        container,
        UserIdentity(
            user_id="op_b",
            username="op_b",
            role=Role.OPERATOR,
            permissions=["read", "write", "execute"],
            metadata={"workspaces": [ws_b]},
        ),
    )

    orig_overrides = dict(gateway_api.app.dependency_overrides)
    gateway_api.app.dependency_overrides[gateway_api.get_container] = lambda: container
    try:
        client = TestClient(gateway_api.app)
        shared_key = f"MISSION_COLLIDE_{uuid.uuid4().hex[:8]}"

        # 1. Tenant A crea misión con X-Idempotency-Key -> 202
        r_a = client.post(
            "/api/v1/missions",
            json={"intent": "saluda tenant A"},
            headers={
                "X-Workspace-ID": ws_a,
                "X-Idempotency-Key": shared_key,
                "Authorization": f"Bearer {tok_a}",
            },
        )
        assert r_a.status_code == 202, r_a.text

        # 2. Tenant B intenta reutilizar el mismo X-Idempotency-Key -> 409 Conflict
        r_b = client.post(
            "/api/v1/missions",
            json={"intent": "intento colision tenant B"},
            headers={
                "X-Workspace-ID": ws_b,
                "X-Idempotency-Key": shared_key,
                "Authorization": f"Bearer {tok_b}",
            },
        )
        assert r_b.status_code == 409, r_b.text

        # 3. Reintento legítimo del mismo Tenant A con su propia clave -> 202
        r_a_retry = client.post(
            "/api/v1/missions",
            json={"intent": "saluda tenant A"},
            headers={
                "X-Workspace-ID": ws_a,
                "X-Idempotency-Key": shared_key,
                "Authorization": f"Bearer {tok_a}",
            },
        )
        assert r_a_retry.status_code == 202, r_a_retry.text

        # 4. Colisión cuando el mission_id existe únicamente en PendingConfirmationStore de ws_a -> 409
        conf_only_key = f"MISSION_CONFONLY_{uuid.uuid4().hex[:8]}"
        conf_store = container.resolve("PendingConfirmationStore")
        conf_store.save_pending_plan(
            mission_id=conf_only_key,
            workspace_id=ws_a,
            user_id="op_a",
            channel_id="api",
            message="plan pendiente ws_a",
            target_capability="execute_python",
            intent_type="ACTION_EXECUTION",
            parameters={},
            metadata={},
            reason="ADR-002",
        )
        r_b_conf = client.post(
            "/api/v1/missions",
            json={"intent": "intento sobrescribir plan pendiente ajeno"},
            headers={
                "X-Workspace-ID": ws_b,
                "X-Idempotency-Key": conf_only_key,
                "Authorization": f"Bearer {tok_b}",
            },
        )
        assert r_b_conf.status_code == 409, r_b_conf.text
    finally:
        gateway_api.app.dependency_overrides.clear()
        gateway_api.app.dependency_overrides.update(orig_overrides)
        if bus.is_running:
            bus.stop()
        WorkspaceRegistry.unregister(ws_a)
        WorkspaceRegistry.unregister(ws_b)
