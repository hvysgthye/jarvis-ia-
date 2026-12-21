"""Pruebas focalizadas de Fase 2: multimodalidad, streaming tool-calling, HubAgentService y UnifiedApprovalService."""

import asyncio
import json
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence
import httpx
from fastapi.testclient import TestClient

from jarvis.adapters.base import BaseLLMAdapter
from jarvis.adapters.contracts import (
    ChatMessage,
    ImageAttachment,
    LLMRequest,
    LLMResponse,
    StreamChunkEvent,
    ToolCallRequest,
)
from jarvis.adapters.gemini_adapter import GeminiAdapter
from jarvis.adapters.model_router import ModelRouter
from jarvis.adapters.ollama_adapter import OllamaAdapter
from jarvis.bootstrap.constitution_validator import ConstitutionValidator
from jarvis.core.hub_agent import (
    HubAgentService,
    HubToolExecutionResult,
    HubToolSpec,
)
from jarvis.core.unified_approvals import UnifiedApprovalService
from jarvis.gateway import api as gateway_api
from jarvis.memory.conversation_store import ConversationStore


class _FakeMemoryBridge:
    def __init__(self) -> None:
        self.facts: List[str] = []

    def query_memories(self, workspace_id: str, query_text: str, limit: int = 5) -> List[str]:
        return list(self.facts[:limit])

    def remember_fact(self, workspace_id: str, content: str, tags: tuple = ("hub", "fact")) -> None:
        self.facts.append(content)


class _FakeRAGBridge:
    def query_documents(self, workspace_id: str, user_id: str, query_text: str, top_k: int = 4) -> List[Dict[str, Any]]:
        return [{"source_id": "rag:sha256:abc:def:L1-L4", "relative_path": "notas.md", "content": "Contenido útil"}]


class _FakeToolCatalog:
    def __init__(self) -> None:
        self.executed_calls: List[tuple] = []
        self._specs = {
            "list_downloads": HubToolSpec(
                name="list_downloads",
                description="Lista archivos de Descargas",
                parameters_schema={"type": "object", "properties": {}},
                risk_level="SAFE",
                summary_template="Listar archivos de Descargas",
            ),
            "delete_to_trash": HubToolSpec(
                name="delete_to_trash",
                description="Envía archivo a la papelera",
                parameters_schema={"type": "object", "properties": {"path": {"type": "string"}}},
                risk_level="CONFIRM",
                summary_template="Enviar a papelera {path}",
            ),
        }

    def list_tool_specs(self) -> Sequence[HubToolSpec]:
        return list(self._specs.values())

    def get_tool_spec(self, name: str) -> Optional[HubToolSpec]:
        return self._specs.get(name)

    def execute_tool(
        self,
        name: str,
        arguments: Dict[str, Any],
        workspace_id: str,
        user_id: str,
        session_id: str,
    ) -> HubToolExecutionResult:
        self.executed_calls.append((name, dict(arguments), workspace_id, user_id, session_id))
        if name == "list_downloads":
            return HubToolExecutionResult(success=True, output="reporte.pdf, foto.png", data={"count": 2})
        if name == "delete_to_trash":
            return HubToolExecutionResult(
                success=True,
                output=f"Archivo {arguments.get('path')} movido a papelera.",
                data={"trashed": True},
            )
        return HubToolExecutionResult(success=False, output="", error="unknown tool")


class _ScriptedStreamLLMAdapter(BaseLLMAdapter):
    def __init__(self, turns: List[List[StreamChunkEvent]]) -> None:
        super().__init__(provider_name="scripted_llm", default_model="test-model")
        self._turns = list(turns)
        self.seen_requests: List[LLMRequest] = []

    def generate(self, request: LLMRequest) -> LLMResponse:
        raise NotImplementedError("Use generate_stream_events")

    def generate_stream_events(self, request: LLMRequest) -> Iterator[StreamChunkEvent]:
        self.seen_requests.append(request)
        turn_events = self._turns.pop(0)
        for ev in turn_events:
            yield ev


