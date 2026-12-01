"""
Pruebas E2E Fase E: ADR-002 Confirmación Humana (/confirm), bucle ReAct en Agentes,
Skills declarativas (SKILL.md) y Cliente MCP completo (stdio + HTTP JSON-RPC 2.0).
"""

import json
import sys
import time
import uuid
from pathlib import Path
from typing import List
import httpx
from fastapi.testclient import TestClient

from jarvis.adapters.base import BaseLLMAdapter
from jarvis.adapters.contracts import LLMRequest, LLMResponse, ToolCallRequest
from jarvis.agents.contracts import AgentTaskRequest, ExecutionContext
from jarvis.agents.specialized.specialized_agents import ResearchAgent
from jarvis.agents.tools.data_tools import JsonTool
from jarvis.agents.tools.exec_tools import ExecutePythonTool
from jarvis.agents.tool_registry import ToolRegistry
from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.container import DependencyContainer
from jarvis.cognition.engine import CognitiveEngine
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.gateway.api import app, get_container
from jarvis.mcp import MCPClient, MCPRegistry, MCPServerConfig, StreamableHTTPMCPTransport
from jarvis.persistence.sqlite_snapshot_engine import SQLiteSnapshotEngine
from jarvis.skills import SkillExecutionCapability, SkillLoader


def test_adr002_confirm_approve_and_reject_e2e(tmp_path, monkeypatch):
    """E2E ADR-002: ExecutePythonTool pausa en AWAITING_CONFIRMATION -> POST /confirm reanuda o rechaza."""
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "false")
    ws_id = f"ws_adr2_{uuid.uuid4().hex[:6]}"
    other_ws = f"ws_other_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    WorkspaceRegistry.register(other_ws)

    config = SystemConfiguration(
        environment="test",
        infrastructure_mode="real",
        llm_provider="mock",
        db_path=str(tmp_path / "adr2_events.db"),
        vector_db_path=str(tmp_path / "adr2_vectors.db"),
        telemetry_db_path=str(tmp_path / "adr2_telemetry.db"),
    )
    container = DependencyContainer.build_default(config)
    snap_engine = container.resolve("SnapshotEngine")
    assert isinstance(snap_engine, SQLiteSnapshotEngine)

    app.dependency_overrides[get_container] = lambda: container
    try:
        with TestClient(app) as client:
            # 1. Lanzar misión que requiere confirmación humana (ExecutePythonTool)
            res = client.post(
                "/api/v1/missions",
                json={
                    "intent": "Ejecuta script python de validación",
                    "metadata": {"target": "execute_python", "code": "print(6 * 7)"},
                },
                headers={"X-Workspace-ID": ws_id},
            )
            assert res.status_code == 202
            mission_id = res.json()["correlation_id"]

            # Esperar estado AWAITING_CONFIRMATION
            deadline = time.time() + 5.0
            status_val = None
            while time.time() < deadline:
                g = client.get(f"/api/v1/missions/{mission_id}", headers={"X-Workspace-ID": ws_id})
                assert g.status_code == 200
                status_val = g.json()["status"]
                if status_val == "AWAITING_CONFIRMATION":
                    break
                time.sleep(0.05)
            assert status_val == "AWAITING_CONFIRMATION"

            snap = snap_engine.get_latest_snapshot_by_runtime(mission_id)
            assert snap is not None
            assert snap.state_name == "AWAITING_CONFIRMATION"

            # Aislamiento cross-tenant en /confirm -> 403
            cross = client.post(
                f"/api/v1/missions/{mission_id}/confirm",
                json={"approved": True},
                headers={"X-Workspace-ID": other_ws},
            )
            assert cross.status_code == 403

            # Aprobar misión -> reanuda y completa ejecución de ExecutePythonTool
            confirm_ok = client.post(
                f"/api/v1/missions/{mission_id}/confirm",
                json={"approved": True, "reason": "Operador aprobó cálculo"},
                headers={"X-Workspace-ID": ws_id},
            )
            assert confirm_ok.status_code == 200
            assert confirm_ok.json()["status"] == "COMPLETED"

            g_final = client.get(f"/api/v1/missions/{mission_id}", headers={"X-Workspace-ID": ws_id})
            assert g_final.json()["status"] == "COMPLETED"

            # 2. Segunda misión rechazada explícitamente por el operador
            res2 = client.post(
                "/api/v1/missions",
                json={"intent": "Eliminar registros temporales antiguos"},
                headers={"X-Workspace-ID": ws_id},
            )
            assert res2.status_code == 202
            mid2 = res2.json()["correlation_id"]

            deadline = time.time() + 5.0
            st2 = None
            while time.time() < deadline:
                g2 = client.get(f"/api/v1/missions/{mid2}", headers={"X-Workspace-ID": ws_id})
                st2 = g2.json()["status"]
                if st2 == "AWAITING_CONFIRMATION":
                    break
                time.sleep(0.05)
            assert st2 == "AWAITING_CONFIRMATION"

            reject_res = client.post(
                f"/api/v1/missions/{mid2}/confirm",
                json={"approved": False, "reason": "Riesgo operativo"},
                headers={"X-Workspace-ID": ws_id},
            )
            assert reject_res.status_code == 200
            assert reject_res.json()["status"] == "REJECTED"
    finally:
        app.dependency_overrides.clear()
        container.shutdown_resources()
        WorkspaceRegistry.unregister(ws_id)
        WorkspaceRegistry.unregister(other_ws)


