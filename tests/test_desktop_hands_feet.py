"""Pruebas focalizadas de Fase 3: carpetas Windows, apps, Chrome y registro en HubAgentService."""

import asyncio
from pathlib import Path
from typing import Any, Iterator, List
import pytest

from jarvis.adapters.base import BaseLLMAdapter
from jarvis.adapters.contracts import LLMRequest, LLMResponse, StreamChunkEvent, ToolCallRequest
from jarvis.agents.capabilities.ostool import OSToolCapability
from jarvis.agents.contracts import AgentTaskRequest, ExecutionContext
from jarvis.agents.desktop_tools import (
    AllowedRootsPolicy,
    ChromeBrowserToolkit,
    DesktopToolRegistry,
    RiskLevel,
    WindowsAppsToolkit,
    WindowsFilesToolkit,
    evaluate_command_risk,
    evaluate_interact_risk,
)
from jarvis.agents.desktop_tools import windows_files_tool
from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.constitution_validator import ConstitutionValidator
from jarvis.bootstrap.providers import SystemProviders
from jarvis.core.unified_approvals import UnifiedApprovalService
from jarvis.memory.conversation_store import ConversationStore


class _ScriptedDesktopLLM(BaseLLMAdapter):
    def __init__(self, turns: List[List[StreamChunkEvent]]) -> None:
        super().__init__(provider_name="scripted_desktop", default_model="test-model")
        self._turns = list(turns)

    def generate(self, request: LLMRequest) -> LLMResponse:
        raise NotImplementedError

    def generate_stream_events(self, request: LLMRequest) -> Iterator[StreamChunkEvent]:
        for ev in self._turns.pop(0):
            yield ev


def test_allowed_roots_policy_blocks_system_and_traversal(tmp_path: Path) -> None:
    allowed = tmp_path / "Escritorio"
    allowed.mkdir()
    policy = AllowedRootsPolicy(allowed_roots=(str(allowed),))

    safe_file = policy.resolve_safe_path(str(allowed / "nota.txt"))
    assert safe_file == (allowed / "nota.txt").resolve()

    with pytest.raises(PermissionError, match="BLOCKED"):
        policy.resolve_safe_path(r"C:\Windows\System32\drivers\etc\hosts")

    with pytest.raises(PermissionError):
        policy.resolve_safe_path(str(allowed / ".." / "secreto.txt"))

    with pytest.raises(PermissionError, match="BLOCKED"):
        policy.resolve_safe_path(str(allowed / ".ssh" / "id_rsa"))


