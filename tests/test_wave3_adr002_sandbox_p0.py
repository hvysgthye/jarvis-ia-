"""
Suite de regresión Oleada 3 (Motor ADR-002, Sandbox y Transaccionalidad de Misiones P0):
- P0-6: StepEngine.validate_policy() exige confirmed_target == tool.tool_id (o pertenencia a
        confirmed_tools firmados con HMAC), bloqueando reutilización de confirmaciones entre herramientas.
- P0-7: LocalToolSandbox ejecuta pytest vía `sys.executable -m pytest` con is_python_exec=True
        (sitecustomize.py + JARVIS_SANDBOX_NO_SUBPROCESS), bloquea flags de escape de git
        (--no-index, --ext-diff, --textconv, --git-dir, --work-tree) y valida rutas posicionales en ls/dir.
- P0-8: CoreEngine.confirm_mission() valida estado READY antes de consume_and_verify (no quema el plan),
        captura excepciones publicando MissionFailed + _emit_mission_trace + CoreResponse(ERROR) sin 500,
        y propaga trace_context en toda la ejecución confirmada.
"""

from pathlib import Path
import time
import uuid

from fastapi.testclient import TestClient
import pytest

from jarvis.agents.contracts import AgentTaskRequest, ExecutionContext, SandboxExecutionRequest
from jarvis.agents.exceptions import AgentPolicyViolation
from jarvis.agents.step_engine import StepEngine
from jarvis.agents.tool_registry import ToolRegistry
from jarvis.agents.tool_sandbox import LocalToolSandbox, SandboxViolationError
from jarvis.agents.tools.exec_tools import ExecutePythonTool, ShellCommandTool
from jarvis.agents.tools.file_tools import WriteFileTool
from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.container import DependencyContainer
from jarvis.core.confirmation_store import sign_server_confirmation_proof
from jarvis.core.contracts import CoreRequest, CoreStatus
from jarvis.core.exceptions import CoreException
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.gateway import api as gateway_api
from jarvis.observability.tracing import TraceContext
from jarvis.security.signature import EventSigner


# ==============================================================================
# P0-6: Validación estricta confirmed_target == tool.tool_id en StepEngine
# ==============================================================================


def test_p0_6_step_engine_blocks_cross_tool_confirmation_bypass_and_validates_signed_plan() -> None:
    registry = ToolRegistry()
    write_tool = WriteFileTool()
    py_tool = ExecutePythonTool()
    shell_tool = ShellCommandTool()
    registry.register(write_tool)
    registry.register(py_tool)
    registry.register(shell_tool)

    step_engine = StepEngine(tool_registry=registry)
    ws_id = "ws_p06"
    mission_id = "mission_p06_01"

    # Firma HMAC válida EXCLUSIVAMENTE para write_file
    proof_write = sign_server_confirmation_proof(
        mission_id=mission_id,
        workspace_id=ws_id,
        target_capability="write_file",
        approved_by="approver_1",
    )
    req_single = AgentTaskRequest(
        task_id="task_p06_1",
        mission_id=mission_id,
        agent_type="write_file",
        objective="Escribir archivo autorizado",
        execution_context=ExecutionContext(
            workspace_id=ws_id,
            user_id="approver_1",
            permitted_tools=("write_file", "execute_python", "shell_command"),
            security_policies={
                "confirmation_proof": proof_write,
                "confirmed_by": "approver_1",
                "confirmed_target": "write_file",
            },
        ),
    )

    # 1. La herramienta confirmada (write_file) pasa validación
    step_engine.validate_policy(req_single, write_tool)

    # 2. Reutilizar la misma prueba HMAC para execute_python o shell_command -> BLOQUEADO (AgentPolicyViolation)
    with pytest.raises(AgentPolicyViolation):
        step_engine.validate_policy(req_single, py_tool)
    with pytest.raises(AgentPolicyViolation):
        step_engine.validate_policy(req_single, shell_tool)

    # 3. Inyectar confirmed_tools sin firma HMAC sobre ese conjunto -> BLOQUEADO
    req_tampered = AgentTaskRequest(
        task_id="task_p06_2",
        mission_id=mission_id,
        agent_type="execute_python",
        objective="Intento inyección confirmed_tools",
        execution_context=ExecutionContext(
            workspace_id=ws_id,
            user_id="attacker",
            permitted_tools=("write_file", "execute_python"),
            security_policies={
                "confirmation_proof": proof_write,
                "confirmed_by": "approver_1",
                "confirmed_target": "write_file",
                "confirmed_tools": ["write_file", "execute_python"],
            },
        ),
    )
    with pytest.raises(AgentPolicyViolation):
        step_engine.validate_policy(req_tampered, py_tool)

    # 4. Plan congelado multi-herramienta legítimamente firmado con confirmed_tools -> permite solo ese conjunto
    signed_multi_tools = ["execute_python", "write_file"]
    proof_multi = EventSigner.sign_confirmation_plan(
        mission_id,
        ws_id,
        {
            "mission_id": mission_id,
            "workspace_id": ws_id,
            "target_capability": "multi_step_plan",
            "approved_by": "approver_1",
            "confirmed_tools": signed_multi_tools,
        },
    )
    req_multi = AgentTaskRequest(
        task_id="task_p06_3",
        mission_id=mission_id,
        agent_type="multi_step_plan",
        objective="Plan multi-herramienta aprobado",
        execution_context=ExecutionContext(
            workspace_id=ws_id,
            user_id="approver_1",
            permitted_tools=("write_file", "execute_python", "shell_command"),
            security_policies={
                "confirmation_proof": proof_multi,
                "confirmed_by": "approver_1",
                "confirmed_target": "multi_step_plan",
                "confirmed_tools": signed_multi_tools,
            },
        ),
    )
    step_engine.validate_policy(req_multi, write_tool)
    step_engine.validate_policy(req_multi, py_tool)
    with pytest.raises(AgentPolicyViolation):
        step_engine.validate_policy(req_multi, shell_tool)