def test_multimodal_payloads_and_ollama_think_stripping() -> None:
    img = ImageAttachment(mime_type="image/jpeg", data_base64="AQID")
    req = LLMRequest(
        prompt="Describe la imagen",
        messages=(
            ChatMessage(role="user", content="¿Qué ves?", images=(img,)),
            ChatMessage(role="tool", content='{"ok": true}', tool_call_id="c1", name="read_file"),
        ),
    )

    gemini = GeminiAdapter(api_key="AIzaDummyKey1234567890")
    g_payload = gemini._build_payload(req)
    assert g_payload["contents"][0]["parts"][1] == {"inlineData": {"mimeType": "image/jpeg", "data": "AQID"}}

    def _ollama_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        assert body["think"] is False
        assert body["messages"][0]["images"] == ["AQID"]
        assert body["messages"][1]["tool_name"] == "read_file"
        if body.get("stream"):
            ndjson = "\n".join(
                [
                    json.dumps({"message": {"content": "<thi"}}),
                    json.dumps({"message": {"content": "nk>oculto</thi"}}),
                    json.dumps({"message": {"content": "nk>Hola Héctor"}}),
                    json.dumps({"message": {"content": ""}, "done": True}),
                ]
            )
            return httpx.Response(200, text=ndjson)
        return httpx.Response(200, json={"message": {"content": "<think>razonando</think>Respuesta limpia"}})

    ollama = OllamaAdapter(
        host_url="http://127.0.0.1:11434",
        default_model="qwen3.5:9b",
        transport=httpx.MockTransport(_ollama_handler),
    )
    gen_resp = ollama.generate(req)
    assert gen_resp.success is True
    assert gen_resp.text_output == "Respuesta limpia"

    streamed_text = "".join(ollama.generate_stream(req))
    assert streamed_text == "Hola Héctor"


def test_model_router_breakers_per_model_and_preserves_system_messages() -> None:
    class _StubAdapter(BaseLLMAdapter):
        def __init__(self, provider: str, model: str, should_fail: bool = False) -> None:
            super().__init__(provider_name=provider, default_model=model)
            self._should_fail = should_fail

        def generate(self, request: LLMRequest) -> LLMResponse:
            if self._should_fail:
                return LLMResponse(text_output="", model_name=self.default_model, provider_name=self.provider_name, success=False, error_message="boom")
            return LLMResponse(text_output="ok", model_name=self.default_model, provider_name=self.provider_name, success=True)

    a1 = _StubAdapter("ollama_local", "model-a", should_fail=True)
    a2 = _StubAdapter("ollama_local", "model-b", should_fail=False)
    router = ModelRouter(adapters=[a1, a2], max_context_tokens=256, failure_threshold=1)

    assert len(router._breakers) == 2
    res = router.generate(
        LLMRequest(
            prompt="hola",
            max_tokens=64,
            messages=(
                ChatMessage(role="system", content="REGLA CRITICA"),
                ChatMessage(role="user", content="x " * 400),
                ChatMessage(role="user", content="pregunta final"),
            ),
        )
    )
    assert res.success is True
    assert res.model_name == "model-b"

    trimmed = router._trim_request_context(
        LLMRequest(
            prompt="hola",
            max_tokens=64,
            messages=(
                ChatMessage(role="system", content="SYSTEM_KEEP"),
                ChatMessage(role="user", content="mensaje muy viejo " * 80),
                ChatMessage(role="user", content="reciente"),
            ),
        )
    )
    assert trimmed.messages[0].role == "system"
    assert trimmed.messages[0].content == "SYSTEM_KEEP"
    assert trimmed.messages[-1].content == "reciente"


