"""
Pruebas E2E Omnicanal, Skills Declarativas (7 built-in), MCP Bidireccional,
Confirmación Granular ADR-002 y Endpoints Gateway + CLI.
"""

import json
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List

import httpx
from fastapi.testclient import TestClient

from jarvis.__main__ import build_parser
from jarvis.agents.capabilities.gdrive_capability import GoogleDriveCapability
from jarvis.agents.capabilities.gmail_capability import GmailCapability
from jarvis.agents.capabilities.whatsapp_capability import WhatsAppSendCapability
from jarvis.agents.contracts import AgentTaskRequest, ExecutionContext
from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.container import DependencyContainer
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.gateway.api import app, get_container
from jarvis.gateway.proactive_monitor import ProactiveOmnichannelMonitor
from jarvis.gateway.whatsapp_adapter import WhatsAppChannelAdapter, WhatsAppInboundMessageRequest
from jarvis.mcp import JarvisMCPServer, MCPRegistry
from jarvis.memory.contracts import MemoryQuery, MemoryType
from jarvis.skills import SkillLoader


EXPECTED_BUILTIN_SKILLS = {
    "workspace-code-auditor",
    "obsidian-second-brain",
    "sre-diagnostics",
    "research-synthesizer",
    "gmail-assistant",
    "gdrive-knowledge",
    "whatsapp-copilot",
}


class _StubWhatsAppTransport:
    def __init__(self) -> None:
        self.sent: List[Dict[str, Any]] = []

    def send(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        self.sent.append(dict(payload))
        return {"status": "sent", "id": f"wa_{len(self.sent)}"}


def _make_real_container(tmp_path: Path, prefix: str = "omni") -> DependencyContainer:
    config = SystemConfiguration(
        environment="test",
        infrastructure_mode="real",
        llm_provider="mock",
        db_path=str(tmp_path / f"{prefix}_events.db"),
        vector_db_path=str(tmp_path / f"{prefix}_vectors.db"),
        telemetry_db_path=str(tmp_path / f"{prefix}_telemetry.db"),
    )
    return DependencyContainer.build_default(config)


def _wait_mission_status(
    client: TestClient,
    mission_id: str,
    headers: Dict[str, str],
    target_statuses: set,
    timeout: float = 8.0,
) -> Dict[str, Any]:
    deadline = time.time() + timeout
    last_body: Dict[str, Any] = {}
    while time.time() < deadline:
        resp = client.get(f"/api/v1/missions/{mission_id}", headers=headers)
        if resp.status_code == 200:
            last_body = resp.json()
            if last_body.get("status") in target_statuses:
                return last_body
        time.sleep(0.05)
    raise AssertionError(
        f"Misión {mission_id} no alcanzó {target_statuses}; último estado: {last_body}"
    )


def test_builtin_7_skills_load_and_target_preserves_output(tmp_path, monkeypatch):
    """Carga las 7 skills declarativas oficiales y preserva su salida real en misión --target."""
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "false")
    skills_dir = Path("skills").resolve()
    loader = SkillLoader()
    specs = loader.load_directory(str(skills_dir))
    names = {s.name for s in specs}
    assert EXPECTED_BUILTIN_SKILLS.issubset(names)

    ws_id = f"ws_skills_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    monkeypatch.setenv("JARVIS_SKILLS_DIR", str(skills_dir))
    container = _make_real_container(tmp_path, "skills")

    app.dependency_overrides[get_container] = lambda: container
    try:
        with TestClient(app) as client:
            res = client.post(
                "/api/v1/missions",
                json={
                    "intent": "Diagnóstico rápido del estado SRE usando skill:sre-diagnostics",
                },
                headers={"X-Workspace-ID": ws_id},
            )
            assert res.status_code == 202
            mid = res.json()["correlation_id"]
            body = _wait_mission_status(client, mid, {"X-Workspace-ID": ws_id}, {"COMPLETED", "FAILED"})
            assert body["status"] == "COMPLETED"
            list_resp = client.get("/api/v1/missions", headers={"X-Workspace-ID": ws_id})
            assert list_resp.status_code == 200
            mission_row = next(m for m in list_resp.json()["missions"] if m["mission_id"] == mid)
            assert mission_row.get("last_output")
    finally:
        app.dependency_overrides.clear()
        container.shutdown_resources()
        WorkspaceRegistry.unregister(ws_id)