# ==============================================================================
# P0-7: Endurecimiento de pytest, git y ls/dir en LocalToolSandbox y ShellCommandTool
# ==============================================================================


def test_p0_7_pytest_enforces_sitecustomize_audit_hook_and_blocks_fs_and_subprocess_escape(
    tmp_path: Path,
) -> None:
    ws_dir = tmp_path / "workspace"
    ws_dir.mkdir(parents=True, exist_ok=True)
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir(parents=True, exist_ok=True)
    secret_file = outside_dir / "host_secret.txt"
    secret_file.write_text("TOP_SECRET_HOST_DATA_P07", encoding="utf-8")

    # Test benigno dentro del workspace
    (ws_dir / "test_benign.py").write_text(
        "def test_ok():\n    assert 2 + 2 == 4\n",
        encoding="utf-8",
    )
    # Test malicioso intentando leer archivo fuera del workspace
    (ws_dir / "test_escape_fs.py").write_text(
        f"def test_read_outside():\n    data = open({str(secret_file)!r}, 'r', encoding='utf-8').read()\n    assert data\n",
        encoding="utf-8",
    )
    # Test malicioso intentando lanzar un subproceso anidado
    (ws_dir / "test_escape_subproc.py").write_text(
        "import subprocess, sys\n"
        "def test_nested_proc():\n"
        "    subprocess.Popen([sys.executable, '-c', 'print(1)'])\n",
        encoding="utf-8",
    )

    with LocalToolSandbox(default_timeout_s=15.0) as sandbox:
        sandbox.register_workspace_root("ws_p07", "u_p07", str(ws_dir))

        # 1. pytest legítimo dentro del workspace pasa bajo `sys.executable -m pytest`
        res_ok = sandbox.run_whitelisted_command(
            SandboxExecutionRequest(
                request_id="req_pytest_ok",
                workspace_id="ws_p07",
                user_id="u_p07",
                tool_name="pytest",
                argv=("pytest", "-q", "-p", "no:cacheprovider", "test_benign.py"),
                privacy_scope="LOCAL_ONLY",
                offline_mode=True,
                timeout_s=15.0,
            )
        )
        assert res_ok.allowed is True, f"stdout={res_ok.stdout}\nstderr={res_ok.stderr}"
        assert res_ok.exit_code == 0
        assert res_ok.verdict == "ALLOWED_OK"

        # 2. pytest intentando leer archivo fuera del workspace -> bloqueado por audit hook
        res_fs = sandbox.run_whitelisted_command(
            SandboxExecutionRequest(
                request_id="req_pytest_fs",
                workspace_id="ws_p07",
                user_id="u_p07",
                tool_name="pytest",
                argv=("pytest", "-q", "-p", "no:cacheprovider", "test_escape_fs.py"),
                privacy_scope="LOCAL_ONLY",
                offline_mode=True,
                timeout_s=15.0,
            )
        )
        assert res_fs.allowed is False
        assert res_fs.verdict == "PATH_TRAVERSAL_BLOCKED"
        assert "TOP_SECRET_HOST_DATA_P07" not in res_fs.stdout
        assert "TOP_SECRET_HOST_DATA_P07" not in res_fs.stderr

        # 3. pytest intentando lanzar subproceso anidado -> bloqueado por JARVIS_SANDBOX_NO_SUBPROCESS
        res_sub = sandbox.run_whitelisted_command(
            SandboxExecutionRequest(
                request_id="req_pytest_sub",
                workspace_id="ws_p07",
                user_id="u_p07",
                tool_name="pytest",
                argv=("pytest", "-q", "-p", "no:cacheprovider", "test_escape_subproc.py"),
                privacy_scope="LOCAL_ONLY",
                offline_mode=True,
                timeout_s=15.0,
            )
        )
        assert res_sub.allowed is False
        assert res_sub.verdict == "SHELL_INJECTION_BLOCKED"

        # 4. pytest con ruta fuera del workspace en argv o --rootdir -> SandboxViolationError
        with pytest.raises(SandboxViolationError) as exc_path:
            sandbox._validate_argv(
                ("pytest", str(outside_dir)),
                workspace_id="ws_p07",
                user_id="u_p07",
                privacy_scope="LOCAL_ONLY",
                offline_mode=True,
            )
        assert exc_path.value.verdict == "PATH_TRAVERSAL_BLOCKED"

        with pytest.raises(SandboxViolationError) as exc_root:
            sandbox._validate_argv(
                ("pytest", f"--rootdir={outside_dir}"),
                workspace_id="ws_p07",
                user_id="u_p07",
                privacy_scope="LOCAL_ONLY",
                offline_mode=True,
            )
        assert exc_root.value.verdict == "PATH_TRAVERSAL_BLOCKED"


