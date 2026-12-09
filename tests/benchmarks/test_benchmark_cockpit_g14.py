"""
Suite de Certificación y Benchmark de Compuerta G14 — Cockpit Visual Oscuro, Trazabilidad y Aprobaciones (ADR-026).

Certifica:
1. Auditoría de contraste accesible WCAG AA (`>= 4.5:1`) sobre todos los tokens dark-mode del Cockpit en `globals.css`.
2. Existencia e integridad contractual de los 5 módulos en `frontend/src/components/cockpit/` y `jarvisApi.ts`.
3. Flujo E2E completo de los 5 contratos `/v1/intelligence/*` bajo `JARVIS_AUTH_ENABLED=true`
   (SSE FAST_DIRECT + DELIBERATIVE_7_PHASE, budget, approvals + X-Idempotency-Key, deletions 0 PII, 401/403 RBAC).
4. Benchmark `bench_cockpit_ui_v1`: latencias reales P50/P95 de los 5 contratos bajo `JARVIS_AUTH_ENABLED=true`.
"""

import json
from pathlib import Path
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from fastapi.testclient import TestClient
import httpx
import pytest

from jarvis.adapters.local_runtime import LocalModelRuntimeProvider, LocalRoutingProfile, LocalRuntimeBackend
from jarvis.agents.contracts import BudgetSnapshot, MissionBudgetSpec
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.gateway.api import (
    app,
    get_container,
    register_cockpit_service,
    register_intelligence_gateway,
)
from jarvis.gateway.cockpit_service import CockpitTelemetryService
from jarvis.gateway.intelligence_gateway import IntelligenceGateway
from jarvis.memory.contracts import DeletionVerificationReport
from jarvis.resilience.rate_limiter import RateLimiter
from jarvis.security.contracts import Role, UserIdentity
from jarvis.security.rbac import RBACManager


def _hex_to_rgb(hex_color: str) -> Tuple[float, float, float]:
    h = hex_color.strip().lstrip("#")
    assert len(h) == 6, f"Color hexadecimal inválido: {hex_color}"
    return (int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0)


def _relative_luminance(hex_color: str) -> float:
    def _lin(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = _hex_to_rgb(hex_color)
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def _contrast_ratio(fg: str, bg: str) -> float:
    l1 = _relative_luminance(fg)
    l2 = _relative_luminance(bg)
    lighter, darker = (l1, l2) if l1 >= l2 else (l2, l1)
    return round((lighter + 0.05) / (darker + 0.05), 2)


def _percentile(values: List[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 3)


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
        return self._services[token]


def _mock_local_sse_transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={"models": [{"name": "gemma3:4b-it-qat"}, {"name": "qwen3:8b"}]},
            )
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": "gemma3:4b-it-qat"}]})
        if request.url.path == "/v1/chat/completions":
            body = json.loads(request.read().decode("utf-8"))
            model = body["model"]
            lines = [
                f"data: {json.dumps({'choices': [{'delta': {'content': f'[{model}] '}}]})}\n\n",
                f"data: {json.dumps({'choices': [{'delta': {'content': 'Traza verificada.'}}]})}\n\n",
                "data: [DONE]\n\n",
            ]
            return httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                content="".join(lines).encode("utf-8"),
            )
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def test_01_wcag_aa_contrast_audit_cockpit_dark_mode() -> None:
    css_path = Path(__file__).resolve().parents[2] / "frontend" / "src" / "app" / "globals.css"
    css = css_path.read_text(encoding="utf-8")

    tokens = dict(re.findall(r"(--cockpit-[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", css))
    required_tokens = {
        "--cockpit-bg",
        "--cockpit-surface",
        "--cockpit-surface-alt",
        "--cockpit-text",
        "--cockpit-muted",
        "--cockpit-fact",
        "--cockpit-inference",
        "--cockpit-proposal",
        "--cockpit-challenge",
        "--cockpit-ok",
        "--cockpit-err",
        "--cockpit-btn-bg",
        "--cockpit-btn-text",
        "--cockpit-approve-bg",
        "--cockpit-approve-text",
        "--cockpit-reject-bg",
        "--cockpit-reject-text",
    }
    assert required_tokens <= set(tokens.keys())

    pairs: List[Tuple[str, str, str]] = [
        ("text on surface", tokens["--cockpit-text"], tokens["--cockpit-surface"]),
        ("text on surface-alt", tokens["--cockpit-text"], tokens["--cockpit-surface-alt"]),
        ("muted on surface", tokens["--cockpit-muted"], tokens["--cockpit-surface"]),
        ("muted on surface-alt", tokens["--cockpit-muted"], tokens["--cockpit-surface-alt"]),
        ("FACT on surface-alt", tokens["--cockpit-fact"], tokens["--cockpit-surface-alt"]),
        ("INFERENCE on surface-alt", tokens["--cockpit-inference"], tokens["--cockpit-surface-alt"]),
        ("PROPOSAL on surface-alt", tokens["--cockpit-proposal"], tokens["--cockpit-surface-alt"]),
        ("CHALLENGE on surface-alt", tokens["--cockpit-challenge"], tokens["--cockpit-surface-alt"]),
        ("OK on surface-alt", tokens["--cockpit-ok"], tokens["--cockpit-surface-alt"]),
        ("ERR on surface-alt", tokens["--cockpit-err"], tokens["--cockpit-surface-alt"]),
        ("primary button", tokens["--cockpit-btn-text"], tokens["--cockpit-btn-bg"]),
        ("approve button", tokens["--cockpit-approve-text"], tokens["--cockpit-approve-bg"]),
        ("reject button", tokens["--cockpit-reject-text"], tokens["--cockpit-reject-bg"]),
        ("error alert banner", "#fecaca", "#2b1015"),
    ]

    min_ratio = 99.0
    for label, fg, bg in pairs:
        ratio = _contrast_ratio(fg, bg)
        min_ratio = min(min_ratio, ratio)
        assert ratio >= 4.5, f"WCAG AA contrast failure for {label}: {ratio}:1 ({fg} on {bg})"
    print(f"\n[WCAG AA Audit] {len(pairs)}/{len(pairs)} dark-mode pairs >= 4.5:1 (min observed: {min_ratio}:1)")


