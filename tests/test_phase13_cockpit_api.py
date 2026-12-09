"""
Pruebas de Seguridad, RBAC (ADR-012), Aprobaciones ADR-002 y Telemetría del Cockpit (ADR-026 / G14).

Cubre con `JARVIS_AUTH_ENABLED=true` y `false`:
1. Rechazo fail-closed 401 sin Bearer token o con token inválido.
2. Rechazo fail-closed 403 por rol insuficiente (`read` vs `approve` vs `audit`), workspace no autorizado
   o suplantación `X-User-ID` / `payload.user_id`.
3. Aislamiento estricto `(workspace_id, user_id)` en `/v1/intelligence/budget`, `/v1/intelligence/approvals`
   y `/v1/intelligence/deletions`.
4. Deduplicación por `X-Idempotency-Key`, colisión 409, expiración 409 (jamás ejecuta expiradas) y bloqueo
   cross-scope 403 en `/v1/intelligence/approvals/{action_id}/resolve`.
5. Cero exposición de texto eliminado o PII en `/v1/intelligence/deletions`.
6. Verificación AST de inmutabilidad (`@dataclass(frozen=True)`) en `cockpit_service.py`.
"""

import ast
from dataclasses import FrozenInstanceError
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi.testclient import TestClient
import pytest

from jarvis.agents.contracts import BudgetSnapshot, MissionBudgetSpec
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.gateway.api import app, get_container, register_cockpit_service
from jarvis.gateway.cockpit_service import (
    ApprovalStatus,
    CockpitTelemetryService,
)
from jarvis.memory.contracts import DeletionVerificationReport
from jarvis.resilience.rate_limiter import RateLimiter
from jarvis.security.contracts import Role, UserIdentity
from jarvis.security.rbac import RBACManager


class _FakeSessionManager:
    def __init__(self, tokens: Dict[str, UserIdentity]) -> None:
        self._tokens = dict(tokens)

    def validate_session(self, token: str) -> Optional[UserIdentity]:
        return self._tokens.get(token)


class _FakeContainer:
    def __init__(self, session_mgr: _FakeSessionManager, rbac: RBACManager) -> None:
        self._services: Dict[str, Any] = {
            "SessionManager": session_mgr,
            "RBACManager": rbac,
        }

    def resolve(self, token: str) -> Any:
        if token not in self._services:
            raise KeyError(token)
        return self._services[token]


def _sample_budget(mission_id: str = "mis_g14_1") -> BudgetSnapshot:
    spec = MissionBudgetSpec(max_tokens=10_000, max_cost_usd=1.50, max_steps=12, max_wall_time_s=120.0)
    return BudgetSnapshot(
        mission_id=mission_id,
        spec=spec,
        committed_tokens=2_500,
        reserved_tokens=500,
        remaining_tokens=7_000,
        committed_cost_usd=0.25,
        reserved_cost_usd=0.05,
        remaining_cost_usd=1.20,
        committed_steps=3,
        reserved_steps=1,
        remaining_steps=8,
        elapsed_wall_time_s=14.2,
        remaining_wall_time_s=105.8,
        active_reservations=1,
        exhausted=False,
        captured_at=1700001000.0,
    )


def _sample_deletion(workspace_id: str, memory_id: str = "mem_del_001") -> DeletionVerificationReport:
    return DeletionVerificationReport(
        memory_id=memory_id,
        workspace_id=workspace_id,
        dek_rotated_or_destroyed=True,
        secure_delete_enabled=True,
        fts5_purged=True,
        wal_checkpoint_truncated=True,
        tombstone_emitted=True,
        tombstone_epoch=3,
        deleted_at=1700001500.0,
        verified_clean=True,
    )