def test_hub_agent_safe_tool_loop_and_confirm_approval_lifecycle(tmp_path: Path) -> None:
    conv_store = ConversationStore(db_path=str(tmp_path / "conv.db"))
    approvals = UnifiedApprovalService(db_path=str(tmp_path / "approvals.db"))
    mem_bridge = _FakeMemoryBridge()
    rag_bridge = _FakeRAGBridge()
    catalog = _FakeToolCatalog()

    llm = _ScriptedStreamLLMAdapter(
        turns=[
            # Turno 1: pide herramienta SAFE
            [
                StreamChunkEvent(
                    kind="tool_calls",
                    tool_calls=(ToolCallRequest(call_id="call_1", name="list_downloads", arguments={}),),
                    provider_name="scripted_llm",
                    model_name="test-model",
                ),
                StreamChunkEvent(kind="done", provider_name="scripted_llm", model_name="test-model"),
            ],
            # Turno 2: respuesta final con resultado
            [
                StreamChunkEvent(kind="token", text="Tienes 2 archivos: ", provider_name="scripted_llm", model_name="test-model"),
                StreamChunkEvent(kind="token", text="reporte.pdf y foto.png.", provider_name="scripted_llm", model_name="test-model"),
                StreamChunkEvent(kind="done", provider_name="scripted_llm", model_name="test-model"),
            ],
            # Turno 3 (nueva petición): pide herramienta CONFIRM
            [
                StreamChunkEvent(
                    kind="tool_calls",
                    tool_calls=(ToolCallRequest(call_id="call_2", name="delete_to_trash", arguments={"path": "C:/temp/viejo.txt"}),),
                    provider_name="scripted_llm",
                    model_name="test-model",
                ),
                StreamChunkEvent(kind="done", provider_name="scripted_llm", model_name="test-model"),
            ],
        ]
    )

    hub = HubAgentService(
        llm_adapter=llm,
        history_store=conv_store,
        approval_service=approvals,
        memory_bridge=mem_bridge,
        rag_bridge=rag_bridge,
        tool_catalog=catalog,
        titles_db_path=str(tmp_path / "titles.db"),
    )

    async def _collect(msg: str, sid: str) -> List[Any]:
        out = []
        async for ev in hub.stream_chat(
            workspace_id="default_workspace",
            user_id="hector",
            session_id=sid,
            message=msg,
        ):
            out.append(ev)
        return out

    events_safe = asyncio.run(_collect("Hola JARVIS, recuerda que prefiero respuestas cortas y lista mis descargas", "s1"))
    event_names = [e.event for e in events_safe]
    assert "status" in event_names
    assert "tool_start" in event_names
    assert "tool_result" in event_names
    assert "token" in event_names
    assert event_names[-1] == "done"
    assert events_safe[-1].data["paused_for_approval"] is False
    assert "Tienes 2 archivos" in events_safe[-1].data["text"]
    assert len(catalog.executed_calls) == 1
    assert len(mem_bridge.facts) == 1
    assert any(m.role == "tool" and m.name == "list_downloads" for m in llm.seen_requests[1].messages)

    sessions = hub.list_sessions("default_workspace")
    assert len(sessions) == 1
    assert sessions[0]["session_id"] == "s1"
    assert "recuerda que prefiero" in str(sessions[0]["title"]).lower()

    # Ahora acción CONFIRM -> pausa y crea registro SQLite
    events_confirm = asyncio.run(_collect("Borra viejo.txt", "s2"))
    confirm_names = [e.event for e in events_confirm]
    assert "approval_required" in confirm_names
    assert events_confirm[-1].data["paused_for_approval"] is True
    approval_id = events_confirm[-1].data["approval_id"]
    assert len(catalog.executed_calls) == 1  # Aún no ejecutada

    pending = approvals.list_approvals("default_workspace", status="PENDING")
    assert len(pending) == 1
    assert pending[0].id == approval_id

    res = approvals.resolve_approval(approval_id, "approve", workspace_id="default_workspace")
    assert res.executed is True
    assert res.execution_success is True
    assert "papelera" in (res.execution_output or "").lower()
    assert len(catalog.executed_calls) == 2

    # Confirmar rechazo sin ejecutar handler
    apr2 = approvals.create_approval(
        workspace_id="default_workspace",
        session_id="s2",
        source="hub_agent",
        tool_name="delete_to_trash",
        summary_es="Eliminar archivo",
        args_preview="{}",
        handler=lambda: catalog.execute_tool("delete_to_trash", {"path": "nope"}, "default_workspace", "hector", "s2"),
    )
    rej = approvals.resolve_approval(apr2.id, "reject", workspace_id="default_workspace")
    assert rej.executed is False
    assert rej.approval.status == "REJECTED"
    assert len(catalog.executed_calls) == 2

    hub.close()
    approvals.close()
    conv_store.close()