def test_02_cockpit_five_modules_static_contract_and_no_client_bypass() -> None:
    fe_root = Path(__file__).resolve().parents[2] / "frontend" / "src"
    cockpit_dir = fe_root / "components" / "cockpit"

    expected = {
        "CognitiveTracePanel.tsx": ("FAST_DIRECT", "DELIBERATIVE_7_PHASE", "ttftMs", "tokensPerSec"),
        "EpistemicInspector.tsx": ("FACT", "INFERENCE", "PROPOSAL", "CHALLENGE", "source_id", "Error de Integridad Epistémica"),
        "MissionBudgetBar.tsx": ("tokens", "cost_usd", "steps", "wall_time_s", "active_reservations", "aborted_branches"),
        "HumanApprovalInbox.tsx": ("ADR-002", "Aprobar", "Rechazar", "approved_by", "execution_outcome"),
        "DeletionAuditDrawer.tsx": ("0 TEXTO BORRADO / 0 PII", "dek_rotated_or_destroyed", "fts5_purged", "verified_clean"),
        "CockpitWorkspaceView.tsx": ("streamIntelligenceChat", "fetchIntelligenceBudgets", "fetchIntelligenceApprovals", "resolveIntelligenceApproval", "fetchIntelligenceDeletions"),
    }
    for filename, markers in expected.items():
        path = cockpit_dir / filename
        assert path.exists(), f"Falta componente del Cockpit: {path}"
        content = path.read_text(encoding="utf-8")
        # Ningún componente puede persistir decisiones de autorización en localStorage (ADR-026)
        assert "localStorage" not in content, f"Prohibido uso de localStorage en {filename}"
        for marker in markers:
            assert marker in content, f"Falta marcador '{marker}' en {filename}"

    api_ts = (fe_root / "lib" / "jarvisApi.ts").read_text(encoding="utf-8")
    for endpoint in (
        "/v1/intelligence/chat/stream",
        "/v1/intelligence/budget",
        "/v1/intelligence/approvals",
        "/v1/intelligence/deletions",
        "X-Idempotency-Key",
    ):
        assert endpoint in api_ts, f"Falta contrato '{endpoint}' en jarvisApi.ts"