def test_jarvis_mcp_server_protocol_and_registry_stdio_spawn(tmp_path):
    """Verifica JarvisMCPServer JSON-RPC 2.0, anti-traversal y spawn real stdio desde mcp_servers.json."""
    ws_root = Path.cwd().resolve()
    vec_db = tmp_path / "mcp_vec.db"
    ws_id = f"ws_mcp_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)

    container = _make_real_container(tmp_path, "mcp")
    try:
        mem = container.resolve("MemoryEngine")
        mem.evaluate_and_store(
            workspace_id=ws_id,
            content="Procedimiento SRE: revisar /readyz y PersistentEventStore WAL.",
            proposed_type=MemoryType.SEMANTIC,
        )

        srv = JarvisMCPServer(
            workspace_id=ws_id,
            workspace_root=str(ws_root),
            skills_dir=str(ws_root / "skills"),
            vector_db_path=str(vec_db),
            memory_engine=mem,
        )

        init_resp = srv.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        assert init_resp is not None
        assert init_resp["result"]["protocolVersion"] == JarvisMCPServer.PROTOCOL_VERSION

        tools_resp = srv.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        tool_names = {t["name"] for t in tools_resp["result"]["tools"]}
        assert {
            "jarvis_system_health",
            "jarvis_list_skills",
            "jarvis_search_memory",
            "jarvis_workspace_search",
        }.issubset(tool_names)

        health = srv.handle_request(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "jarvis_system_health", "arguments": {}},
            }
        )
        assert health["result"]["isError"] is False
        health_json = json.loads(health["result"]["content"][0]["text"])
        assert health_json["skills_loaded"] >= 7

        sk_list = srv.handle_request(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "jarvis_list_skills", "arguments": {}},
            }
        )
        assert "whatsapp-copilot" in sk_list["result"]["content"][0]["text"]

        mem_hit = srv.handle_request(
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "jarvis_search_memory", "arguments": {"query": "PersistentEventStore"}},
            }
        )
        assert "PersistentEventStore" in mem_hit["result"]["content"][0]["text"]

        ws_hit = srv.handle_request(
            {
                "jsonrpc": "2.0",
                "id": 6,
                "method": "tools/call",
                "params": {
                    "name": "jarvis_workspace_search",
                    "arguments": {"query": "mcp_servers", "subpath": "config"},
                },
            }
        )
        assert "mcp_servers.json" in ws_hit["result"]["content"][0]["text"]

        traversal = srv.handle_request(
            {
                "jsonrpc": "2.0",
                "id": 7,
                "method": "tools/call",
                "params": {
                    "name": "jarvis_workspace_search",
                    "arguments": {"query": "etc", "subpath": "../../"},
                },
            }
        )
        assert traversal["result"]["isError"] is True

        res_list = srv.handle_request({"jsonrpc": "2.0", "id": 8, "method": "resources/list", "params": {}})
        uris = [r["uri"] for r in res_list["result"]["resources"]]
        expected_uri = f"jarvis://workspace/{ws_id}/skills"
        assert expected_uri in uris

        res_read = srv.handle_request(
            {
                "jsonrpc": "2.0",
                "id": 9,
                "method": "resources/read",
                "params": {"uri": expected_uri},
            }
        )
        assert "gmail-assistant" in res_read["result"]["contents"][0]["text"]
    finally:
        container.shutdown_resources()
        WorkspaceRegistry.unregister(ws_id)

    # Spawn real vía stdio desde config/mcp_servers.json
    reg = MCPRegistry()
    registered_caps: List[Any] = []
    try:
        bridges = reg.load_from_config_file(
            str(ws_root / "config" / "mcp_servers.json"),
            register_capability=registered_caps.append,
            extra_env={
                "PYTHONPATH": str((ws_root / "codigo").resolve()),
                "JARVIS_WORKSPACE_ROOT": str(ws_root),
                "JARVIS_SKILLS_DIR": str((ws_root / "skills").resolve()),
            },
        )
        assert "jarvis_local" in reg.list_servers()
        assert len(bridges) >= 4
        health_bridge = next(b for b in bridges if b.capability_name == "mcp:jarvis_local:jarvis_system_health")
        exec_res = health_bridge.execute(
            AgentTaskRequest(
                task_id="t_mcp_1",
                mission_id="m_mcp_1",
                agent_type=health_bridge.capability_name,
                objective="check health",
                parameters={},
                execution_context=ExecutionContext(workspace_id="default_workspace", user_id="operator"),
            )
        )
        assert exec_res.success is True
        assert exec_res.data.get("provider_name") == "mcp_bridge"
        assert "jarvis-mcp-server" in exec_res.output_text
    finally:
        reg.close()


