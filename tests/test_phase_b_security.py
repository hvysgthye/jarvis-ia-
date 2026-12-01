import base64
import hashlib
import json
import os
from pathlib import Path
import threading
import time
import pytest

from jarvis.agents.capabilities.file_read import WorkspaceScopedFileReadCapability
from jarvis.agents.contracts import AgentTaskRequest, ExecutionContext
from jarvis.agents.tools import (
    ExecutePythonTool,
    ReadFileTool,
    SearchFilesTool,
    ShellCommandTool,
    WriteFileTool,
)
from jarvis.security import (
    AuthenticationManager,
    CredentialStore,
    EncodedSecretProvider,
    EventSigner,
    IdentityProvider,
    RBACManager,
    Role,
    SecurityEvent,
    SessionManager,
    UserIdentity,
)


# ==============================================================================
# TASK-B2: Cryptographic Hardening & Account Takeover Prevention
# ==============================================================================


def test_task_b2_account_takeover_blocked():
    """Un usuario autenticado NO puede suplantar otro user_id distinto al de su username."""
    cred_store = CredentialStore()
    id_provider = IdentityProvider()
    sess_mgr = SessionManager()

    admin = UserIdentity(user_id="user_admin", username="admin", role=Role.ADMIN)
    alice = UserIdentity(user_id="user_alice", username="alice", role=Role.GUEST)
    id_provider.register_identity(admin)
    id_provider.register_identity(alice)
    cred_store.register_user("admin", "AdminSecret!234")
    cred_store.register_user("alice", "AlicePass!234")

    auth = AuthenticationManager(cred_store, id_provider, sess_mgr)

    # Intento de suplantación: credenciales de alice + user_id de admin
    assert auth.authenticate("alice", "AlicePass!234", user_id="user_admin") is None

    # Autenticación legítima con y sin user_id explícito
    tok1 = auth.authenticate("alice", "AlicePass!234", user_id="user_alice")
    tok2 = auth.authenticate("alice", "AlicePass!234")
    assert tok1 is not None and sess_mgr.validate_session(tok1) == alice
    assert tok2 is not None and sess_mgr.validate_session(tok2) == alice


def test_task_b2_credential_store_uses_salted_scrypt():
    """Mismas contraseñas generan hashes scrypt con salts distintos y se verifican correctamente."""
    store = CredentialStore()
    store.register_user("u1", "SamePassword123")
    store.register_user("u2", "SamePassword123")

    h1 = store._credentials["u1"]
    h2 = store._credentials["u2"]
    assert h1.startswith("scrypt$16384$8$1$")
    assert h2.startswith("scrypt$16384$8$1$")
    assert h1 != h2
    assert store.verify_password("u1", "SamePassword123") is True
    assert store.verify_password("u1", "WrongPassword") is False


def test_task_b2_session_manager_ttl_entropy_and_concurrency():
    """Tokens con alta entropía, expiración TTL determinista y seguridad multi-hilo."""
    sess_mgr = SessionManager(default_ttl_seconds=0.06)
    identity = UserIdentity(user_id="u_ttl", username="ttl_user", role=Role.OPERATOR)

    tok = sess_mgr.create_session(identity)
    assert tok.startswith("sess_")
    assert len(tok) >= 40
    assert sess_mgr.validate_session(tok) == identity

    time.sleep(0.10)
    assert sess_mgr.validate_session(tok) is None
    assert sess_mgr.cleanup_expired() == 0  # ya purgada al validar

    # Concurrencia multi-hilo
    long_mgr = SessionManager(default_ttl_seconds=30.0)
    errors = []

    def _worker(idx: int):
        try:
            u = UserIdentity(user_id=f"u_{idx}", username=f"user_{idx}", role=Role.DEVELOPER)
            t = long_mgr.create_session(u)
            assert long_mgr.validate_session(t) == u
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(12)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=3.0)
    assert not errors