def test_windows_files_toolkit_crud_search_and_trash(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "Docs"
    root.mkdir()
    (root / ".venv").mkdir()
    (root / ".venv" / "oculto.txt").write_text("ignorar", encoding="utf-8")
    (root / ".git").mkdir()
    (root / ".git" / "config").write_text("ignorar", encoding="utf-8")
    (root / "node_modules").mkdir()
    (root / "node_modules" / "pkg.json").write_text("ignorar", encoding="utf-8")

    policy = AllowedRootsPolicy(allowed_roots=(str(root),))
    files = WindowsFilesToolkit(policy=policy)

    r_mkdir = files.execute("files_create_folder", {"path": str(root / "proyectos")})
    assert r_mkdir.ok is True

    target_file = root / "proyectos" / "plan.txt"
    r_write = files.execute("files_write", {"path": str(target_file), "content": "Hola Jarvis", "mode": "overwrite"})
    assert r_write.ok is True

    r_read = files.execute("files_read", {"path": str(target_file)})
    assert r_read.ok is True
    assert "Hola Jarvis" in r_read.output_text

    r_list = files.execute("files_list_dir", {"path": str(root / "proyectos")})
    assert r_list.ok is True
    assert r_list.data["count"] == 1

    r_search = files.execute("files_search", {"query": "plan", "root": str(root)})
    assert r_search.ok is True
    assert r_search.data["count"] == 1

    # Excluye .venv, .git y node_modules
    r_hidden = files.execute("files_search", {"query": "oculto", "root": str(root)})
    assert r_hidden.ok is True
    assert r_hidden.data["count"] == 0

    moved_file = root / "plan_final.txt"
    r_move = files.execute("files_move_or_rename", {"source": str(target_file), "destination": str(moved_file)})
    assert r_move.ok is True
    assert moved_file.exists()

    trashed_calls: List[str] = []
    monkeypatch.setattr(windows_files_tool, "_send2trash", lambda p: trashed_calls.append(p))
    r_trash = files.execute("files_delete_to_trash", {"path": str(moved_file)})
    assert r_trash.ok is True
    assert trashed_calls == [str(moved_file)]


def test_windows_apps_and_browser_risk_evaluation() -> None:
    apps = WindowsAppsToolkit()
    win_res = apps.execute("apps_list_windows", {})
    assert win_res.ok is True

    stat_res = apps.execute("system_status", {})
    assert stat_res.ok is True
    assert "CPU:" in stat_res.output_text

    assert evaluate_command_risk("Get-Date") == RiskLevel.SAFE
    assert evaluate_command_risk("Stop-Service spooler") == RiskLevel.CONFIRM
    assert evaluate_command_risk("format c:") == RiskLevel.BLOCKED

    assert evaluate_interact_risk("scroll", value="400") == RiskLevel.SAFE
    assert evaluate_interact_risk("click", selector_or_text="Ver detalles") == RiskLevel.SAFE
    assert evaluate_interact_risk("submit", selector_or_text="#form") == RiskLevel.CONFIRM
    assert evaluate_interact_risk("click", selector_or_text="Pagar ahora") == RiskLevel.CONFIRM


def test_ostool_preserves_mock_behavior_in_mock_mode() -> None:
    cap = OSToolCapability()
    ok_res = cap.execute(
        AgentTaskRequest(
            task_id="t1",
            mission_id="m1",
            agent_type="OS_TOOL_CAPABILITY",
            objective="test",
            execution_context=ExecutionContext(workspace_id="default_workspace", user_id="hector"),
            parameters={"command": "echo hola"},
        )
    )
    assert ok_res.success is True
    assert "Simulación exitosa" in ok_res.output_text


def test_desktop_registry_wired_into_hub_agent_safe_and_confirm(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "Descargas"
    root.mkdir()
    sample = root / "reporte.txt"
    sample.write_text("datos", encoding="utf-8")

    trashed: List[str] = []
    monkeypatch.setattr(windows_files_tool, "_send2trash", lambda p: trashed.append(p))

    policy = AllowedRootsPolicy(allowed_roots=(str(root),))
    browser = ChromeBrowserToolkit(profile_dir=str(tmp_path / "chrome_prof"), headless=True)
    desk_reg = DesktopToolRegistry(policy=policy, browser_toolkit=browser)

    conv_store = ConversationStore(db_path=str(tmp_path / "conv.db"))
    approvals = UnifiedApprovalService(db_path=str(tmp_path / "apr.db"))
    cfg = SystemConfiguration(infrastructure_mode="real", llm_provider="router", db_path=str(tmp_path / "events.db"))

    llm = _ScriptedDesktopLLM(
        turns=[
            # Turno 1: llama SAFE files_list_dir
            [
                StreamChunkEvent(
                    kind="tool_calls",
                    tool_calls=(ToolCallRequest(call_id="c1", name="files_list_dir", arguments={"path": str(root)}),),
                ),
                StreamChunkEvent(kind="done"),
            ],
            # Turno 2: respuesta final
            [
                StreamChunkEvent(kind="token", text="Encontré reporte.txt en Descargas."),
                StreamChunkEvent(kind="done"),
            ],
            # Turno 3: llama CONFIRM files_delete_to_trash
            [
                StreamChunkEvent(
                    kind="tool_calls",
                    tool_calls=(ToolCallRequest(call_id="c2", name="files_delete_to_trash", arguments={"path": str(sample)}),),
                ),
                StreamChunkEvent(kind="done"),
            ],
        ]
    )

    hub = SystemProviders.provide_hub_agent_service(
        cfg,
        llm_adapter=llm,
        conversation_store=conv_store,
        approval_service=approvals,
        desktop_registry=desk_reg,
    )

    async def _collect(msg: str, sid: str) -> List[Any]:
        out = []
        async for ev in hub.stream_chat(
            workspace_id="default_workspace",
            user_id="hector",
            session_id=sid,
            message=msg,
            use_rag=False,
        ):
            out.append(ev)
        return out

    try:
        evs1 = asyncio.run(_collect("Lista Descargas", "s_desk_1"))
        assert any(e.event == "tool_start" and e.data["tool_name"] == "files_list_dir" for e in evs1)
        assert any(e.event == "tool_result" and e.data["success"] is True for e in evs1)
        assert "reporte.txt" in evs1[-1].data["text"]

        evs2 = asyncio.run(_collect("Borra reporte.txt", "s_desk_2"))
        assert evs2[-1].data["paused_for_approval"] is True
        assert trashed == []
        apr_id = evs2[-1].data["approval_id"]

        resolved = approvals.resolve_approval(apr_id, "approve", workspace_id="default_workspace")
        assert resolved.executed is True
        assert resolved.execution_success is True
        assert trashed == [str(sample)]
    finally:
        hub.close()
        approvals.close()
        conv_store.close()
        desk_reg.close()


def test_constitution_validator_passes_after_phase3() -> None:
    report = ConstitutionValidator(base_path="codigo").validate()
    assert report.passed, f"Violations: {report.violations}"