@pytest.fixture
def cockpit_env(monkeypatch: pytest.MonkeyPatch):
    ws_alpha = "ws_cockpit_alpha"
    ws_beta = "ws_cockpit_beta"
    WorkspaceRegistry.register(ws_alpha)
    WorkspaceRegistry.register(ws_beta)

    svc = CockpitTelemetryService()
    svc.record_budget_snapshot(
        workspace_id=ws_alpha,
        user_id="hector",
        snapshot=_sample_budget("mis_alpha_1"),
        aborted_branches=("branch_over_budget_01",),
    )
    svc.record_budget_snapshot(
        workspace_id=ws_beta,
        user_id="alice",
        snapshot=_sample_budget("mis_beta_1"),
    )
    svc.register_pending_approval(
        action_id="act_001",
        workspace_id=ws_alpha,
        user_id="hector",
        action_type="filesystem_write",
        description="Actualizar configuración sin exponer Bearer secret_tok_abc12345",
        step_idempotency_key="step_key_001",
        ttl_seconds=300.0,
    )
    svc.register_pending_approval(
        action_id="act_beta_001",
        workspace_id=ws_beta,
        user_id="alice",
        action_type="send_email",
        description="Acción privada de Alice",
        step_idempotency_key="step_key_beta_001",
        ttl_seconds=300.0,
    )
    svc.record_deletion_report(report=_sample_deletion(ws_alpha, "mem_del_alpha"), user_id="hector")
    svc.record_deletion_report(report=_sample_deletion(ws_beta, "mem_del_beta"), user_id="alice")

    identities = {
        "tok_admin_hector": UserIdentity(
            user_id="hector",
            username="hector_admin",
            role=Role.ADMIN,
            permissions=["read", "execute", "approve", "audit"],
            metadata={"workspaces": [ws_alpha]},
        ),
        "tok_guest_hector": UserIdentity(
            user_id="hector",
            username="hector_guest",
            role=Role.GUEST,
            permissions=["read"],
            metadata={"workspaces": [ws_alpha]},
        ),
        "tok_approver_hector": UserIdentity(
            user_id="hector",
            username="hector_approver",
            role=Role.OPERATOR,
            permissions=["read", "execute", "approve", "audit"],
            metadata={"workspaces": [ws_alpha]},
        ),
        "tok_alice_beta": UserIdentity(
            user_id="alice",
            username="alice_op",
            role=Role.OPERATOR,
            permissions=["read", "approve", "audit"],
            metadata={"workspaces": [ws_beta]},
        ),
    }
    container = _FakeContainer(_FakeSessionManager(identities), RBACManager())
    app.dependency_overrides[get_container] = lambda: container
    app.state.rate_limiter = RateLimiter(max_calls_per_window=200, window_seconds=1.0)
    register_cockpit_service(svc)
    try:
        yield {
            "ws_alpha": ws_alpha,
            "ws_beta": ws_beta,
            "service": svc,
            "client": TestClient(app),
        }
    finally:
        register_cockpit_service(None)
        app.dependency_overrides.pop(get_container, None)


def test_01_auth_enabled_enforces_401_and_403_rbac_and_anti_spoofing(
    cockpit_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "true")
    client: TestClient = cockpit_env["client"]
    ws_alpha = cockpit_env["ws_alpha"]
    ws_beta = cockpit_env["ws_beta"]

    # 1) Sin token Bearer -> 401 Unauthorized en todos los endpoints del Cockpit
    assert client.get("/v1/intelligence/budget", headers={"X-Workspace-ID": ws_alpha}).status_code == 401
    assert client.get("/v1/intelligence/approvals", headers={"X-Workspace-ID": ws_alpha}).status_code == 401
    assert (
        client.post(
            "/v1/intelligence/approvals/act_001/resolve",
            headers={"X-Workspace-ID": ws_alpha, "X-Idempotency-Key": "k1"},
            json={"approved": True},
        ).status_code
        == 401
    )
    assert client.get("/v1/intelligence/deletions", headers={"X-Workspace-ID": ws_alpha}).status_code == 401

    # 2) Rol GUEST (solo 'read'): puede leer budget/approvals pero recibe 403 en approve y audit
    guest_headers = {
        "Authorization": "Bearer tok_guest_hector",
        "X-Workspace-ID": ws_alpha,
        "X-User-ID": "hector",
    }
    b_resp = client.get("/v1/intelligence/budget", headers=guest_headers)
    assert b_resp.status_code == 200
    assert len(b_resp.json()["budgets"]) == 1
    assert b_resp.json()["budgets"][0]["mission_id"] == "mis_alpha_1"
    assert b_resp.json()["budgets"][0]["aborted_branches"] == ["branch_over_budget_01"]

    a_resp = client.get("/v1/intelligence/approvals", headers=guest_headers)
    assert a_resp.status_code == 200
    assert "secret_tok_abc12345" not in a_resp.text

    assert (
        client.post(
            "/v1/intelligence/approvals/act_001/resolve",
            headers={**guest_headers, "X-Idempotency-Key": "idem-guest-1"},
            json={"approved": True},
        ).status_code
        == 403
    )
    assert client.get("/v1/intelligence/deletions", headers=guest_headers).status_code == 403

    # 3) Suplantación X-User-ID con token de hector intentando hacerse pasar por alice -> 403
    spoof_resp = client.get(
        "/v1/intelligence/budget",
        headers={
            "Authorization": "Bearer tok_approver_hector",
            "X-Workspace-ID": ws_alpha,
            "X-User-ID": "alice",
        },
    )
    assert spoof_resp.status_code == 403

    # 4) Acceso cross-workspace: token de hector (solo ws_alpha) intentando acceder a ws_beta -> 403
    cross_ws = client.get(
        "/v1/intelligence/budget",
        headers={
            "Authorization": "Bearer tok_approver_hector",
            "X-Workspace-ID": ws_beta,
            "X-User-ID": "hector",
        },
    )
    assert cross_ws.status_code == 403