def test_task_b2_encoded_secret_provider_encrypts_and_detects_tampering():
    """EncodedSecretProvider usa cifrado Fernet autenticado y detecta corrupción."""
    provider = EncodedSecretProvider(master_key="super-secret-master-key")
    secret_plain = "sk-live-secret-987654321"
    provider.set_secret("API_KEY", secret_plain)

    stored_raw = provider._vault["API_KEY"]
    assert secret_plain not in stored_raw
    assert base64.urlsafe_b64decode(stored_raw.encode("utf-8")) != secret_plain.encode("utf-8")
    assert provider.get_secret("API_KEY") == secret_plain

    # Manipular un carácter del token Fernet
    tampered = stored_raw[:-2] + ("AA" if stored_raw[-2:] != "AA" else "BB")
    provider._vault["API_KEY"] = tampered
    with pytest.raises(ValueError, match="decryption failed"):
        provider.get_secret("API_KEY")


def test_task_b2_event_signer_uses_hmac_and_requires_prod_key(monkeypatch):
    """EventSigner utiliza HMAC-SHA256 con clave y rechaza firmas falsas o claves erróneas."""
    evt = EventSigner.sign_event(
        "MissionStarted",
        "u1",
        "ws_1",
        {"step": 1},
        secret_key="key-correct",
    )
    assert EventSigner.verify_event(evt, secret_key="key-correct") is True
    assert EventSigner.verify_event(evt, secret_key="key-wrong") is False

    # Firma SHA-256 sin clave (modelo antiguo roto) debe ser rechazada
    raw = f"{evt.event_id}:{evt.event_type}:{evt.user_id}:{evt.workspace_id}:{json.dumps(evt.details, sort_keys=True)}:{evt.timestamp}"
    forged_sha256 = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    forged_evt = SecurityEvent(
        event_id=evt.event_id,
        event_type=evt.event_type,
        user_id=evt.user_id,
        workspace_id=evt.workspace_id,
        details=evt.details,
        integrity_hash=forged_sha256,
        timestamp=evt.timestamp,
    )
    assert EventSigner.verify_event(forged_evt, secret_key="key-correct") is False

    monkeypatch.setenv("JARVIS_ENV", "production")
    monkeypatch.delenv("JARVIS_EVENT_SIGNING_KEY", raising=False)
    with pytest.raises(ValueError, match="JARVIS_EVENT_SIGNING_KEY"):
        EventSigner.sign_event("Audit", "u1", "ws_1", {})


def test_task_b2_rbac_workspace_isolation():
    """RBACManager aplica aislamiento multi-tenant fail-closed y bloquea 'system' en API externa."""
    rbac = RBACManager()
    dev = UserIdentity(
        user_id="u_dev",
        username="dev1",
        role=Role.DEVELOPER,
        metadata={"workspaces": ["ws_alpha"]},
    )
    admin = UserIdentity(user_id="u_adm", username="admin1", role=Role.ADMIN)
    sys_id = UserIdentity(user_id="u_sys", username="sys", role=Role.SYSTEM)

    assert rbac.can_access_workspace(dev, "ws_alpha", external_api=True) is True
    assert rbac.can_access_workspace(dev, "ws_beta", external_api=True) is False
    assert rbac.can_access_workspace(dev, "system", external_api=True) is False
    assert rbac.can_access_workspace(admin, "ws_beta", external_api=True) is True
    assert rbac.can_access_workspace(admin, "system", external_api=True) is False
    assert rbac.can_access_workspace(admin, "system_security", external_api=True) is False
    assert rbac.can_access_workspace(sys_id, "system", external_api=False) is True
    assert rbac.can_access_workspace(sys_id, "system", external_api=True) is False


# ==============================================================================
# TASK-B3: RCE, Command Injection & Path Traversal Remediation
# ==============================================================================


