"""Pruebas focalizadas de Fase 4: integraciones reales, riesgo, recordatorios, voz dual y proactividad."""

import base64
import json
from pathlib import Path
import time
from typing import Any, Dict, Iterator, List, Optional, Sequence
import httpx
from fastapi.testclient import TestClient

from jarvis.adapters.base import BaseLLMAdapter
from jarvis.adapters.contracts import LLMRequest, LLMResponse, StreamChunkEvent, ToolCallRequest
from jarvis.agents.capabilities.gdrive_capability import GoogleDriveCapability
from jarvis.agents.capabilities.obsidian import ObsidianCapability, resolve_default_obsidian_vault
from jarvis.agents.contracts import AgentTaskRequest, ExecutionContext
from jarvis.agents.desktop_tools.contracts import RiskLevel
from jarvis.agents.integration_tools import IntegrationToolRegistry
from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.constitution_validator import ConstitutionValidator
from jarvis.bootstrap.container import DependencyContainer
from jarvis.core.hub_agent import HubAgentService, HubToolExecutionResult, HubToolSpec
from jarvis.core.unified_approvals import UnifiedApprovalService
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.gateway import api as gateway_api
from jarvis.gateway.proactive_monitor import NotificationStore
from jarvis.memory.conversation_store import ConversationStore


def test_gdrive_write_operations_create_move_delete(monkeypatch) -> None:
    monkeypatch.setenv("GDRIVE_ACCESS_TOKEN", "ya29.test-token")
    seen_requests: List[Dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        seen_requests.append({"method": request.method, "url": str(request.url), "body": body})
        if request.method == "POST" and request.url.path.endswith("/files"):
            return httpx.Response(
                200,
                json={"id": "fld_new_001", "name": body.get("name", "Carpeta"), "webViewLink": "https://drive/fld_new_001"},
            )
        if request.method == "GET" and "/files/file_123" in request.url.path:
            return httpx.Response(200, json={"id": "file_123", "parents": ["old_parent_1"]})
        if request.method == "PATCH" and "/files/file_123" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "id": "file_123",
                    "name": "archivo.txt",
                    "parents": [request.url.params.get("addParents", "root")],
                    "trashed": bool((body or {}).get("trashed", False)),
                },
            )
        return httpx.Response(404, json={"error": "not mocked"})

    cap = GoogleDriveCapability(transport=httpx.MockTransport(_handler))

    res_create = cap.execute(
        AgentTaskRequest(
            task_id="gd_1",
            mission_id="m_gd",
            agent_type="GDRIVE_CAPABILITY",
            objective="Crear carpeta",
            execution_context=ExecutionContext(workspace_id="default_workspace", user_id="hector"),
            parameters={"action": "create_folder", "name": "Facturas 2026", "parent_id": "root"},
        )
    )
    assert res_create.success is True
    assert res_create.data["folder"]["id"] == "fld_new_001"
    assert seen_requests[0]["body"]["mimeType"] == "application/vnd.google-apps.folder"

    res_move = cap.execute(
        AgentTaskRequest(
            task_id="gd_2",
            mission_id="m_gd",
            agent_type="GDRIVE_CAPABILITY",
            objective="Mover archivo",
            execution_context=ExecutionContext(workspace_id="default_workspace", user_id="hector"),
            parameters={"action": "move_file", "file_id": "file_123", "new_parent_id": "fld_new_001"},
        )
    )
    assert res_move.success is True
    patch_move = [r for r in seen_requests if r["method"] == "PATCH"][0]
    assert "addParents=fld_new_001" in patch_move["url"]
    assert "removeParents=old_parent_1" in patch_move["url"]

    res_del = cap.execute(
        AgentTaskRequest(
            task_id="gd_3",
            mission_id="m_gd",
            agent_type="GDRIVE_CAPABILITY",
            objective="Enviar a papelera",
            execution_context=ExecutionContext(workspace_id="default_workspace", user_id="hector"),
            parameters={"action": "delete_file", "file_id": "file_123"},
        )
    )
    assert res_del.success is True
    assert res_del.data["trashed"] is True
    patch_del = [r for r in seen_requests if r["method"] == "PATCH"][1]
    assert patch_del["body"] == {"trashed": True}