def test_02_approval_idempotency_expiration_and_cross_scope_block(
    cockpit_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "true")
    client: TestClient = cockpit_env["client"]
    svc: CockpitTelemetryService = cockpit_env["service"]
    ws_alpha = cockpit_env["ws_alpha"]

    headers = {
        "Authorization": "Bearer tok_approver_hector",
        "X-Workspace-ID": ws_alpha,
        "X-User-ID": "hector",
    }

    # 1) Falta X-Idempotency-Key -> 400
    no_key = client.post(
        "/v1/intelligence/approvals/act_001/resolve",
        headers=headers,
        json={"approved": True, "reason": "Autorizado"},
    )
    assert no_key.status_code == 400

    # 2) Intento de resolver aprobación de otro workspace (act_beta_001) -> 403 fail-closed
    cross_act = client.post(
        "/v1/intelligence/approvals/act_beta_001/resolve",
        headers={**headers, "X-Idempotency-Key": "idem-cross-1"},
        json={"approved": True},
    )
    assert cross_act.status_code == 403

    # 3) Primera resolución válida -> 200, deduplicated=False, registro auditable persistente
    ok1 = client.post(
        "/v1/intelligence/approvals/act_001/resolve",
        headers={**headers, "X-Idempotency-Key": "idem-act-001"},
        json={"approved": True, "reason": "Verificado por humano"},
    )
    assert ok1.status_code == 200
    d1 = ok1.json()
    assert d1["decision"] == "APPROVED"
    assert d1["approved_by"] == "hector_approver"
    assert d1["workspace_id"] == ws_alpha
    assert d1["user_id"] == "hector"
    assert d1["deduplicated"] is False

    # 4) Solicitud repetida con misma X-Idempotency-Key -> 200 deduplicated=True (0 duplicados)
    ok2 = client.post(
        "/v1/intelligence/approvals/act_001/resolve",
        headers={**headers, "X-Idempotency-Key": "idem-act-001"},
        json={"approved": True, "reason": "Reintento de red"},
    )
    assert ok2.status_code == 200
    d2 = ok2.json()
    assert d2["audit_id"] == d1["audit_id"]
    assert d2["deduplicated"] is True

    # Verificar que solo existe 1 entrada en el log de auditoría
    list_resp = client.get("/v1/intelligence/approvals", headers=headers)
    assert len(list_resp.json()["audit_log"]) == 1

    # 5) Reuso de misma X-Idempotency-Key con decisión contraria -> 409 Conflict
    conflict_idem = client.post(
        "/v1/intelligence/approvals/act_001/resolve",
        headers={**headers, "X-Idempotency-Key": "idem-act-001"},
        json={"approved": False},
    )
    assert conflict_idem.status_code == 409

    # 6) Aprobación expirada -> 409 Conflict (jamás se ejecuta) y estado EXPIRED
    svc.register_pending_approval(
        action_id="act_expired",
        workspace_id=ws_alpha,
        user_id="hector",
        action_type="shell_exec",
        description="Acción expirada",
        step_idempotency_key="step_exp_1",
        ttl_seconds=1.0,
        now=1000.0,
    )
    exp_resp = client.post(
        "/v1/intelligence/approvals/act_expired/resolve",
        headers={**headers, "X-Idempotency-Key": "idem-exp-1"},
        json={"approved": True},
    )
    assert exp_resp.status_code == 409
    entries, _ = svc.list_approvals(workspace_id=ws_alpha, user_id="hector")
    expired_entry = next(e for e in entries if e.action_id == "act_expired")
    assert expired_entry.status == ApprovalStatus.EXPIRED