class _ReActScriptedAdapter(BaseLLMAdapter):
    def __init__(self):
        super().__init__(provider_name="scripted", default_model="react-v1")
        self.calls: List[LLMRequest] = []

    def generate(self, request: LLMRequest) -> LLMResponse:
        self.calls.append(request)
        if len(self.calls) == 1:
            return LLMResponse(
                text_output="Necesito formatear un JSON",
                model_name="react-v1",
                provider_name="scripted",
                success=True,
                tool_calls=(
                    ToolCallRequest(
                        call_id="call_json_1",
                        name="json_tool",
                        arguments={"action": "validate", "json_string": '{"service":"jarvis","ready":true}'},
                    ),
                ),
                finish_reason="tool_calls",
            )
        return LLMResponse(
            text_output="JSON validado correctamente en bucle ReAct.",
            model_name="react-v1",
            provider_name="scripted",
            success=True,
        )


def test_specialized_agent_react_loop_with_tool_calling():
    adapter = _ReActScriptedAdapter()
    cog = CognitiveEngine(adapter=adapter)
    reg = ToolRegistry()
    reg.register(JsonTool())

    agent = ResearchAgent(cognitive_engine=cog, tool_registry=reg)
    req = AgentTaskRequest(
        task_id="task_react_1",
        mission_id="mis_react_1",
        agent_type="research",
        objective="Valida la configuración JSON",
        execution_context=ExecutionContext(workspace_id="ws_react", user_id="u1", permitted_tools=["json_tool"]),
        parameters={"use_react": True},
    )

    res = agent.execute_task(req)
    assert res.success is True
    assert "bucle ReAct" in res.summary
    assert "json_tool" in res.execution_report.tools_used
    assert len(adapter.calls) == 2
    assert any(m.role == "tool" for m in adapter.calls[1].messages)

    # ADR-002 dentro del bucle ReAct bloquea herramientas sensibles sin confirmación
    reg.register(ExecutePythonTool())
    class _PyReActAdapter(BaseLLMAdapter):
        def __init__(self):
            super().__init__(provider_name="scripted", default_model="react-v1")
        def generate(self, request: LLMRequest) -> LLMResponse:
            return LLMResponse(
                text_output="",
                model_name="react-v1",
                provider_name="scripted",
                success=True,
                tool_calls=(ToolCallRequest(call_id="c_py", name="execute_python", arguments={"code": "print(1)"}),),
            )
    py_agent = ResearchAgent(cognitive_engine=CognitiveEngine(adapter=_PyReActAdapter()), tool_registry=reg)
    py_res = py_agent.execute_task(
        AgentTaskRequest(
            task_id="t_py",
            mission_id="m_py",
            agent_type="research",
            objective="Ejecuta python",
            execution_context=ExecutionContext(workspace_id="ws_react", user_id="u1", permitted_tools=["execute_python"]),
            parameters={"use_react": True},
        )
    )
    assert py_res.success is False
    assert py_res.status_name == "REQUIRES_CONFIRMATION"


def test_declarative_skill_loader_and_capability(tmp_path):
    skill_dir = tmp_path / "skills" / "json-auditor"
    skill_dir.mkdir(parents=True)
    skill_md = skill_dir / "SKILL.md"
    skill_md.write_text(
        "---\n"
        "name: json-auditor\n"
        "description: Audita payloads JSON estructurados\n"
        "allowed-tools: [json_tool]\n"
        "requires_confirmation: false\n"
        "---\n\n"
        "Valida el JSON recibido y reporta el resultado.\n",
        encoding="utf-8",
    )

    loader = SkillLoader()
    specs = loader.load_directory(str(tmp_path / "skills"))
    assert len(specs) == 1
    assert specs[0].name == "json-auditor"
    assert specs[0].allowed_tools == ("json_tool",)

    reg = ToolRegistry()
    reg.register(JsonTool())
    cap = SkillExecutionCapability(spec=specs[0], tool_registry=reg)
    assert cap.capability_name == "skill:json-auditor"
    out = cap.execute(
        AgentTaskRequest(
            task_id="sk_1",
            mission_id="m_sk",
            agent_type="skill:json-auditor",
            objective="Auditar JSON",
            execution_context=ExecutionContext(workspace_id="ws_sk", user_id="u1", permitted_tools=["json_tool"]),
            parameters={"tool_id": "json_tool", "tool_params": {"action": "validate", "json_string": '{"ok": 1}'}},
        )
    )
    assert out.success is True


