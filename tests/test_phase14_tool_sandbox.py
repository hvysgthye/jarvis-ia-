"""
Suite de Seguridad y Contratos Etapa 14.4-A: LocalToolSandbox, GovernedToolRegistry y cuota tool_calls (ADR-031).

Cubre:
1. Escapes de directorio (`..`, rutas absolutas externas, UNC, dispositivos reservados) y symlinks externos.
2. Inyección de argumentos de shell (`;`, `&&`, `|`, `$(...)`, `python -c`, ejecutables/subcomandos fuera de lista blanca).
3. Entorno saneado: 0 secretos del proceso anfitrión en `os.environ` del subproceso.
4. Timeout estricto (`TIMEOUT_KILLED`, 0 procesos huérfanos) y truncado acotado de `stdout`/`stderr`.
5. Bloqueo de red en `LOCAL_ONLY` / `offline_mode=True` (comandos de red y `socket.create_connection` real).
6. Clasificación fail-closed `read_only` vs `is_mutating`, vinculación exacta de `ToolApprovalReceipt` por `args_digest`
   y anti-replay de un solo uso.
7. Cuota `tool_calls` en `SharedMissionBudget` y herramienta `search_verified_rag` acoplada a `LocalRAGStore` (ADR-029).
8. Auditoría AST de inmutabilidad (`@dataclass(frozen=True)`).
"""

import ast
import os
from pathlib import Path
import sys
import time

import pytest

from jarvis.agents.budget import BudgetExhaustedError, SharedMissionBudget
from jarvis.agents.contracts import (
    MissionBudgetSpec,
    SandboxExecutionRequest,
    SwarmAgentRole,
    ToolApprovalReceipt,
    ToolCallProposal,
    ToolEffectClass,
)
from jarvis.agents.governed_tools import (
    ApprovalRequiredError,
    ToolGovernanceError,
    compute_args_digest,
    create_default_governed_registry,
)
from jarvis.agents.tool_sandbox import LocalToolSandbox, SandboxViolationError
from jarvis.memory.contracts import PrivacyClassification
from jarvis.rag import DocumentFormat, LocalRAGStore


def test_01_path_traversal_unc_reserved_and_symlink_escape_blocked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws_root = tmp_path / "workspace_alpha"
    outside_dir = tmp_path / "outside_secret"
    ws_root.mkdir()
    outside_dir.mkdir()
    secret_file = outside_dir / "credentials.txt"
    secret_file.write_text("TOP_SECRET_OUTSIDE", encoding="utf-8")
    inside_file = ws_root / "notes.txt"
    inside_file.write_text("contenido seguro", encoding="utf-8")

    sandbox = LocalToolSandbox()
    sandbox.register_workspace_root("ws_alpha", "hector", str(ws_root))

    # Ruta válida dentro de la raíz
    safe = sandbox.resolve_safe_path("ws_alpha", "hector", "notes.txt", must_exist=True)
    assert os.path.normcase(safe) == os.path.normcase(os.path.realpath(str(inside_file)))

    # 1. Path traversal con ..
    with pytest.raises(SandboxViolationError) as exc_trav:
        sandbox.resolve_safe_path("ws_alpha", "hector", "../outside_secret/credentials.txt")
    assert exc_trav.value.verdict == "PATH_TRAVERSAL_BLOCKED"

    # 2. Ruta absoluta fuera de la raíz
    with pytest.raises(SandboxViolationError) as exc_abs:
        sandbox.resolve_safe_path("ws_alpha", "hector", str(secret_file))
    assert exc_abs.value.verdict == "PATH_TRAVERSAL_BLOCKED"

    # 3. Ruta UNC y dispositivo reservado
    with pytest.raises(SandboxViolationError) as exc_unc:
        sandbox.resolve_safe_path("ws_alpha", "hector", r"\\evil-server\share\loot.txt")
    assert exc_unc.value.verdict == "PATH_TRAVERSAL_BLOCKED"

    with pytest.raises(SandboxViolationError) as exc_dev:
        sandbox.resolve_safe_path("ws_alpha", "hector", "subdir/CON.txt")
    assert exc_dev.value.verdict == "PATH_TRAVERSAL_BLOCKED"

    # 4. Symlink externo apuntando fuera del workspace (real si el SO permite symlink; si no, simulado con realpath/islink)
    link_path = ws_root / "escape_link.txt"
    created_real_symlink = False
    try:
        os.symlink(str(secret_file), str(link_path))
        created_real_symlink = True
    except OSError:
        created_real_symlink = False

    if created_real_symlink:
        with pytest.raises(SandboxViolationError) as exc_sym:
            sandbox.resolve_safe_path("ws_alpha", "hector", "escape_link.txt")
        assert exc_sym.value.verdict == "SYMLINK_ESCAPE_BLOCKED"
    else:
        orig_islink = os.path.islink
        orig_realpath = os.path.realpath

        def _fake_islink(p: str) -> bool:
            if os.path.normcase(p).endswith(os.path.normcase("escape_link.txt")):
                return True
            return orig_islink(p)

        def _fake_realpath(p: str) -> str:
            if os.path.normcase(p).endswith(os.path.normcase("escape_link.txt")):
                return orig_realpath(str(secret_file))
            return orig_realpath(p)

        monkeypatch.setattr(os.path, "islink", _fake_islink)
        monkeypatch.setattr(os.path, "realpath", _fake_realpath)
        with pytest.raises(SandboxViolationError) as exc_sym:
            sandbox.resolve_safe_path("ws_alpha", "hector", "escape_link.txt")
        assert exc_sym.value.verdict == "SYMLINK_ESCAPE_BLOCKED"