def test_task_b3_execute_python_requires_confirmation_and_strips_secrets(tmp_path, monkeypatch):
    """ExecutePythonTool exige ADR-002 y NO filtra secretos del entorno al subproceso."""
    monkeypatch.setenv("OPENAI_API_KEY", "sk-top-secret-canary")
    monkeypatch.setenv("JARVIS_TEST_CANARY", "secret_value_xyz")

    py_tool = ExecutePythonTool(workspace_root=str(tmp_path))
    assert py_tool.requires_confirmation is True

    code = "import os; print('OAI=' + os.environ.get('OPENAI_API_KEY', 'MISSING')); print('CANARY=' + os.environ.get('JARVIS_TEST_CANARY', 'MISSING'))"
    res = py_tool.execute("ws_py", {"code": code})
    assert res.success is True
    assert "OAI=MISSING" in res.output_text
    assert "CANARY=MISSING" in res.output_text
    assert "sk-top-secret-canary" not in res.output_text


def test_task_b3_shell_command_blocks_injection_and_disallowed_binaries(tmp_path):
    """ShellCommandTool elimina shell=True, bloquea metacaracteres e impone allowlist."""
    shell_tool = ShellCommandTool(workspace_root=str(tmp_path))
    assert shell_tool.requires_confirmation is True

    for payload in [
        "echo Hola; echo INJECTED",
        "echo a && dir",
        "echo a | findstr a",
        "echo $(whoami)",
        "echo `id`",
        "rm -rf /",
        "powershell -Command Write-Output pwned",
        "cmd /c dir",
    ]:
        res = shell_tool.execute("ws_sh", {"command": payload})
        assert res.success is False, f"Debió bloquearse: {payload}"

    ok = shell_tool.execute("ws_sh", {"command": "echo Hola Seguro"})
    assert ok.success is True
    assert "Hola Seguro" in ok.output_text


def test_task_b3_file_tools_block_traversal_outside_and_symlinks(tmp_path, monkeypatch):
    """ReadFileTool, WriteFileTool y SearchFilesTool confinan todo al workspace autorizado."""
    outside_secret = tmp_path / "host_secret.txt"
    outside_secret.write_text("TOP_SECRET_HOST", encoding="utf-8")

    ws_other = tmp_path / "ws_other"
    ws_other.mkdir()
    (ws_other / "other.txt").write_text("OTHER_TENANT", encoding="utf-8")

    ws_a = tmp_path / "ws_a"
    ws_a.mkdir()
    (ws_a / "legit.txt").write_text("OK_WS_A", encoding="utf-8")

    r_tool = ReadFileTool(workspace_root=str(tmp_path))
    w_tool = WriteFileTool(workspace_root=str(tmp_path))
    s_tool = SearchFilesTool(workspace_root=str(tmp_path))

    # Lectura legítima dentro de ws_a
    assert r_tool.execute("ws_a", {"file_path": "legit.txt"}).success is True

    # Traversal relativo y ruta absoluta externa bloqueados en Read/Write/Search
    for bad_path in ["../host_secret.txt", "../ws_other/other.txt", str(outside_secret)]:
        r_bad = r_tool.execute("ws_a", {"file_path": bad_path})
        assert r_bad.success is False
        assert "fuera del workspace" in r_bad.error_message

        w_bad = w_tool.execute("ws_a", {"file_path": bad_path, "content": "hacked"})
        assert w_bad.success is False
        assert "fuera del workspace" in w_bad.error_message

    assert "OTHER_TENANT" not in outside_secret.read_text(encoding="utf-8")
    s_bad = s_tool.execute("ws_a", {"directory": "../ws_other", "pattern": "*.txt"})
    assert s_bad.success is False
    s_pat = s_tool.execute("ws_a", {"pattern": "../*.txt"})
    assert s_pat.success is False

    # Symlink escape check (real si SO permite, o simulado vía resolve())
    link_path = ws_a / "escape_link.txt"
    try:
        os.symlink(outside_secret, link_path)
    except OSError:
        orig_resolve = Path.resolve

        def _fake_resolve(self, strict=False):
            if self.name == "escape_link.txt":
                return outside_secret
            return orig_resolve(self, strict=strict)

        monkeypatch.setattr(Path, "resolve", _fake_resolve)

    sym_res = r_tool.execute("ws_a", {"file_path": "escape_link.txt"})
    assert sym_res.success is False
    assert "fuera del workspace" in sym_res.error_message