def test_obsidian_windows_vault_and_overwrite_risk(tmp_path: Path, monkeypatch) -> None:
    vault = tmp_path / "ObsidianVault"
    monkeypatch.setenv("JARVIS_OBSIDIAN_VAULT_PATH", str(vault))
    resolved = resolve_default_obsidian_vault()
    assert resolved == vault.resolve()

    cap = ObsidianCapability()
    registry = IntegrationToolRegistry(obsidian_capability=cap)

    create_res = registry.execute(
        "obsidian_write_note",
        {"relative_path": "proyectos/jarvis.md", "content": "# Plan\nPrimer punto.", "mode": "create_or_append"},
        workspace_id="default_workspace",
        user_id="hector",
    )
    assert create_res.ok is True
    assert registry.evaluate_risk("obsidian_write_note", {"relative_path": "proyectos/jarvis.md", "mode": "append"}) == RiskLevel.SAFE
    assert registry.evaluate_risk("obsidian_write_note", {"relative_path": "proyectos/jarvis.md", "mode": "overwrite"}) == RiskLevel.CONFIRM

    notes_res = registry.execute("obsidian_list_notes", {}, workspace_id="default_workspace", user_id="hector")
    assert notes_res.ok is True
    assert "proyectos/jarvis.md" in notes_res.output_text

    search_res = registry.execute("obsidian_search_notes", {"query": "Primer punto"}, workspace_id="default_workspace", user_id="hector")
    assert search_res.ok is True
    assert "proyectos/jarvis.md" in search_res.output_text

    read_res = registry.execute("obsidian_read_note", {"relative_path": "proyectos/jarvis.md"}, workspace_id="default_workspace", user_id="hector")
    assert read_res.ok is True
    assert "Primer punto" in read_res.output_text


def test_integration_tools_risk_traffic_light_and_reminders(tmp_path: Path) -> None:
    store = NotificationStore(db_path=str(tmp_path / "notifications.db"))
    registry = IntegrationToolRegistry(
        notification_store=store,
        owner_phone="+52 55 1234 5678",
    )
    try:
        assert registry.evaluate_risk("gmail_search", {"query": "facturas"}) == RiskLevel.SAFE
        assert registry.evaluate_risk("gmail_send", {"to": "alguien@ejemplo.com", "subject": "Hola", "body": "x"}) == RiskLevel.CONFIRM
        assert registry.evaluate_risk("whatsapp_send_message", {"to": "+52 55 9999 0000", "message": "Hola"}) == RiskLevel.CONFIRM
        assert registry.evaluate_risk("whatsapp_send_message", {"to": "525512345678", "message": "Nota"}) == RiskLevel.SAFE
        assert registry.evaluate_risk("gdrive_move_or_delete", {"action": "delete_file", "file_id": "abc"}) == RiskLevel.CONFIRM

        due_past = time.time() - 5.0
        rem_res = registry.execute(
            "reminders_create",
            {"title": "Revisar correo urgente", "due_at_iso_or_minutes": due_past},
            workspace_id="default_workspace",
            user_id="hector",
        )
        assert rem_res.ok is True

        list_res = registry.execute(
            "reminders_list",
            {"status": "PENDING"},
            workspace_id="default_workspace",
            user_id="hector",
        )
        assert list_res.ok is True
        assert "Revisar correo urgente" in list_res.output_text

        fired = store.trigger_due_reminders(workspace_id="default_workspace")
        assert len(fired) == 1
        assert "Revisar correo urgente" in fired[0].message

        notif_id = fired[0].id
        acked = store.ack_notification(notif_id, workspace_id="default_workspace")
        assert acked is not None and acked.acked is True
        assert len(store.list_notifications(workspace_id="default_workspace", include_acked=False)) == 0
    finally:
        store.close()