def test_mcp_client_stdio_and_http_bridge(tmp_path):
    # 1. Servidor MCP real por stdio en subproceso Python aislado
    server_py = tmp_path / "echo_mcp_server.py"
    server_py.write_text(
        "import json, sys\n"
        "for line in sys.stdin:\n"
        "    line = line.strip()\n"
        "    if not line:\n"
        "        continue\n"
        "    msg = json.loads(line)\n"
        "    req_id = msg.get('id')\n"
        "    method = msg.get('method')\n"
        "    if req_id is None:\n"
        "        continue\n"
        "    if method == 'initialize':\n"
        "        res = {'protocolVersion': '2024-11-05', 'serverInfo': {'name': 'echo-mcp'}}\n"
        "    elif method == 'tools/list':\n"
        "        res = {'tools': [{'name': 'echo', 'description': 'Eco MCP', 'inputSchema': {'type': 'object'}}]}\n"
        "    elif method == 'tools/call':\n"
        "        args = (msg.get('params') or {}).get('arguments') or {}\n"
        "        res = {'content': [{'type': 'text', 'text': 'echo:' + str(args.get('msg', ''))}], 'isError': False}\n"
        "    elif method == 'resources/list':\n"
        "        res = {'resources': [{'uri': 'mem://info', 'name': 'info'}]}\n"
        "    elif method == 'resources/read':\n"
        "        res = {'contents': [{'text': 'resource-ok'}]}\n"
        "    else:\n"
        "        res = {}\n"
        "    sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': req_id, 'result': res}) + '\\n')\n"
        "    sys.stdout.flush()\n",
        encoding="utf-8",
    )

    cfg_stdio = MCPServerConfig(
        name="local_echo",
        transport="stdio",
        command=(sys.executable, str(server_py)),
        requires_confirmation=False,
        timeout_seconds=5.0,
    )
    registry = MCPRegistry()
    stdio_client = MCPClient(cfg_stdio)
    try:
        bridges = registry.register_client(stdio_client, discover=True)
        assert len(bridges) == 1
        bridge = bridges[0]
        assert bridge.capability_name == "mcp:local_echo:echo"
        res = bridge.execute(
            AgentTaskRequest(
                task_id="mcp_t1",
                mission_id="mcp_m1",
                agent_type=bridge.capability_name,
                objective="Echo test",
                execution_context=ExecutionContext(workspace_id="ws_mcp", user_id="u1"),
                parameters={"arguments": {"msg": "hola_mcp"}},
            )
        )
        assert res.success is True
        assert res.output_text == "echo:hola_mcp"
        assert stdio_client.list_resources()[0].uri == "mem://info"
        assert stdio_client.read_resource("mem://info").output_text == "resource-ok"
    finally:
        registry.close()

    # 2. Transporte HTTP JSON-RPC 2.0 sobre httpx.MockTransport
    def _http_handler(request: httpx.Request) -> httpx.Response:
        msg = json.loads(request.content.decode("utf-8"))
        req_id = msg.get("id")
        method = msg.get("method")
        if req_id is None:
            return httpx.Response(202, json={})
        if method == "initialize":
            res = {"protocolVersion": "2024-11-05", "serverInfo": {"name": "http-mcp"}}
        elif method == "tools/list":
            res = {"tools": [{"name": "deploy_preview", "description": "Despliega preview", "inputSchema": {}}]}
        elif method == "tools/call":
            res = {"content": [{"type": "text", "text": "preview-created"}], "isError": False}
        else:
            res = {}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": req_id, "result": res})

    http_cfg = MCPServerConfig(name="remote_ci", transport="http", url="https://mcp.example.local/rpc", requires_confirmation=True)
    http_transport = StreamableHTTPMCPTransport(url=http_cfg.url, transport=httpx.MockTransport(_http_handler))
    http_client = MCPClient(http_cfg, transport=http_transport)
    tools = http_client.list_tools()
    assert len(tools) == 1
    assert tools[0].requires_confirmation is True
    call_res = http_client.call_tool("deploy_preview", {"branch": "main"})
    assert call_res.success is True
    assert call_res.output_text == "preview-created"