def test_task_b3_file_read_capability_blocks_escape_and_symlinks(tmp_path, monkeypatch):
    """WorkspaceScopedFileReadCapability usa resolve().is_relative_to() contra escapes y symlinks."""
    ws_a = tmp_path / "ws_a"
    ws_b = tmp_path / "ws_b"
    ws_a.mkdir()
    ws_b.mkdir()
    secret_b = ws_b / "secret.txt"
    secret_b.write_text("SECRET_B", encoding="utf-8")
    legit_a = ws_a / "notes.txt"
    legit_a.write_text("HELLO_A", encoding="utf-8")

    cap = WorkspaceScopedFileReadCapability(workspaces_root=str(tmp_path))

    def _run(ws: str, path: str):
        req = AgentTaskRequest(
            task_id="t_fr",
            mission_id="m_fr",
            agent_type="WORKSPACE_FILE_READ",
            objective="read",
            execution_context=ExecutionContext(workspace_id=ws, user_id="u1"),
            parameters={"file_path": path},
        )
        return cap.execute(req)

    ok = _run("ws_a", str(legit_a))
    assert ok.success is True
    assert ok.output_text == "HELLO_A"

    escaped = _run("ws_a", str(secret_b))
    assert escaped.success is False
    assert "WORKSPACE ESCAPE DETECTED" in escaped.error_message

    trav = _run("ws_a", "../ws_b/secret.txt")
    assert trav.success is False
    assert "WORKSPACE ESCAPE DETECTED" in trav.error_message

    link_file = ws_a / "sym_b.txt"
    try:
        os.symlink(secret_b, link_file)
    except OSError:
        orig_resolve = Path.resolve

        def _fake_resolve(self, strict=False):
            if self.name == "sym_b.txt":
                return secret_b
            return orig_resolve(self, strict=strict)

        monkeypatch.setattr(Path, "resolve", _fake_resolve)

    sym_res = _run("ws_a", "sym_b.txt")
    assert sym_res.success is False
    assert "WORKSPACE ESCAPE DETECTED" in sym_res.error_message


# ==============================================================================
# TASK-B4: Uniform Governance, WorkspaceRegistry SQLite, RateLimiter, Plugins, Constitution
# ==============================================================================