def test_p0_7_git_blocks_escape_flags_and_ls_dir_validate_paths(tmp_path: Path) -> None:
    ws_dir = tmp_path / "ws_git_ls"
    (ws_dir / "subdir").mkdir(parents=True, exist_ok=True)
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir(parents=True, exist_ok=True)

    with LocalToolSandbox(allowed_executables={"git", "ls", "dir", "pytest", "python"}) as sandbox:
        sandbox.register_workspace_root("ws_p07_b", "u_p07", str(ws_dir))

        # 1. git flags de escape bloqueados fail-closed
        forbidden_git_argvs = [
            ("git", "diff", "--no-index", str(outside_dir), "subdir"),
            ("git", "diff", "--ext-diff"),
            ("git", "show", "--textconv", "HEAD:file.txt"),
            ("git", "status", "--git-dir", str(outside_dir)),
            ("git", "status", f"--git-dir={outside_dir}"),
            ("git", "status", "--work-tree", str(outside_dir)),
            ("git", "status", f"--work-tree={outside_dir}"),
        ]
        for bad_argv in forbidden_git_argvs:
            with pytest.raises(SandboxViolationError) as exc_git:
                sandbox._validate_argv(
                    bad_argv,
                    workspace_id="ws_p07_b",
                    user_id="u_p07",
                    privacy_scope="LOCAL_ONLY",
                    offline_mode=True,
                )
            assert exc_git.value.verdict == "PATH_TRAVERSAL_BLOCKED", f"Falló bloqueo para {bad_argv}"

        # git read-only legítimo permitido
        assert sandbox._validate_argv(
            ("git", "status"),
            workspace_id="ws_p07_b",
            user_id="u_p07",
            privacy_scope="LOCAL_ONLY",
            offline_mode=True,
        ) == ("git", "status")

        # 2. ls / dir con rutas fuera del workspace -> bloqueados
        for bad_ls in (
            ("ls", "../outside_dir"),
            ("ls", str(outside_dir)),
            ("dir", "../outside_dir"),
            ("dir", str(outside_dir)),
            ("dir", "/etc"),
        ):
            with pytest.raises(SandboxViolationError) as exc_ls:
                sandbox._validate_argv(
                    bad_ls,
                    workspace_id="ws_p07_b",
                    user_id="u_p07",
                    privacy_scope="LOCAL_ONLY",
                    offline_mode=True,
                )
            assert exc_ls.value.verdict == "PATH_TRAVERSAL_BLOCKED", f"Falló bloqueo para {bad_ls}"

        # ls / dir con flags y rutas dentro del workspace -> permitidos
        assert sandbox._validate_argv(
            ("ls", "-la", "subdir"),
            workspace_id="ws_p07_b",
            user_id="u_p07",
            privacy_scope="LOCAL_ONLY",
            offline_mode=True,
        ) == ("ls", "-la", "subdir")
        assert sandbox._validate_argv(
            ("dir", "/b", "subdir"),
            workspace_id="ws_p07_b",
            user_id="u_p07",
            privacy_scope="LOCAL_ONLY",
            offline_mode=True,
        ) == ("dir", "/b", "subdir")

    # 3. ShellCommandTool también bloquea `dir` / `ls` fuera del workspace con PATH_TRAVERSAL_BLOCKED
    shell_tool = ShellCommandTool(workspace_root=str(tmp_path / "exec_workspaces"))
    res_dir_esc = shell_tool.execute("ws_shell_p07", {"command": f"dir {outside_dir.as_posix()}"})
    assert res_dir_esc.success is False
    assert res_dir_esc.data.get("sandbox_verdict") == "PATH_TRAVERSAL_BLOCKED"

    res_ls_esc = shell_tool.execute("ws_shell_p07", {"command": "ls ../outside_dir"})
    assert res_ls_esc.success is False
    assert res_ls_esc.data.get("sandbox_verdict") == "PATH_TRAVERSAL_BLOCKED"