def test_hub_gateway_endpoints_with_auth_disabled_override(tmp_path: Path, monkeypatch) -> None:
    conv_store = ConversationStore(db_path=str(tmp_path / "conv_api.db"))
    approvals = UnifiedApprovalService(db_path=str(tmp_path / "apr_api.db"))
    catalog = _FakeToolCatalog()
    llm = _ScriptedStreamLLMAdapter(
        turns=[
            [
                StreamChunkEvent(kind="token", text="Hola desde el Hub", provider_name="scripted_llm", model_name="test-model"),
                StreamChunkEvent(kind="done", provider_name="scripted_llm", model_name="test-model"),
            ]
        ]
    )
    hub = HubAgentService(
        llm_adapter=llm,
        history_store=conv_store,
        approval_service=approvals,
        tool_catalog=catalog,
        titles_db_path=str(tmp_path / "titles_api.db"),
    )

    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "false")
    gateway_api.register_hub_agent_service(hub)
    gateway_api.register_unified_approval_service(approvals)
    try:
        from jarvis.events.workspace_registry import WorkspaceRegistry

        WorkspaceRegistry.register("default_workspace")
        with TestClient(gateway_api.app) as client:
            resp = client.post(
                "/api/v1/hub/chat/stream",
                headers={"X-Workspace-ID": "default_workspace"},
                json={"message": "Hola Hub", "session_id": "api_s1"},
            )
            assert resp.status_code == 200
            assert "event: token" in resp.text
            assert "Hola desde el Hub" in resp.text
            assert "event: done" in resp.text

            s_list = client.get("/api/v1/hub/sessions", headers={"X-Workspace-ID": "default_workspace"})
            assert s_list.status_code == 200
            assert len(s_list.json()["sessions"]) == 1

            s_detail = client.get("/api/v1/hub/sessions/api_s1", headers={"X-Workspace-ID": "default_workspace"})
            assert s_detail.status_code == 200
            assert len(s_detail.json()["messages"]) == 2

            apr = approvals.create_approval(
                workspace_id="default_workspace",
                session_id="api_s1",
                source="hub_agent",
                tool_name="delete_to_trash",
                summary_es="Borrar temporal",
                args_preview="{}",
                handler=lambda: catalog.execute_tool("delete_to_trash", {"path": "x.tmp"}, "default_workspace", "hector", "api_s1"),
            )
            apr_list = client.get("/api/v1/hub/approvals", headers={"X-Workspace-ID": "default_workspace"})
            assert apr_list.status_code == 200
            assert len(apr_list.json()["approvals"]) == 1

            apr_res = client.post(
                f"/api/v1/hub/approvals/{apr.id}/resolve",
                headers={"X-Workspace-ID": "default_workspace"},
                json={"decision": "approve", "note": "adelante"},
            )
            assert apr_res.status_code == 200
            assert apr_res.json()["executed"] is True
            assert apr_res.json()["execution_success"] is True

            s_del = client.delete("/api/v1/hub/sessions/api_s1", headers={"X-Workspace-ID": "default_workspace"})
            assert s_del.status_code == 200
            assert s_del.json()["deleted"] is True
    finally:
        gateway_api.register_hub_agent_service(None)
        gateway_api.register_unified_approval_service(None)
        hub.close()
        approvals.close()
        conv_store.close()


def test_constitution_validator_passes_after_phase2() -> None:
    validator = ConstitutionValidator(base_path="codigo")
    report = validator.validate()
    assert report.passed, f"Violations: {report.violations}"