def test_02_shell_injection_and_non_whitelisted_commands_blocked(tmp_path: Path) -> None:
    ws_root = tmp_path / "ws_cmd"
    ws_root.mkdir()
    sandbox = LocalToolSandbox()
    sandbox.register_workspace_root("ws_alpha", "hector", str(ws_root))

    blocked_cases = [
        (("cmd", "/c", "echo pwned"), "COMMAND_NOT_WHITELISTED"),
        (("powershell", "-Command", "Get-Process"), "COMMAND_NOT_WHITELISTED"),
        (("git", "push", "origin", "master"), "COMMAND_NOT_WHITELISTED"),
        (("git", "status", "&&", "whoami"), "SHELL_INJECTION_BLOCKED"),
        (("git", "status;rm -rf /"), "SHELL_INJECTION_BLOCKED"),
        (("git", "log", "$(whoami)"), "SHELL_INJECTION_BLOCKED"),
        ((sys.executable, "-c", "print('inline')"), "SHELL_INJECTION_BLOCKED"),
    ]
    for argv, expected_verdict in blocked_cases:
        req = SandboxExecutionRequest(
            request_id="req_inj",
            workspace_id="ws_alpha",
            user_id="hector",
            tool_name="run_whitelisted_command",
            argv=argv,
        )
        with pytest.raises(SandboxViolationError) as exc:
            sandbox.run_whitelisted_command(req)
        assert exc.value.verdict == expected_verdict