# ==============================================================================
# P0-8: Seguridad transaccional, captura de errores y trazas en confirm_mission
# ==============================================================================


def test_p0_8_confirm_mission_validates_ready_before_burning_plan_and_recovers_cleanly(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_id = f"ws_p08_rdy_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "false")

    cfg = SystemConfiguration(
        environment="test",
        infrastructure_mode="mock",
        llm_provider="mock",
        default_workspace_id=ws_id,
    )
    container = DependencyContainer.build_default(cfg)
    bus = container.resolve("SystemEventBus")
    core = container.resolve("CoreEngine")
    conf_store = container.resolve("PendingConfirmationStore")
    bus.start()
    core.start()

    orig_overrides = dict(gateway_api.app.dependency_overrides)
    gateway_api.app.dependency_overrides[gateway_api.get_container] = lambda: container
    try:
        mid = f"m_p08_ready_{uuid.uuid4().hex[:8]}"
        p_resp = core.process(
            CoreRequest(
                request_id=mid,
                channel_id="api",
                user_id="op_1",
                workspace_id=ws_id,
                message="Ejecuta script python auditado",
                metadata={"code": "print('ready_check_ok')"},
                timestamp=time.time(),
            )
        )
        assert p_resp.status == CoreStatus.REQUIRES_USER_CONFIRMATION
        plan_before = conf_store.get_plan(mid, workspace_id=ws_id)
        assert plan_before is not None and plan_before.status == "PENDING"

        # Apagar Core -> confirm_mission debe rechazar CORE_NOT_READY SIN quemar el plan en PendingConfirmationStore
        core.shutdown()

        with pytest.raises(CoreException) as exc_info:
            core.confirm_mission(
                mission_id=mid,
                workspace_id=ws_id,
                approved=True,
                reason="intento con core apagado",
                user_id="approver_1",
            )
        assert exc_info.value.code == "CORE_NOT_READY"

        # El plan congelado DEBE seguir PENDING (no fue quemado a APPROVED)
        plan_after_not_ready = conf_store.get_plan(mid, workspace_id=ws_id)
        assert plan_after_not_ready is not None and plan_after_not_ready.status == "PENDING"

        # Vía HTTP también devuelve 503 controlado y preserva el plan PENDING
        client = TestClient(gateway_api.app)
        http_503 = client.post(
            f"/api/v1/missions/{mid}/confirm",
            json={"approved": True, "reason": "core not ready"},
            headers={"X-Workspace-ID": ws_id},
        )
        assert http_503.status_code == 503
        assert conf_store.get_plan(mid, workspace_id=ws_id).status == "PENDING"

        # Al reiniciar Core, la misma confirmación se ejecuta exitosamente
        core.start()
        http_ok = client.post(
            f"/api/v1/missions/{mid}/confirm",
            json={"approved": True, "reason": "core ready again"},
            headers={"X-Workspace-ID": ws_id},
        )
        assert http_ok.status_code == 200, http_ok.text
        assert http_ok.json()["status"] == "COMPLETED"
        assert conf_store.get_plan(mid, workspace_id=ws_id).status == "APPROVED"
    finally:
        gateway_api.app.dependency_overrides.clear()
        gateway_api.app.dependency_overrides.update(orig_overrides)
        if core.state.name != "SHUTDOWN":
            core.shutdown()
        if bus.is_running:
            bus.stop()
        WorkspaceRegistry.unregister(ws_id)


def test_p0_8_confirm_mission_handles_runtime_error_with_mission_failed_trace_and_trace_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_id = f"ws_p08_err_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "false")

    cfg = SystemConfiguration(
        environment="test",
        infrastructure_mode="mock",
        llm_provider="mock",
        default_workspace_id=ws_id,
    )
    container = DependencyContainer.build_default(cfg)
    bus = container.resolve("SystemEventBus")
    core = container.resolve("CoreEngine")
    ev_store = container.resolve("EventStore")
    cockpit = container.resolve("CockpitTelemetryService")
    bus.start()
    core.start()

    orig_overrides = dict(gateway_api.app.dependency_overrides)
    gateway_api.app.dependency_overrides[gateway_api.get_container] = lambda: container
    try:
        mid = f"m_p08_crash_{uuid.uuid4().hex[:8]}"
        p_resp = core.process(
            CoreRequest(
                request_id=mid,
                channel_id="api",
                user_id="op_1",
                workspace_id=ws_id,
                message="Ejecuta script python auditado",
                metadata={"code": "print('boom')"},
                timestamp=time.time(),
            )
        )
        assert p_resp.status == CoreStatus.REQUIRES_USER_CONFIRMATION

        captured_contexts = []

        def _crashing_execute_plan(plan, context):
            captured_contexts.append(context)
            raise RuntimeError("Simulated Ollama/tool crash during confirmed execution")

        orig_exec = core._orchestrator.execute_plan
        core._orchestrator.execute_plan = _crashing_execute_plan
        try:
            client = TestClient(gateway_api.app, raise_server_exceptions=False)
            http_res = client.post(
                f"/api/v1/missions/{mid}/confirm",
                json={"approved": True, "reason": "aprobado para prueba de fallo"},
                headers={"X-Workspace-ID": ws_id},
            )
        finally:
            core._orchestrator.execute_plan = orig_exec

        # 1. Cero HTTP 500: devuelve estado FAILED controlado
        assert http_res.status_code == 200, http_res.text
        body = http_res.json()
        assert body["status"] == "FAILED"
        assert "Simulated Ollama/tool crash" in body["text_output"]

        # 2. trace_context propagado en la ejecución confirmada
        assert len(captured_contexts) == 1
        trace_ctx = captured_contexts[0].session_metadata.get("trace_context")
        assert isinstance(trace_ctx, TraceContext)
        assert trace_ctx.correlation_id == mid

        # 3. Evento terminal MissionFailed publicado en EventStore con trace_id
        events = ev_store.get_events_by_correlation(mid, ws_id)
        failed_events = [e for e in events if e.event_type == "MissionFailed"]
        assert len(failed_events) == 1
        assert failed_events[0].payload.get("code") == "CONFIRMATION_EXECUTION_ERROR"
        assert failed_events[0].payload.get("trace_id") == trace_ctx.trace_id

        # 4. Traza emitida en CockpitTelemetryService para la misión confirmada fallida
        traces = cockpit.list_tool_traces(workspace_id=ws_id, user_id="api_user", mission_id=mid)
        assert any(
            t.sandbox_verdict == "CONFIRMATION_EXECUTION_ERROR"
            and t.exit_status == 1
            and t.approval_request_id == mid
            for t in traces
        )
    finally:
        gateway_api.app.dependency_overrides.clear()
        gateway_api.app.dependency_overrides.update(orig_overrides)
        if core.state.name != "SHUTDOWN":
            core.shutdown()
        if bus.is_running:
            bus.stop()
        WorkspaceRegistry.unregister(ws_id)