def test_03_deletions_audit_zero_pii_and_auth_false_still_enforces_scope(
    cockpit_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client: TestClient = cockpit_env["client"]
    ws_alpha = cockpit_env["ws_alpha"]

    # 1) Con JARVIS_AUTH_ENABLED=true y permiso 'audit' -> solo metadatos seguros, 0 contenido/PII
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "true")
    del_resp = client.get(
        "/v1/intelligence/deletions",
        headers={
            "Authorization": "Bearer tok_admin_hector",
            "X-Workspace-ID": ws_alpha,
            "X-User-ID": "hector",
        },
    )
    assert del_resp.status_code == 200
    items = del_resp.json()["deletions"]
    assert len(items) == 1
    row = items[0]
    assert row["memory_id"] == "mem_del_alpha"
    assert row["verified_clean"] is True
    assert row["tombstone_emitted"] is True
    assert not (set(row.keys()) & {"content", "text", "payload", "embedding", "prompt", "secret"})

    # 2) Con JARVIS_AUTH_ENABLED=false sigue exigiendo X-User-ID y bloqueando cross-user/workspace
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "false")
    ok_dev = client.get(
        "/v1/intelligence/deletions",
        headers={"X-Workspace-ID": ws_alpha, "X-User-ID": "hector"},
    )
    assert ok_dev.status_code == 200
    assert len(ok_dev.json()["deletions"]) == 1

    no_uid = client.get("/v1/intelligence/deletions", headers={"X-Workspace-ID": ws_alpha})
    assert no_uid.status_code == 403

    mismatch_uid = client.post(
        "/v1/intelligence/approvals/act_001/resolve",
        headers={"X-Workspace-ID": ws_alpha, "X-User-ID": "hector", "X-Idempotency-Key": "k-mis"},
        json={"approved": True, "user_id": "bob"},
    )
    assert mismatch_uid.status_code == 403


def test_04_ast_immutability_cockpit_service() -> None:
    source_path = (
        Path(__file__).resolve().parents[1] / "codigo" / "jarvis" / "gateway" / "cockpit_service.py"
    )
    tree = ast.parse(source_path.read_text(encoding="utf-8"))

    dataclass_count = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            for dec in node.decorator_list:
                if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Name) and dec.func.id == "dataclass":
                    dataclass_count += 1
                    frozen_kw = [kw for kw in dec.keywords if kw.arg == "frozen"]
                    assert frozen_kw and isinstance(frozen_kw[0].value, ast.Constant) and frozen_kw[0].value.value is True, (
                        f"{node.name} debe ser @dataclass(frozen=True)"
                    )
                elif isinstance(dec, ast.Name) and dec.id == "dataclass":
                    raise AssertionError(f"{node.name} carece de frozen=True")
    assert dataclass_count == 4

    svc = CockpitTelemetryService()
    entry = svc.register_pending_approval(
        action_id="act_ast",
        workspace_id="ws_ast",
        user_id="hector",
        action_type="test",
        description="inmutable",
        step_idempotency_key="sk_ast",
    )
    with pytest.raises(FrozenInstanceError):
        entry.status = ApprovalStatus.APPROVED  # type: ignore[misc]