class _VoiceScriptedLLM(BaseLLMAdapter):
    def __init__(self) -> None:
        super().__init__(provider_name="scripted", default_model="test")
        self._turn = 0

    def generate(self, request: LLMRequest) -> LLMResponse:
        raise NotImplementedError("Use generate_stream_events")

    def generate_stream_events(self, request: LLMRequest) -> Iterator[StreamChunkEvent]:
        self._turn += 1
        if self._turn == 1:
            yield StreamChunkEvent(
                kind="tool_calls",
                tool_calls=(
                    ToolCallRequest(
                        call_id="call_rem_1",
                        name="reminders_create",
                        arguments={"title": "Llamar a contador", "due_at_iso_or_minutes": time.time() - 2.0},
                    ),
                ),
                provider_name="scripted",
                model_name="test",
            )
            yield StreamChunkEvent(kind="done", provider_name="scripted", model_name="test")
        else:
            yield StreamChunkEvent(
                kind="token",
                text="Listo Héctor, creé el recordatorio para llamar a tu contador.",
                provider_name="scripted",
                model_name="test",
            )
            yield StreamChunkEvent(kind="done", provider_name="scripted", model_name="test")


def test_phase4_api_oauth_whatsapp_qr_notifications_and_voice_turn(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("JARVIS_INFRA_MODE", "mock")
    monkeypatch.setenv("JARVIS_PERSONAL_LOCAL_MODE", "true")
    monkeypatch.setenv("JARVIS_CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000")
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-client-id")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test-client-secret")
    monkeypatch.setenv("JARVIS_WA_BRIDGE_URL", "http://127.0.0.1:8095")

    cfg = SystemConfiguration(
        infrastructure_mode="mock",
        personal_local_mode=True,
        db_path=str(tmp_path / "events.db"),
    )
    container = DependencyContainer.build_default(cfg)
    notif_store = NotificationStore(db_path=str(tmp_path / "hub_notifications.db"))
    container.register_instance("NotificationStore", notif_store)

    conv_store = ConversationStore(db_path=str(tmp_path / "hub_conv.db"))
    approvals = UnifiedApprovalService(db_path=str(tmp_path / "hub_apr.db"))
    integ_registry = IntegrationToolRegistry(notification_store=notif_store)

    class _SimpleCatalog:
        def list_tool_specs(self) -> Sequence[HubToolSpec]:
            return [
                HubToolSpec(
                    name=s.name,
                    description=s.description,
                    parameters_schema=dict(s.parameters_schema),
                    risk_level=s.risk_level.value,
                    summary_template=s.summary_template,
                )
                for s in integ_registry.list_specs()
            ]

        def get_tool_spec(self, name: str) -> Optional[HubToolSpec]:
            s = integ_registry.get_spec(name)
            if s is None:
                return None
            return HubToolSpec(
                name=s.name,
                description=s.description,
                parameters_schema=dict(s.parameters_schema),
                risk_level=s.risk_level.value,
                summary_template=s.summary_template,
            )

        def evaluate_risk(self, name: str, arguments: dict) -> Optional[str]:
            return integ_registry.evaluate_risk(name, arguments).value

        def execute_tool(
            self, name: str, arguments: dict, workspace_id: str, user_id: str, session_id: str
        ) -> HubToolExecutionResult:
            res = integ_registry.execute(name, arguments, workspace_id=workspace_id, user_id=user_id, confirmed=True)
            return HubToolExecutionResult(success=res.ok, output=res.output_text, data=dict(res.data or {}), error=res.error)

    hub = HubAgentService(
        llm_adapter=_VoiceScriptedLLM(),
        history_store=conv_store,
        approval_service=approvals,
        tool_catalog=_SimpleCatalog(),
        titles_db_path=str(tmp_path / "hub_titles.db"),
    )

    class _FakeResp:
        def __init__(self, status_code: int, payload: Dict[str, Any]) -> None:
            self.status_code = status_code
            self._payload = payload
            self.content = json.dumps(payload).encode("utf-8")

        def json(self) -> Dict[str, Any]:
            return self._payload

    monkeypatch.setattr(
        httpx,
        "get",
        lambda url, **kwargs: _FakeResp(
            200,
            {"status": "ok", "bridge_status": "qr", "connected": False, "qr_data_url": "data:image/png;base64,FAKEQR"},
        ),
    )

    oauth_mgr = container.resolve("GoogleOAuthManager")
    monkeypatch.setattr(
        oauth_mgr,
        "handle_callback",
        lambda code, state: {"connected_email": "hector@example.com", "workspace_id": "default_workspace"},
    )

    WorkspaceRegistry.register("default_workspace")
    gateway_api.app.dependency_overrides[gateway_api.get_container] = lambda: container
    gateway_api.register_hub_agent_service(hub)
    gateway_api.register_unified_approval_service(approvals)
    try:
        with TestClient(gateway_api.app) as client:
            # 1. OAuth exact initiating origin (127.0.0.1:3000 preserved on callback)
            start_resp = client.get(
                "/api/v1/integrations/google/oauth/start",
                headers={"X-Workspace-ID": "default_workspace", "Origin": "http://127.0.0.1:3000"},
            )
            assert start_resp.status_code == 200
            state_val = start_resp.json()["state"]

            cb_resp = client.get(f"/api/v1/integrations/google/oauth/callback?code=authcode&state={state_val}")
            assert cb_resp.status_code == 200
            assert '"http://127.0.0.1:3000"' in cb_resp.text

            # 2. WhatsApp QR in personal_local_mode
            qr_resp = client.get("/api/v1/hub/connections/whatsapp/qr", headers={"X-Workspace-ID": "default_workspace"})
            assert qr_resp.status_code == 200
            qr_json = qr_resp.json()
            assert qr_json["bridge_url"] == "http://127.0.0.1:8095"
            assert qr_json["qr_data_url"] == "data:image/png;base64,FAKEQR"

            # 3. Hub Voice Turn -> HubAgentService + tools + WAV audio response
            voice_resp = client.post(
                "/api/v1/hub/voice/turn",
                headers={"X-Workspace-ID": "default_workspace"},
                json={"transcript_hint": "Recuérdame llamar a contador"},
            )
            assert voice_resp.status_code == 200
            v_json = voice_resp.json()
            assert v_json["transcript"] == "Recuérdame llamar a contador"
            assert "contador" in v_json["reply"].lower()
            assert any(ev.get("tool_name") == "reminders_create" for ev in v_json["tool_events"])
            wav_raw = base64.b64decode(v_json["audio_wav_base64"])
            assert wav_raw.startswith(b"RIFF")

            # 4. Notifications endpoint triggers due reminder and supports ack
            notif_resp = client.get("/api/v1/hub/notifications", headers={"X-Workspace-ID": "default_workspace"})
            assert notif_resp.status_code == 200
            notifs = notif_resp.json()["notifications"]
            assert len(notifs) == 1
            assert "Llamar a contador" in notifs[0]["message"]

            ack_resp = client.post(
                f"/api/v1/hub/notifications/{notifs[0]['id']}/ack",
                headers={"X-Workspace-ID": "default_workspace"},
            )
            assert ack_resp.status_code == 200
            assert ack_resp.json()["notification"]["acknowledged"] is True
    finally:
        gateway_api.app.dependency_overrides.pop(gateway_api.get_container, None)
        gateway_api.register_hub_agent_service(None)
        gateway_api.register_unified_approval_service(None)
        hub.close()
        approvals.close()
        conv_store.close()
        notif_store.close()


def test_constitution_validator_passes_after_phase4() -> None:
    validator = ConstitutionValidator(base_path="codigo")
    report = validator.validate()
    assert report.passed, f"Violations: {report.violations}"