def test_gmail_capability_rest_and_granular_adr002(monkeypatch):
    """GmailCapability: lectura sin confirmación vs send/reply con ADR-002 sobre httpx.MockTransport."""
    monkeypatch.setenv("GMAIL_ACCESS_TOKEN", "test_gmail_tok")
    captured_posts: List[Dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if request.method == "GET" and url.endswith("/messages?q=is%3Aunread&maxResults=10"):
            return httpx.Response(200, json={"messages": [{"id": "m1"}]})
        if request.method == "GET" and "/messages/m1?format=metadata" in url:
            return httpx.Response(
                200,
                json={
                    "id": "m1",
                    "threadId": "th1",
                    "snippet": "Factura urgente vencida",
                    "payload": {
                        "headers": [
                            {"name": "From", "value": "finanzas@acme.test"},
                            {"name": "Subject", "value": "URGENTE Factura 402"},
                        ]
                    },
                },
            )
        if request.method == "POST" and url.endswith("/messages/send"):
            captured_posts.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(200, json={"id": "sent_1", "threadId": "th1"})
        return httpx.Response(404, json={"error": f"unexpected {request.method} {url}"})

    cap = GmailCapability(transport=httpx.MockTransport(handler))
    ctx = ExecutionContext(workspace_id="default_workspace", user_id="operator")

    read_req = AgentTaskRequest(
        task_id="t_gm_r",
        mission_id="m_gm",
        agent_type="GMAIL_CAPABILITY",
        objective="Leer no leídos",
        parameters={"action": "list_unread"},
        execution_context=ctx,
    )
    assert cap.confirmation_required(read_req) is False
    read_res = cap.execute(read_req)
    assert read_res.success is True
    assert "URGENTE Factura 402" in read_res.output_text

    send_req = AgentTaskRequest(
        task_id="t_gm_w",
        mission_id="m_gm",
        agent_type="GMAIL_CAPABILITY",
        objective="Enviar respuesta",
        parameters={"action": "send_email", "to": "cliente@acme.test", "subject": "Re: 402", "body": "Confirmado"},
        execution_context=ctx,
    )
    assert cap.confirmation_required(send_req) is True
    assert cap.required_permissions(send_req) == ("execute", "write")
    send_res = cap.execute(send_req)
    assert send_res.success is True
    assert len(captured_posts) == 1 and "raw" in captured_posts[0]


def test_gdrive_capability_fts5_sync_and_adr002(tmp_path, monkeypatch):
    """GoogleDriveCapability: search/read sin confirmación, sync a MemoryEngine FTS5 y upload ADR-002."""
    monkeypatch.setenv("GDRIVE_ACCESS_TOKEN", "test_drive_tok")
    ws_id = f"ws_gdrive_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    container = _make_real_container(tmp_path, "gdrive")
    try:
        mem = container.resolve("MemoryEngine")

        def handler(request: httpx.Request) -> httpx.Response:
            url = str(request.url)
            if request.method == "GET" and "q=%27folder_kb%27+in+parents" in url:
                return httpx.Response(
                    200,
                    json={
                        "files": [
                            {
                                "id": "doc_1",
                                "name": "Politica_Precios_2026.txt",
                                "mimeType": "text/plain",
                            }
                        ]
                    },
                )
            if request.method == "GET" and "/files/doc_1?alt=media" in url:
                return httpx.Response(
                    200,
                    text="La licencia enterprise anual tiene un costo de 2400 USD con soporte 24/7.",
                )
            if request.method == "POST" and url.endswith("/drive/v3/files"):
                return httpx.Response(200, json={"id": "up_1", "name": "reporte.txt"})
            if request.method == "PATCH" and "/upload/drive/v3/files/up_1?uploadType=media" in url:
                return httpx.Response(200, json={"id": "up_1", "name": "reporte.txt"})
            return httpx.Response(404, json={"error": f"unexpected {request.method} {url}"})

        cap = GoogleDriveCapability(memory_engine=mem, transport=httpx.MockTransport(handler))
        ctx = ExecutionContext(workspace_id=ws_id, user_id="operator")

        sync_req = AgentTaskRequest(
            task_id="t_gd_sync",
            mission_id="m_gd",
            agent_type="GDRIVE_CAPABILITY",
            objective="Sincronizar KB Drive",
            parameters={"action": "sync_knowledge_folder", "folder_id": "folder_kb"},
            execution_context=ctx,
        )
        assert cap.confirmation_required(sync_req) is False
        sync_res = cap.execute(sync_req)
        assert sync_res.success is True
        assert sync_res.data["indexed_chunks"] >= 1

        hits = mem.query_context(
            MemoryQuery(query_text="enterprise", workspace_id=ws_id, limit=5)
        )
        assert any("2400 USD" in it.content for it in hits.items)

        up_req = AgentTaskRequest(
            task_id="t_gd_up",
            mission_id="m_gd",
            agent_type="GDRIVE_CAPABILITY",
            objective="Subir reporte",
            parameters={"action": "upload_file", "name": "reporte.txt", "content": "OK"},
            execution_context=ctx,
        )
        assert cap.confirmation_required(up_req) is True
        up_res = cap.execute(up_req)
        assert up_res.success is True
    finally:
        container.shutdown_resources()
        WorkspaceRegistry.unregister(ws_id)


def test_whatsapp_tiers_copilot_and_proactive_monitor(tmp_path):
    """Prueba WhatsAppSendCapability, 3 tiers (OWNER/WHITELIST/COPILOT) y ProactiveOmnichannelMonitor."""
    ws_id = f"ws_wa_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    container = _make_real_container(tmp_path, "wa_proactive")
    try:
        mem = container.resolve("MemoryEngine")
        mem.evaluate_and_store(
            workspace_id=ws_id,
            content="Horario de soporte técnico: lunes a viernes de 09:00 a 18:00.",
            proposed_type=MemoryType.SEMANTIC,
        )
        llm = container.resolve("ModelRouter")

        wa_transport = _StubWhatsAppTransport()
        wa_cap = WhatsAppSendCapability(transport=wa_transport, owner_phone="5215500000001")

        # 1. Confirmación selectiva en WhatsAppSendCapability
        assert (
            wa_cap.confirmation_required(
                AgentTaskRequest(
                    task_id="w1",
                    mission_id="m1",
                    agent_type="WHATSAPP_CAPABILITY",
                    objective="notificar owner",
                    parameters={"to": "+52 1 55 0000 0001", "message": "alerta"},
                    execution_context=ExecutionContext(workspace_id=ws_id, user_id="operator"),
                )
            )
            is False
        )
        assert (
            wa_cap.confirmation_required(
                AgentTaskRequest(
                    task_id="w2",
                    mission_id="m2",
                    agent_type="WHATSAPP_CAPABILITY",
                    objective="enviar cliente",
                    parameters={"to": "5215599998888", "message": "hola"},
                    execution_context=ExecutionContext(workspace_id=ws_id, user_id="operator"),
                )
            )
            is True
        )

        adapter = WhatsAppChannelAdapter(
            gateway_engine=container.resolve("GatewayEngine"),
            core_engine=container.resolve("CoreEngine"),
            whatsapp_capability=wa_cap,
            memory_engine=mem,
            llm_adapter=llm,
            owner_phone="5215500000001",
            whitelist_phones=["5215511112222"],
            copilot_default=True,
            knowledge_workspace_id=ws_id,
        )

        # Parseo Baileys + Meta Cloud API
        meta_reqs = adapter.parse_webhook_payload(
            {
                "entry": [
                    {
                        "changes": [
                            {
                                "value": {
                                    "contacts": [{"wa_id": "5215533334444", "profile": {"name": "Cliente Externo"}}],
                                    "messages": [{"id": "wamid.1", "from": "5215533334444", "text": {"body": "¿Tienen horario de soporte?"}}],
                                }
                            }
                        ]
                    }
                ]
            },
            default_workspace_id=ws_id,
        )
        assert len(meta_reqs) == 1

        # 2. Tier COPILOT (desconocido): crea borrador pendiente y notifica al Owner
        cop_res = adapter.process_inbound(meta_reqs[0], auto_send=True)
        assert cop_res.tier == "COPILOT"
        assert cop_res.pending_item_id is not None
        assert len(adapter.list_pending()) == 1

        # 3. Tier OWNER aprobando con "SI <item_id>" -> envía borrador al remitente original
        approve_res = adapter.process_inbound(
            WhatsAppInboundMessageRequest(
                sender_phone="5215500000001@s.whatsapp.net",
                text=f"SI {cop_res.pending_item_id}",
                workspace_id=ws_id,
            ),
            auto_send=True,
        )
        assert approve_res.tier == "OWNER"
        assert len(adapter.list_pending()) == 0
        assert any(msg["to"] == "5215533334444" for msg in wa_transport.sent)

        # 4. Tier WHITELIST: respuesta automática apoyada en memoria FTS5
        wl_res = adapter.process_inbound(
            WhatsAppInboundMessageRequest(
                sender_phone="5215511112222",
                text="Cuál es el horario de soporte",
                workspace_id=ws_id,
            ),
            auto_send=True,
        )
        assert wl_res.tier == "WHITELIST"
        assert wl_res.sent_via_bridge is True
        assert any("09:00 a 18:00" in h for h in wl_res.knowledge_hits)

        # 5. ProactiveOmnichannelMonitor (Gmail + Drive -> alerta WhatsApp al Owner)
        class _FakeGmailClient:
            def list_messages(self, query="is:unread", max_results=10):
                return [
                    {
                        "id": "gm_u1",
                        "from": "ceo@acme.test",
                        "subject": "URGENTE Revisión contrato",
                        "snippet": "Por favor revisar hoy",
                        "is_urgent": True,
                    }
                ]

        class _FakeDriveClient:
            def list_folder_documents(self, folder_id="kb"):
                return [{"id": "d_pro", "name": "SLA.txt", "content": "SLA garantía 99.9% uptime."}]

        gmail_cap = GmailCapability(client=_FakeGmailClient())
        drive_cap = GoogleDriveCapability(client=_FakeDriveClient(), memory_engine=mem)
        monitor = ProactiveOmnichannelMonitor(
            gmail_capability=gmail_cap,
            gdrive_capability=drive_cap,
            whatsapp_adapter=adapter,
            workspace_id=ws_id,
            drive_folder_id="kb",
        )
        cycle = monitor.run_cycle()
        assert cycle.unread_emails_count == 1
        assert cycle.urgent_emails_count == 1
        assert cycle.drive_chunks_synced >= 1
        assert cycle.owner_notified is True
        assert "URGENTE" in cycle.alert_text
    finally:
        container.shutdown_resources()
        WorkspaceRegistry.unregister(ws_id)


def test_omnichannel_gateway_endpoints_rbac_protected(tmp_path, monkeypatch):
    """Valida rutas /channels/whatsapp/*, /integrations/omnicanal/check y /system/status con AUTH=true y HMAC."""
    import hashlib
    import hmac
    import json

    tok = "test-operator-token-9f99-strong"
    wa_secret = "test-wa-bridge-secret-32bytes-ok!"
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "true")
    monkeypatch.setenv("JARVIS_API_TOKEN", tok)
    monkeypatch.setenv("JARVIS_WA_BRIDGE_SECRET", wa_secret)
    monkeypatch.setenv("JARVIS_SKILLS_DIR", str(Path("skills").resolve()))

    ws_id = f"ws_gw_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    container = _make_real_container(tmp_path, "gw_omni")
    headers = {"Authorization": f"Bearer {tok}", "X-Workspace-ID": ws_id}

    app.dependency_overrides[get_container] = lambda: container
    try:
        with TestClient(app) as client:
            # Fail-closed 401 sin Bearer token
            unauth = client.get("/api/v1/channels/whatsapp/status", headers={"X-Workspace-ID": ws_id})
            assert unauth.status_code == 401

            # /api/v1/system/status incluye skills (7), capabilities y resumen omnicanal
            st = client.get("/api/v1/system/status", headers=headers)
            assert st.status_code == 200
            st_body = st.json()
            assert len(st_body["skills"]) >= 7
            assert "GMAIL_CAPABILITY" in st_body["capabilities"]
            assert "GDRIVE_CAPABILITY" in st_body["capabilities"]
            assert "WHATSAPP_CAPABILITY" in st_body["capabilities"]
            assert "omnichannel" in st_body

            # Configurar política WhatsApp
            pol = client.post(
                "/api/v1/channels/whatsapp/policy",
                json={
                    "owner_phone": "5215500000001",
                    "whitelist_phones": ["5215511112222"],
                    "copilot_default": True,
                },
                headers=headers,
            )
            assert pol.status_code == 200
            assert pol.json()["policy"]["owner_phone"] == "5215500000001"

            # Webhook entrante Baileys firmado con HMAC-SHA256 -> genera ticket COPILOT pendiente
            wh_payload = {
                "source": "baileys",
                "sender_phone": "5215588887777",
                "sender_name": "Prospecto",
                "text": "Hola, quiero cotización por favor",
                "workspace_id": ws_id,
            }
            raw_wh = json.dumps(wh_payload).encode("utf-8")
            ts_wh = str(int(time.time()))
            sig_wh = "sha256=" + hmac.new(
                wa_secret.encode("utf-8"),
                f"{ts_wh}.".encode("utf-8") + raw_wh,
                hashlib.sha256,
            ).hexdigest()
            wh_headers = {
                **headers,
                "Content-Type": "application/json",
                "X-Jarvis-Webhook-Timestamp": ts_wh,
                "X-Jarvis-Webhook-Signature": sig_wh,
            }
            wh = client.post(
                "/api/v1/channels/whatsapp/webhook?auto_send=false",
                content=raw_wh,
                headers=wh_headers,
            )
            assert wh.status_code == 200
            wh_body = wh.json()
            assert wh_body["processed"] == 1
            item_id = wh_body["results"][0]["pending_item_id"]
            assert item_id

            # Consultar estado y decidir rechazo desde consola
            wa_st = client.get("/api/v1/channels/whatsapp/status", headers=headers)
            assert wa_st.status_code == 200
            assert wa_st.json()["pending_count"] == 1

            dec = client.post(
                f"/api/v1/channels/whatsapp/pending/{item_id}/decision",
                json={"approved": False, "reason": "Rechazo de prueba", "auto_send": False},
                headers=headers,
            )
            assert dec.status_code == 200
            assert dec.json()["pending"] == []

            # Disparar monitor proactivo bajo demanda (degrada seguro sin tokens externos)
            chk = client.post(
                "/api/v1/integrations/omnicanal/check",
                json={"gmail_query": "is:unread", "notify_owner": False},
                headers=headers,
            )
            assert chk.status_code == 200
            assert "checked_at" in chk.json()
    finally:
        app.dependency_overrides.clear()
        container.shutdown_resources()
        WorkspaceRegistry.unregister(ws_id)


def test_cli_parser_supports_target_and_mcp_serve():
    """Verifica subcomandos --target en mission/chat y mcp-serve en el CLI."""
    parser = build_parser()
    m_args = parser.parse_args(["mission", "--intent", "Analiza repo", "--target", "skill:sre-diagnostics"])
    assert m_args.command == "mission"
    assert m_args.target == "skill:sre-diagnostics"

    c_args = parser.parse_args(["chat", "--target", "mcp:jarvis_local:jarvis_system_health"])
    assert c_args.command == "chat"
    assert c_args.target == "mcp:jarvis_local:jarvis_system_health"

    mcp_args = parser.parse_args(["mcp-serve", "--workspace", "ws_demo"])
    assert mcp_args.command == "mcp-serve"
    assert mcp_args.workspace == "ws_demo"