def test_task_b4_governance_enforced_outside_swarm_for_capabilities_and_steps():
    """GovernanceEngine bloquea herramientas prohibidas y cuotas también en flujos no-Swarm."""
    from jarvis.events.contracts import SystemEvent
    from jarvis.events.exceptions import SecurityPolicyException
    from jarvis.governance.engine import GovernanceEngine, ResourceQuotaPolicy, ToolExecutionPolicy

    gov = GovernanceEngine(
        [
            ToolExecutionPolicy(forbidden_tools=["destroy_data"]),
            ResourceQuotaPolicy(max_steps_per_mission=2, max_swarm_rounds=2),
        ]
    )

    # 1. Bloqueo de herramienta prohibida en CapabilityExecutionStarted y StepStarted
    for ev_type, payload in [
        ("CapabilityExecutionStarted", {"capability_name": "LLM_CAPABILITY", "tool": "destroy_data"}),
        ("StepStarted", {"tool_id": "destroy_data"}),
        ("ToolCalled", {"tool_name": "destroy_data"}),
    ]:
        evt = SystemEvent(
            event_id=f"evt_{ev_type}",
            timestamp=time.time(),
            correlation_id="m_gov_1",
            causation_id="m_gov_1",
            aggregate_id="agent",
            aggregate_type="AgentExecutor",
            event_type=ev_type,
            payload=payload,
            metadata={},
            workspace_id="ws_1",
        )
        with pytest.raises(SecurityPolicyException, match="FORBIDDEN TOOL"):
            gov.intercept(evt)

    # 2. Cuota de pasos en flujo no-Swarm (CapabilityExecutionStarted / StepStarted)
    for idx in range(2):
        gov.intercept(
            SystemEvent(
                event_id=f"evt_step_{idx}",
                timestamp=time.time(),
                correlation_id="m_quota_ns",
                causation_id="m_quota_ns",
                aggregate_id="agent",
                aggregate_type="AgentExecutor",
                event_type="CapabilityExecutionStarted",
                payload={"capability_name": "LLM_CAPABILITY"},
                metadata={},
                workspace_id="ws_1",
            )
        )

    with pytest.raises(SecurityPolicyException, match="RESOURCE QUOTA EXCEEDED"):
        gov.intercept(
            SystemEvent(
                event_id="evt_step_3",
                timestamp=time.time(),
                correlation_id="m_quota_ns",
                causation_id="m_quota_ns",
                aggregate_id="agent",
                aggregate_type="AgentExecutor",
                event_type="StepStarted",
                payload={"tool_id": "safe_tool"},
                metadata={},
                workspace_id="ws_1",
            )
        )

    # Limpieza en MissionRejected
    gov.intercept(
        SystemEvent(
            event_id="evt_rej",
            timestamp=time.time(),
            correlation_id="m_quota_ns",
            causation_id="m_quota_ns",
            aggregate_id="core",
            aggregate_type="CoreEngine",
            event_type="MissionRejected",
            payload={},
            metadata={},
            workspace_id="ws_1",
        )
    )
    gov.intercept(
        SystemEvent(
            event_id="evt_step_after_reset",
            timestamp=time.time(),
            correlation_id="m_quota_ns",
            causation_id="m_quota_ns",
            aggregate_id="agent",
            aggregate_type="AgentExecutor",
            event_type="CapabilityExecutionStarted",
            payload={"capability_name": "LLM_CAPABILITY"},
            metadata={},
            workspace_id="ws_1",
        )
    )


def test_task_b4_workspace_registry_sqlite_persistence_and_system_invariant(tmp_path):
    """WorkspaceRegistry persiste registros/bajas en SQLite tras reinicio y protege 'system'."""
    from jarvis.events.workspace_registry import WorkspaceRegistry

    prev_db = WorkspaceRegistry._db_path
    prev_set = set(WorkspaceRegistry._authorized_workspaces)
    db_file = str(tmp_path / "workspaces.db")
    try:
        WorkspaceRegistry.configure_persistence(db_file)
        WorkspaceRegistry.register("ws_persist_1")
        WorkspaceRegistry.register("ws_persist_2")
        WorkspaceRegistry.unregister("ws_persist_2")
        WorkspaceRegistry.unregister("system")  # invariante inmutable

        # Simular reinicio de proceso limpiando memoria y recargando desde SQLite
        WorkspaceRegistry.clear()
        assert WorkspaceRegistry.is_authorized("ws_persist_1") is False
        WorkspaceRegistry.reload()

        assert WorkspaceRegistry.is_authorized("system") is True
        assert WorkspaceRegistry.is_authorized("ws_persist_1") is True
        assert WorkspaceRegistry.is_authorized("ws_persist_2") is False
    finally:
        WorkspaceRegistry.configure_persistence(None)
        WorkspaceRegistry._db_path = prev_db
        WorkspaceRegistry._authorized_workspaces = prev_set


def test_task_b4_rate_limiter_bounded_lru_and_thread_safe():
    """RateLimiter acota memoria con max_keys y es thread-safe bajo contención."""
    from jarvis.resilience.rate_limiter import RateLimiter, RateLimiterExceededException

    limiter = RateLimiter(max_calls_per_window=2, window_seconds=10.0, max_keys=5)
    for idx in range(20):
        limiter.acquire(f"ws_fuzz_{idx}")
    assert len(limiter._calls) <= 5

    # Concurrencia: 10 hilos intentando adquirir misma clave con límite 3 -> exactamente 3 éxitos
    conc = RateLimiter(max_calls_per_window=3, window_seconds=10.0, max_keys=10)
    ok_count = 0
    rejected_count = 0
    count_lock = threading.Lock()

    def _hit():
        nonlocal ok_count, rejected_count
        try:
            conc.acquire("shared_ws")
            with count_lock:
                ok_count += 1
        except RateLimiterExceededException:
            with count_lock:
                rejected_count += 1

    threads = [threading.Thread(target=_hit) for _ in range(10)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=3.0)
    assert ok_count == 3
    assert rejected_count == 7