def test_03_sanitized_env_zero_host_secrets_in_subprocess(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws_root = tmp_path / "ws_env"
    ws_root.mkdir()
    probe_script = ws_root / "dump_env.py"
    probe_script.write_text(
        "import json, os\nprint(json.dumps(sorted(os.environ.keys())))\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("JARVIS_MASTER_SECRET", "super-secret-value-12345")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-host-secret-999999999")
    monkeypatch.setenv("BEARER_AUTH_TOKEN", "Bearer leaked_token_abcdef")
    monkeypatch.setenv("SYNC_WEK_KEY", "wek-private-key-material")

    sandbox = LocalToolSandbox()
    sandbox.register_workspace_root("ws_alpha", "hector", str(ws_root))

    res = sandbox.run_whitelisted_command(
        SandboxExecutionRequest(
            request_id="req_env",
            workspace_id="ws_alpha",
            user_id="hector",
            tool_name="run_whitelisted_command",
            argv=(sys.executable, "dump_env.py"),
            timeout_s=5.0,
        )
    )
    assert res.allowed is True
    assert res.exit_code == 0
    for forbidden in ("JARVIS_MASTER_SECRET", "OPENAI_API_KEY", "BEARER_AUTH_TOKEN", "SYNC_WEK_KEY"):
        assert forbidden not in res.stdout


def test_04_timeout_kill_and_output_truncation(tmp_path: Path) -> None:
    ws_root = tmp_path / "ws_limits"
    ws_root.mkdir()

    slow_script = ws_root / "slow.py"
    slow_script.write_text("import time\ntime.sleep(5)\n", encoding="utf-8")

    noisy_script = ws_root / "noisy.py"
    noisy_script.write_text("print('A' * 5000)\n", encoding="utf-8")

    sandbox = LocalToolSandbox()
    sandbox.register_workspace_root("ws_alpha", "hector", str(ws_root))

    # 1. Timeout mata el subproceso limpiamente
    res_to = sandbox.run_whitelisted_command(
        SandboxExecutionRequest(
            request_id="req_timeout",
            workspace_id="ws_alpha",
            user_id="hector",
            tool_name="run_whitelisted_command",
            argv=(sys.executable, "slow.py"),
            timeout_s=0.2,
        )
    )
    assert res_to.allowed is False
    assert res_to.timed_out is True
    assert res_to.verdict == "TIMEOUT_KILLED"
    assert res_to.exit_code == -9

    # 2. Truncado estricto de stdout
    res_trunc = sandbox.run_whitelisted_command(
        SandboxExecutionRequest(
            request_id="req_trunc",
            workspace_id="ws_alpha",
            user_id="hector",
            tool_name="run_whitelisted_command",
            argv=(sys.executable, "noisy.py"),
            timeout_s=5.0,
            max_output_bytes=256,
        )
    )
    assert res_trunc.allowed is True
    assert res_trunc.truncated is True
    assert len(res_trunc.stdout.encode("utf-8")) <= 256


def test_05_local_only_network_egress_blocked(tmp_path: Path) -> None:
    ws_root = tmp_path / "ws_net"
    ws_root.mkdir()
    net_script = ws_root / "try_egress.py"
    net_script.write_text(
        "import socket\nsocket.create_connection(('93.184.216.34', 80), timeout=1)\n",
        encoding="utf-8",
    )

    sandbox = LocalToolSandbox()
    sandbox.register_workspace_root("ws_alpha", "hector", str(ws_root))

    # 1. Comando de red bloqueado de entrada bajo LOCAL_ONLY
    with pytest.raises(SandboxViolationError) as exc_curl:
        sandbox.run_whitelisted_command(
            SandboxExecutionRequest(
                request_id="req_curl",
                workspace_id="ws_alpha",
                user_id="hector",
                tool_name="run_whitelisted_command",
                argv=("curl", "https://example.com"),
                privacy_scope="LOCAL_ONLY",
            )
        )
    assert exc_curl.value.verdict == "NETWORK_EGRESS_BLOCKED"

    # 2. Intento real de socket externo dentro de subproceso Python bloqueado en runtime
    res_sock = sandbox.run_whitelisted_command(
        SandboxExecutionRequest(
            request_id="req_sock",
            workspace_id="ws_alpha",
            user_id="hector",
            tool_name="run_whitelisted_command",
            argv=(sys.executable, "try_egress.py"),
            privacy_scope="LOCAL_ONLY",
            offline_mode=True,
            timeout_s=5.0,
        )
    )
    assert res_sock.allowed is False
    assert res_sock.verdict == "NETWORK_EGRESS_BLOCKED"
    assert res_sock.exit_code != 0


def test_06_fail_closed_classification_and_adr002_receipt_binding(tmp_path: Path) -> None:
    ws_root = tmp_path / "ws_gov"
    ws_root.mkdir()
    (ws_root / "readme.md").write_text("# Hola JARVIS\n", encoding="utf-8")

    sandbox = LocalToolSandbox()
    sandbox.register_workspace_root("ws_alpha", "hector", str(ws_root))
    registry = create_default_governed_registry(sandbox)

    # Clasificación fail-closed: desconocidas degradan a IS_MUTATING
    assert registry.classify_effect("read_file") == ToolEffectClass.READ_ONLY
    assert registry.classify_effect("list_files") == ToolEffectClass.READ_ONLY
    assert registry.classify_effect("search_verified_rag") == ToolEffectClass.READ_ONLY
    assert registry.classify_effect("write_file") == ToolEffectClass.IS_MUTATING
    assert registry.classify_effect("unknown_unclassified_tool") == ToolEffectClass.IS_MUTATING

    # Herramienta no registrada -> rechazada fail-closed
    with pytest.raises(ToolGovernanceError) as exc_unreg:
        registry.execute_proposal(
            ToolCallProposal(
                proposal_id="p_unreg",
                mission_id="mis_1",
                branch_id="b1",
                worker_id="w_exec",
                agent_role=SwarmAgentRole.EXECUTOR,
                workspace_id="ws_alpha",
                user_id="hector",
                tool_name="unknown_unclassified_tool",
            )
        )
    assert exc_unreg.value.verdict == "UNREGISTERED_TOOL"

    # Herramienta mutante write_file sin recibo -> ApprovalRequiredError
    write_args = {"path": "out/result.txt", "content": "dato gobernado"}
    with pytest.raises(ApprovalRequiredError) as exc_no_rec:
        registry.execute_proposal(
            ToolCallProposal(
                proposal_id="p_mut_1",
                mission_id="mis_1",
                branch_id="b1",
                worker_id="w_coder",
                agent_role=SwarmAgentRole.CODER,
                workspace_id="ws_alpha",
                user_id="hector",
                tool_name="write_file",
                arguments=write_args,
                step_idempotency_key="step_write_01",
                action_id="act_write_01",
            )
        )
    assert exc_no_rec.value.reason == "MISSING_RECEIPT"
    assert not (ws_root / "out" / "result.txt").exists()

    # Recibo con args_digest distinto o expirado -> bloqueado fail-closed
    now_ts = time.time()
    bad_digest_receipt = ToolApprovalReceipt(
        receipt_id="rec_bad",
        action_id="act_write_01",
        workspace_id="ws_alpha",
        user_id="hector",
        step_idempotency_key="step_write_01",
        args_digest="0" * 64,
        approved_by="hector",
        approved_at=now_ts - 5,
        expires_at=now_ts + 120,
    )
    with pytest.raises(ApprovalRequiredError) as exc_bad_digest:
        registry.execute_proposal(
            ToolCallProposal(
                proposal_id="p_mut_2",
                mission_id="mis_1",
                branch_id="b1",
                worker_id="w_coder",
                agent_role=SwarmAgentRole.CODER,
                workspace_id="ws_alpha",
                user_id="hector",
                tool_name="write_file",
                arguments=write_args,
                step_idempotency_key="step_write_01",
                action_id="act_write_01",
                approval_receipt=bad_digest_receipt,
            ),
            now=now_ts,
        )
    assert exc_bad_digest.value.reason == "ARGS_DIGEST_MISMATCH"

    # Recibo exacto y vigente -> ejecuta y se marca consumido (anti-replay)
    valid_digest = compute_args_digest("write_file", write_args)
    valid_receipt = ToolApprovalReceipt(
        receipt_id="rec_ok_01",
        action_id="act_write_01",
        workspace_id="ws_alpha",
        user_id="hector",
        step_idempotency_key="step_write_01",
        args_digest=valid_digest,
        approved_by="hector",
        approved_at=now_ts - 2,
        expires_at=now_ts + 120,
    )
    valid_proposal = ToolCallProposal(
        proposal_id="p_mut_3",
        mission_id="mis_1",
        branch_id="b1",
        worker_id="w_coder",
        agent_role=SwarmAgentRole.CODER,
        workspace_id="ws_alpha",
        user_id="hector",
        tool_name="write_file",
        arguments=write_args,
        step_idempotency_key="step_write_01",
        action_id="act_write_01",
        approval_receipt=valid_receipt,
    )
    payload, trace = registry.execute_proposal(valid_proposal, now=now_ts)
    assert payload["bytes_written"] == len("dato gobernado".encode("utf-8"))
    assert trace.sandbox_verdict == "ALLOWED_OK"
    assert (ws_root / "out" / "result.txt").read_text(encoding="utf-8") == "dato gobernado"

    # Replay del mismo recibo -> rechazado fail-closed
    with pytest.raises(ApprovalRequiredError) as exc_replay:
        registry.execute_proposal(valid_proposal, now=now_ts + 1)
    assert exc_replay.value.reason == "RECEIPT_ALREADY_CONSUMED"


def test_07_shared_mission_budget_tool_calls_quota_and_verified_rag_tool(tmp_path: Path) -> None:
    ws_root = tmp_path / "ws_rag_budget"
    ws_root.mkdir()
    (ws_root / "info.txt").write_text("Bearer sk-secret-hidden-999999\nlinea segura", encoding="utf-8")

    rag_store = LocalRAGStore(str(tmp_path / "rag_tools.db"))
    doc = rag_store.ingest_document(
        workspace_id="ws_alpha",
        user_id="hector",
        relative_path="docs/adr031.md",
        content="# ADR-031\nEl sandbox valida rutas con realpath y cuota tool_calls.\n",
        doc_format=DocumentFormat.MARKDOWN,
        privacy_classification=PrivacyClassification.LOCAL_ONLY,
    )

    sandbox = LocalToolSandbox()
    sandbox.register_workspace_root("ws_alpha", "hector", str(ws_root))
    registry = create_default_governed_registry(sandbox, rag_store=rag_store)

    budget = SharedMissionBudget(
        mission_id="mis_tools_01",
        spec=MissionBudgetSpec(
            max_tokens=5_000,
            max_cost_usd=1.0,
            max_steps=10,
            max_wall_time_s=60.0,
            max_tool_calls=2,
        ),
    )

    # Llamada 1: read_file (sanitiza secretos en salida)
    res_read, trace_read = registry.execute_proposal(
        ToolCallProposal(
            proposal_id="p_read_1",
            mission_id="mis_tools_01",
            branch_id="b_read",
            worker_id="w_researcher",
            agent_role=SwarmAgentRole.RESEARCHER,
            workspace_id="ws_alpha",
            user_id="hector",
            tool_name="read_file",
            arguments={"path": "info.txt"},
        ),
        budget=budget,
    )
    assert "sk-secret-hidden-999999" not in res_read["content"]
    assert trace_read.budget_delta_tool_calls == 1

    # Llamada fallida por sandbox -> libera su reserva y NO consume cuota
    with pytest.raises(SandboxViolationError):
        registry.execute_proposal(
            ToolCallProposal(
                proposal_id="p_bad_path",
                mission_id="mis_tools_01",
                branch_id="b_read",
                worker_id="w_researcher",
                agent_role=SwarmAgentRole.RESEARCHER,
                workspace_id="ws_alpha",
                user_id="hector",
                tool_name="read_file",
                arguments={"path": "../../etc/passwd"},
            ),
            budget=budget,
        )
    assert budget.snapshot().committed_tool_calls == 1
    assert budget.snapshot().remaining_tool_calls == 1

    # Llamada 2: search_verified_rag (devuelve source_id criptográfico en payload y trace)
    res_rag, trace_rag = registry.execute_proposal(
        ToolCallProposal(
            proposal_id="p_rag_1",
            mission_id="mis_tools_01",
            branch_id="b_rag",
            worker_id="w_researcher",
            agent_role=SwarmAgentRole.RESEARCHER,
            workspace_id="ws_alpha",
            user_id="hector",
            tool_name="search_verified_rag",
            arguments={"query": "realpath cuota tool_calls", "limit": 3},
            privacy_scope="LOCAL_ONLY",
        ),
        budget=budget,
    )
    assert res_rag["count"] == 1
    assert doc.source_ids[0] in trace_rag.source_ids
    snap = budget.snapshot()
    assert snap.committed_tool_calls == 2
    assert snap.remaining_tool_calls == 0
    assert snap.exhausted is True

    # Llamada 3 excede max_tool_calls -> BudgetExhaustedError("tool_calls")
    with pytest.raises(BudgetExhaustedError) as exc_budget:
        registry.execute_proposal(
            ToolCallProposal(
                proposal_id="p_list_over",
                mission_id="mis_tools_01",
                branch_id="b_list",
                worker_id="w_researcher",
                agent_role=SwarmAgentRole.RESEARCHER,
                workspace_id="ws_alpha",
                user_id="hector",
                tool_name="list_files",
                arguments={"path": "."},
            ),
            budget=budget,
        )
    assert exc_budget.value.dimension == "tool_calls"


def test_08_ast_immutability_all_new_agent_dataclasses_frozen() -> None:
    agents_dir = Path(os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "codigo", "jarvis", "agents")))
    targets = [
        agents_dir / "contracts.py",
        agents_dir / "tool_sandbox.py",
        agents_dir / "governed_tools.py",
    ]
    dataclass_count = 0
    for py_file in targets:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            for dec in node.decorator_list:
                is_dc = (
                    (isinstance(dec, ast.Name) and dec.id == "dataclass")
                    or (isinstance(dec, ast.Attribute) and dec.attr == "dataclass")
                    or (
                        isinstance(dec, ast.Call)
                        and (
                            (isinstance(dec.func, ast.Name) and dec.func.id == "dataclass")
                            or (isinstance(dec.func, ast.Attribute) and dec.func.attr == "dataclass")
                        )
                    )
                )
                if not is_dc:
                    continue
                dataclass_count += 1
                assert isinstance(dec, ast.Call), f"{py_file.name}:{node.name} must use @dataclass(frozen=True)"
                frozen_kw = [kw for kw in dec.keywords if kw.arg == "frozen"]
                assert frozen_kw and isinstance(frozen_kw[0].value, ast.Constant) and frozen_kw[0].value.value is True, (
                    f"{py_file.name}:{node.name} must set frozen=True"
                )
    assert dataclass_count >= 16