def test_03_e2e_five_cockpit_contracts_and_bench_cockpit_ui_v1(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "true")
    ws_id = "ws_g14_cockpit"
    WorkspaceRegistry.register(ws_id)

    svc = CockpitTelemetryService()
    spec = MissionBudgetSpec(max_tokens=16_000, max_cost_usd=2.0, max_steps=15, max_wall_time_s=180.0)
    svc.record_budget_snapshot(
        workspace_id=ws_id,
        user_id="hector",
        snapshot=BudgetSnapshot(
            mission_id="mis_g14_e2e",
            spec=spec,
            committed_tokens=4_200,
            reserved_tokens=800,
            remaining_tokens=11_000,
            committed_cost_usd=0.32,
            reserved_cost_usd=0.08,
            remaining_cost_usd=1.60,
            committed_steps=4,
            reserved_steps=1,
            remaining_steps=10,
            elapsed_wall_time_s=18.5,
            remaining_wall_time_s=161.5,
            active_reservations=1,
            exhausted=False,
            captured_at=time.time(),
        ),
        aborted_branches=("branch_low_confidence_02",),
    )
    svc.register_pending_approval(
        action_id="act_g14_001",
        workspace_id=ws_id,
        user_id="hector",
        action_type="deploy_config",
        description="Aplicar cambio gobernado ADR-002",
        step_idempotency_key="step_g14_001",
        ttl_seconds=300.0,
    )
    svc.record_deletion_report(
        report=DeletionVerificationReport(
            memory_id="mem_g14_purged",
            workspace_id=ws_id,
            dek_rotated_or_destroyed=True,
            secure_delete_enabled=True,
            fts5_purged=True,
            wal_checkpoint_truncated=True,
            tombstone_emitted=True,
            tombstone_epoch=4,
            deleted_at=1700002000.0,
            verified_clean=True,
        ),
        user_id="hector",
    )

    provider = LocalModelRuntimeProvider(
        backend=LocalRuntimeBackend.OLLAMA,
        profile=LocalRoutingProfile(),
        transport=_mock_local_sse_transport(),
    )
    gw = IntelligenceGateway(local_runtime_provider=provider, offline_mode=True)

    identities = {
        "tok_hector_admin": UserIdentity(
            user_id="hector",
            username="hector",
            role=Role.ADMIN,
            permissions=["read", "execute", "approve", "audit"],
            metadata={"workspaces": [ws_id]},
        ),
        "tok_guest": UserIdentity(
            user_id="hector",
            username="guest",
            role=Role.GUEST,
            permissions=["read"],
            metadata={"workspaces": [ws_id]},
        ),
    }
    container = _FakeContainer(_FakeSessionManager(identities), RBACManager())
    app.dependency_overrides[get_container] = lambda: container
    app.state.rate_limiter = RateLimiter(max_calls_per_window=500, window_seconds=1.0)
    register_intelligence_gateway(gw)
    register_cockpit_service(svc)

    try:
        client = TestClient(app)
        admin_hdrs = {
            "Authorization": "Bearer tok_hector_admin",
            "X-Workspace-ID": ws_id,
            "X-User-ID": "hector",
        }
        guest_hdrs = {
            "Authorization": "Bearer tok_guest",
            "X-Workspace-ID": ws_id,
            "X-User-ID": "hector",
        }

        # 1) Verificación negativa: 0 bypasses de auth/RBAC/anti-suplantación
        assert client.get("/v1/intelligence/budget", headers={"X-Workspace-ID": ws_id}).status_code == 401
        assert client.get("/v1/intelligence/deletions", headers=guest_hdrs).status_code == 403
        assert (
            client.post(
                "/v1/intelligence/approvals/act_g14_001/resolve",
                headers={**guest_hdrs, "X-Idempotency-Key": "k-guest"},
                json={"approved": True},
            ).status_code
            == 403
        )

        # 2) Flujo E2E completo de los 5 contratos con token admin
        fast_sse = client.post(
            "/v1/intelligence/chat/stream",
            headers=admin_hdrs,
            json={
                "messages": [{"role": "user", "content": "Estado rápido"}],
                "privacy_scope": "LOCAL_ONLY",
                "route_name": "FAST_DIRECT",
            },
        )
        assert fast_sse.status_code == 200 and "gemma3:4b-it-qat" in fast_sse.text

        delib_sse = client.post(
            "/v1/intelligence/chat/stream",
            headers=admin_hdrs,
            json={
                "messages": [{"role": "user", "content": "Evaluación de 7 fases"}],
                "privacy_scope": "LOCAL_ONLY",
                "route_name": "DELIBERATIVE_7_PHASE",
            },
        )
        assert delib_sse.status_code == 200 and "qwen3:8b" in delib_sse.text

        budget_resp = client.get("/v1/intelligence/budget", headers=admin_hdrs)
        assert budget_resp.status_code == 200
        assert budget_resp.json()["budgets"][0]["mission_id"] == "mis_g14_e2e"

        res_ok = client.post(
            "/v1/intelligence/approvals/act_g14_001/resolve",
            headers={**admin_hdrs, "X-Idempotency-Key": "idem-g14-001"},
            json={"approved": True, "reason": "Certificación G14"},
        )
        assert res_ok.status_code == 200 and res_ok.json()["deduplicated"] is False

        res_dup = client.post(
            "/v1/intelligence/approvals/act_g14_001/resolve",
            headers={**admin_hdrs, "X-Idempotency-Key": "idem-g14-001"},
            json={"approved": True, "reason": "Reenvío repetido"},
        )
        assert res_dup.status_code == 200 and res_dup.json()["deduplicated"] is True

        del_resp = client.get("/v1/intelligence/deletions", headers=admin_hdrs)
        assert del_resp.status_code == 200
        assert del_resp.json()["deletions"][0]["verified_clean"] is True
        assert "tok_hector_admin" not in del_resp.text

        # 3) Benchmark bench_cockpit_ui_v1 (20 iteraciones calientes por endpoint)
        bench_runs = 20
        timings: Dict[str, List[float]] = {
            "sse_fast_direct": [],
            "sse_deliberative_7p": [],
            "get_budget": [],
            "get_approvals": [],
            "get_deletions": [],
        }

        for _ in range(bench_runs):
            t0 = time.perf_counter()
            r = client.post(
                "/v1/intelligence/chat/stream",
                headers=admin_hdrs,
                json={
                    "messages": [{"role": "user", "content": "ping"}],
                    "privacy_scope": "LOCAL_ONLY",
                    "route_name": "FAST_DIRECT",
                },
            )
            assert r.status_code == 200
            timings["sse_fast_direct"].append((time.perf_counter() - t0) * 1000.0)

            t0 = time.perf_counter()
            r = client.post(
                "/v1/intelligence/chat/stream",
                headers=admin_hdrs,
                json={
                    "messages": [{"role": "user", "content": "delib"}],
                    "privacy_scope": "LOCAL_ONLY",
                    "route_name": "DELIBERATIVE_7_PHASE",
                },
            )
            assert r.status_code == 200
            timings["sse_deliberative_7p"].append((time.perf_counter() - t0) * 1000.0)

            t0 = time.perf_counter()
            assert client.get("/v1/intelligence/budget", headers=admin_hdrs).status_code == 200
            timings["get_budget"].append((time.perf_counter() - t0) * 1000.0)

            t0 = time.perf_counter()
            assert client.get("/v1/intelligence/approvals", headers=admin_hdrs).status_code == 200
            timings["get_approvals"].append((time.perf_counter() - t0) * 1000.0)

            t0 = time.perf_counter()
            assert client.get("/v1/intelligence/deletions", headers=admin_hdrs).status_code == 200
            timings["get_deletions"].append((time.perf_counter() - t0) * 1000.0)

        print("\n=== BENCHMARK REAL bench_cockpit_ui_v1 (JARVIS_AUTH_ENABLED=true, 20 corridas/endpoint) ===")
        for key, vals in timings.items():
            p50 = _percentile(vals, 50)
            p95 = _percentile(vals, 95)
            print(f"  [{key:<20}] runs={bench_runs} | P50={p50:>7.3f}ms | P95={p95:>7.3f}ms")
            assert p95 < 250.0, f"Latencia P95 excesiva en {key}: {p95}ms"
        print("=== STATUS=PASS ===")
    finally:
        register_intelligence_gateway(None)
        register_cockpit_service(None)
        app.dependency_overrides.pop(get_container, None)