def test_task_b4_plugin_sandbox_rejects_wildcard_and_loader_verifies_hmac():
    """PluginSandbox rechaza '*' siempre y PluginLoader valida firmas HMAC-SHA256."""
    from jarvis.plugins.contracts import PluginManifest, PluginMetadata, PluginSignature, PluginState
    from jarvis.plugins.loader import PluginLoader, PluginRegistry
    from jarvis.plugins.sandbox import PluginSandbox

    meta = PluginMetadata(plugin_id="plug_1", name="Plug 1", version="1.0.0", author="team")
    bad_wildcard_sig = PluginSignature(plugin_id="plug_1", version="1.0.0", hash_signature="h", author="team")
    wildcard_manifest = PluginManifest(metadata=meta, signature=bad_wildcard_sig, permissions=["*"])

    sandbox = PluginSandbox(allowed_permissions=["read", "*"])
    assert sandbox.validate_manifest(wildcard_manifest) is False

    # Firma HMAC obligatoria cuando signing_key está configurada
    unsigned_manifest = PluginManifest(
        metadata=meta,
        signature=PluginSignature(plugin_id="plug_1", version="1.0.0", hash_signature="forged_hash", author="team"),
        capabilities=["cap_a"],
        permissions=["read"],
    )
    reg = PluginRegistry()
    loader = PluginLoader(reg, signing_key="plugin-master-hmac-secret", require_valid_signature=True)
    assert loader.load_plugin(unsigned_manifest) is False
    assert reg.get_state("plug_1") is None

    valid_sig_hash = PluginLoader.sign_manifest(unsigned_manifest, "plugin-master-hmac-secret")
    signed_manifest = PluginManifest(
        metadata=meta,
        signature=PluginSignature(plugin_id="plug_1", version="1.0.0", hash_signature=valid_sig_hash, author="team"),
        capabilities=["cap_a"],
        permissions=["read"],
    )
    assert loader.load_plugin(signed_manifest) is True
    assert reg.get_state("plug_1") == PluginState.ENABLED

    # Alterar permisos tras firmar invalida HMAC
    tampered_manifest = PluginManifest(
        metadata=meta,
        signature=signed_manifest.signature,
        capabilities=["cap_a"],
        permissions=["read", "execute"],
    )
    assert loader.load_plugin(tampered_manifest) is False


def test_task_b4_constitution_validator_closes_evasion_vectors(tmp_path):
    """ConstitutionValidator detecta carpetas con 'tests' en el nombre, imports relativos a cognition y builtins."""
    from jarvis.bootstrap.constitution_validator import ConstitutionValidator

    # 1. Carpeta llamada 'my_tests_evil' NO debe saltarse la validación
    evil_dir = tmp_path / "my_tests_evil"
    evil_dir.mkdir()
    (evil_dir / "bad_builtins.py").write_text(
        "import builtins\nx = builtins.eval('1+1')\n",
        encoding="utf-8",
    )
    (evil_dir / "bad_rel_cognition.py").write_text(
        "from ..cognition.reasoning import ReasoningEngine\n",
        encoding="utf-8",
    )

    rep_bad = ConstitutionValidator(str(tmp_path)).validate()
    assert rep_bad.passed is False
    assert rep_bad.rules_checked == 5
    assert any("builtins" in v for v in rep_bad.violations)
    assert any("ADR-010" in v for v in rep_bad.violations)

    # 2. El codebase real sigue pasando 5/5 sin violaciones
    rep_real = ConstitutionValidator("codigo/jarvis").validate()
    assert rep_real.passed is True, rep_real.violations
    assert rep_real.rules_checked == 5
    assert rep_real.rules_passed == 5


