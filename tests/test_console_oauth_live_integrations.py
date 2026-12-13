"""
Pruebas integrales de Track A:
- FileBackedSecretProvider (Fernet atómico + .vault_key persistente)
- GoogleOAuthManager (PKCE, state TTL/single-use, token exchange, status precedence, disconnect)
- Alineación CLI real de GmailCapability y GoogleDriveCapability (+ refresh-token fallback Drive)
- ConversationStore (get_history intacto + get_history_detailed + list_sessions)
- DI Wiring (SecretVault, GoogleOAuthManager, capabilities)
- Gateway API (WhatsApp bridge proxy, Sessions, Memory, Skills Catalog, Google OAuth, Gmail/Drive quick)
"""

import json
import subprocess
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any, Dict, List

import httpx
import pytest
from fastapi.testclient import TestClient

from jarvis.agents.capabilities.gdrive_capability import GoogleDriveCapability
from jarvis.agents.capabilities.gmail_capability import GmailCapability
from jarvis.agents.contracts import AgentTaskRequest, ExecutionContext
from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.container import DependencyContainer
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.gateway.api import app, get_container
from jarvis.memory.conversation_store import ConversationStore
from jarvis.security import (
    EncodedSecretProvider,
    FileBackedSecretProvider,
    GoogleOAuthManager,
)


def _make_real_container(tmp_path: Path, prefix: str = "tracka") -> DependencyContainer:
    config = SystemConfiguration(
        environment="test",
        infrastructure_mode="real",
        llm_provider="mock",
        db_path=str(tmp_path / f"{prefix}_events.db"),
        vector_db_path=str(tmp_path / f"{prefix}_vectors.db"),
        telemetry_db_path=str(tmp_path / f"{prefix}_telemetry.db"),
    )
    return DependencyContainer.build_default(config)


def test_file_backed_secret_provider_persists_across_restarts(tmp_path, monkeypatch):
    monkeypatch.delenv("JARVIS_SECRET_MASTER_KEY", raising=False)
    vault_file = tmp_path / "nested" / "oauth_vault.json"

    vault1 = FileBackedSecretProvider(vault_path=str(vault_file))
    assert vault_file.parent.is_dir()
    assert (vault_file.parent / ".vault_key").is_file()

    vault1.set_secret("GOOGLE_ACCESS_TOKEN", "ya29.super-secret-token")
    vault1.set_secret("GOOGLE_REFRESH_TOKEN", "1//refresh-token-xyz")
    assert vault1.has_secret("GOOGLE_ACCESS_TOKEN") is True
    assert vault1.has_secret("MISSING_KEY") is False

    raw_disk = vault_file.read_text(encoding="utf-8")
    assert "ya29.super-secret-token" not in raw_disk
    assert "1//refresh-token-xyz" not in raw_disk
    parsed = json.loads(raw_disk)
    assert "GOOGLE_ACCESS_TOKEN" in parsed

    # Nueva instancia recarga .vault_key y descifra sin pérdida
    vault2 = FileBackedSecretProvider(vault_path=str(vault_file))
    assert vault2.get_secret("GOOGLE_ACCESS_TOKEN") == "ya29.super-secret-token"
    assert vault2.get_secret("GOOGLE_REFRESH_TOKEN") == "1//refresh-token-xyz"

    vault2.delete_secret("GOOGLE_ACCESS_TOKEN")
    assert vault2.has_secret("GOOGLE_ACCESS_TOKEN") is False

    vault3 = FileBackedSecretProvider(vault_path=str(vault_file))
    assert vault3.get_secret("GOOGLE_ACCESS_TOKEN") is None
    assert vault3.get_secret("GOOGLE_REFRESH_TOKEN") == "1//refresh-token-xyz"


def test_google_oauth_manager_pkce_status_and_lifecycle(tmp_path, monkeypatch):
    for k in (
        "GMAIL_ACCESS_TOKEN",
        "GDRIVE_ACCESS_TOKEN",
        "GOOGLE_ACCESS_TOKEN",
        "GOOGLE_REFRESH_TOKEN",
        "GOOGLE_CLIENT_ID",
        "GOOGLE_CLIENT_SECRET",
        "GOOGLE_CONNECTED_EMAIL",
        "JARVIS_SECRET_MASTER_KEY",
    ):
        monkeypatch.delenv(k, raising=False)

    monkeypatch.setattr("jarvis.security.google_oauth.shutil.which", lambda name: None)
    vault = FileBackedSecretProvider(vault_path=str(tmp_path / "oauth_vault.json"))

    token_requests: List[Dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if request.method == "POST" and url == "https://oauth2.googleapis.com/token":
            body = urllib.parse.parse_qs(request.content.decode("utf-8"))
            token_requests.append(body)
            return httpx.Response(
                200,
                json={
                    "access_token": "ya29.oauth_access_123",
                    "refresh_token": "1//oauth_refresh_456",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                },
            )
        if request.method == "GET" and url == "https://www.googleapis.com/oauth2/v2/userinfo":
            assert request.headers.get("Authorization") == "Bearer ya29.oauth_access_123"
            return httpx.Response(200, json={"email": "stark@jarvis.ai"})
        return httpx.Response(404, json={"error": "unexpected"})

    mgr = GoogleOAuthManager(
        secret_vault=vault,
        default_redirect_uri="http://127.0.0.1:8000/api/v1/integrations/google/oauth/callback",
        transport=httpx.MockTransport(handler),
    )

    # 1. Precedencia de status: none -> cli -> env -> oauth_vault
    st_none = mgr.get_status()
    assert st_none["configured"] is False
    assert st_none["auth_source"] == "none"
    assert st_none["has_client_credentials"] is False

    monkeypatch.setattr("jarvis.security.google_oauth.shutil.which", lambda name: "/usr/bin/gmail" if name == "gmail" else None)
    st_cli = mgr.get_status()
    assert st_cli["configured"] is True
    assert st_cli["auth_source"] == "cli"
    assert st_cli["gmail_cli_available"] is True

    monkeypatch.setenv("GOOGLE_ACCESS_TOKEN", "env-tok")
    assert mgr.get_status()["auth_source"] == "env"
    monkeypatch.delenv("GOOGLE_ACCESS_TOKEN", raising=False)

    # 2. Guardar credenciales y flujo PKCE particionado por (workspace_id, user_id)
    cfg_res = mgr.save_client_credentials(
        "cid-123.apps.googleusercontent.com",
        "csec-999",
        workspace_id="ws_alpha",
    )
    assert cfg_res["ok"] is True
    assert mgr.get_status(workspace_id="ws_alpha")["has_client_credentials"] is True
    # Aislamiento cross-workspace: ws_beta no ve las credenciales de ws_alpha
    assert mgr.get_status(workspace_id="ws_beta")["has_client_credentials"] is False

    start_res = mgr.start_authorization(workspace_id="ws_alpha")
    parsed_url = urllib.parse.urlparse(start_res["authorization_url"])
    qs = urllib.parse.parse_qs(parsed_url.query)
    assert parsed_url.netloc == "accounts.google.com"
    assert qs["access_type"] == ["offline"]
    assert qs["prompt"] == ["consent"]
    assert qs["code_challenge_method"] == ["S256"]
    assert qs["state"] == [start_res["state"]]
    for required_scope in (
        "https://www.googleapis.com/auth/gmail.modify",
        "https://www.googleapis.com/auth/gmail.compose",
        "https://www.googleapis.com/auth/gmail.send",
        "https://www.googleapis.com/auth/drive",
        "https://www.googleapis.com/auth/userinfo.email",
    ):
        assert required_scope in qs["scope"][0]

    # 3. Callback intercambia code + code_verifier y persiste en bóveda bajo clave particionada
    cb_res = mgr.handle_callback(code="auth-code-abc", state=start_res["state"])
    assert cb_res == {
        "ok": True,
        "connected_email": "stark@jarvis.ai",
        "workspace_id": "ws_alpha",
        "user_id": "default_user",
    }
    assert len(token_requests) == 1
    assert token_requests[0]["code"] == ["auth-code-abc"]
    assert len(token_requests[0]["code_verifier"][0]) >= 43
    assert vault.get_secret("oauth:google:ws_alpha:default_user:GOOGLE_ACCESS_TOKEN") == "ya29.oauth_access_123"
    assert vault.get_secret("oauth:google:ws_alpha:default_user:GOOGLE_REFRESH_TOKEN") == "1//oauth_refresh_456"
    assert vault.get_secret("oauth:google:ws_alpha:default_user:GOOGLE_CONNECTED_EMAIL") == "stark@jarvis.ai"

    st_vault = mgr.get_status(workspace_id="ws_alpha")
    assert st_vault["auth_source"] == "oauth_vault"
    assert st_vault["connected_email"] == "stark@jarvis.ai"
    assert mgr.get_status(workspace_id="ws_beta")["auth_source"] != "oauth_vault"
    assert mgr.get_access_token(workspace_id="ws_beta") is None

    # Single-use state: reutilizar debe fallar
    with pytest.raises(ValueError):
        mgr.handle_callback(code="auth-code-abc", state=start_res["state"])

    # 4. Disconnect limpia tokens de la bóveda para ws_alpha
    disc = mgr.disconnect(workspace_id="ws_alpha")
    assert disc["ok"] is True
    assert vault.has_secret("oauth:google:ws_alpha:default_user:GOOGLE_ACCESS_TOKEN") is False
    assert vault.has_secret("oauth:google:ws_alpha:default_user:GOOGLE_REFRESH_TOKEN") is False
    assert vault.has_secret("oauth:google:ws_alpha:default_user:GOOGLE_CONNECTED_EMAIL") is False


def test_gmail_capability_cli_alignment(monkeypatch):
    for k in ("GMAIL_ACCESS_TOKEN", "GOOGLE_ACCESS_TOKEN", "GOOGLE_REFRESH_TOKEN"):
        monkeypatch.delenv(k, raising=False)

    calls: List[Dict[str, Any]] = []

    def fake_run(cmd, **kwargs):
        calls.append({"cmd": list(cmd), "kwargs": dict(kwargs)})
        args = cmd[1:]
        if args[:2] == ["readonly", "search"]:
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=json.dumps([{"id": "m_cli_1", "from": "jefe@acme.test", "subject": "Urgente", "snippet": "Hola"}]),
                stderr="",
            )
        if args[:2] == ["readonly", "get"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="Contenido completo del mensaje", stderr="")
        if args[:2] == ["readonly", "read"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="Lectura por query", stderr="")
        if args[:2] in (["mutate", "create-draft"], ["mutate", "send"]):
            idx = args.index("--body-file")
            body_text = Path(args[idx + 1]).read_text(encoding="utf-8")
            calls[-1]["body_file_content"] = body_text
            return subprocess.CompletedProcess(cmd, 0, stdout="OK", stderr="")
        if args[:2] == ["mutate", "trash"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="Trashed", stderr="")
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="unknown")

    monkeypatch.setattr("jarvis.agents.capabilities.gmail_capability.subprocess.run", fake_run)
    cap = GmailCapability(cli_binary="/fake/bin/gmail")
    ctx = ExecutionContext(workspace_id="default_workspace", user_id="op")

    # Search normal
    res_list = cap.execute(
        AgentTaskRequest(
            task_id="t1",
            mission_id="m1",
            agent_type="GMAIL_CAPABILITY",
            objective="list",
            parameters={"action": "list_messages", "query": "is:unread", "max_results": 5},
            execution_context=ctx,
        )
    )
    assert res_list.success is True
    assert res_list.data["count"] == 1
    assert calls[-1]["cmd"] == ["/fake/bin/gmail", "readonly", "search", "is:unread", "--max", "5", "--json"]
    assert calls[-1]["kwargs"]["shell"] is False
    assert calls[-1]["kwargs"]["encoding"] == "utf-8"
    assert calls[-1]["kwargs"]["errors"] == "replace"

    # Search empezando con "-" usa "--"
    cap.execute(
        AgentTaskRequest(
            task_id="t2",
            mission_id="m2",
            agent_type="GMAIL_CAPABILITY",
            objective="list",
            parameters={"action": "list_messages", "query": "-from:spam@test", "max_results": 3},
            execution_context=ctx,
        )
    )
    assert calls[-1]["cmd"] == ["/fake/bin/gmail", "readonly", "search", "--max", "3", "--json", "--", "-from:spam@test"]

    # read_message con message_id -> readonly get
    res_get = cap.execute(
        AgentTaskRequest(
            task_id="t3",
            mission_id="m3",
            agent_type="GMAIL_CAPABILITY",
            objective="read",
            parameters={"action": "read_message", "message_id": "msg_99"},
            execution_context=ctx,
        )
    )
    assert res_get.success is True
    assert calls[-1]["cmd"] == ["/fake/bin/gmail", "readonly", "get", "msg_99"]

    # read_message con frase con espacios -> readonly read sin --json
    res_read = cap.execute(
        AgentTaskRequest(
            task_id="t4",
            mission_id="m4",
            agent_type="GMAIL_CAPABILITY",
            objective="read",
            parameters={"action": "read_message", "query": "factura abril"},
            execution_context=ctx,
        )
    )
    assert res_read.success is True
    assert calls[-1]["cmd"] == ["/fake/bin/gmail", "readonly", "read", "factura abril", "--max", "1"]

    # create_draft y send_email usan --md --body-file UTF-8
    res_draft = cap.execute(
        AgentTaskRequest(
            task_id="t5",
            mission_id="m5",
            agent_type="GMAIL_CAPABILITY",
            objective="draft",
            parameters={"action": "create_draft", "to": "a@b.com", "subject": "Hola", "body": "Cuerpo áéíóú"},
            execution_context=ctx,
        )
    )
    assert res_draft.success is True
    assert "--md" in calls[-1]["cmd"] and "--body-file" in calls[-1]["cmd"]
    assert calls[-1]["body_file_content"] == "Cuerpo áéíóú"

    res_send = cap.execute(
        AgentTaskRequest(
            task_id="t6",
            mission_id="m6",
            agent_type="GMAIL_CAPABILITY",
            objective="send",
            parameters={"action": "send_email", "to": "a@b.com", "subject": "Envío", "body": "Texto ñ"},
            execution_context=ctx,
        )
    )
    assert res_send.success is True
    assert "--md" in calls[-1]["cmd"] and "--body-file" in calls[-1]["cmd"]
    assert calls[-1]["body_file_content"] == "Texto ñ"

    # trash_message -> mutate trash
    res_trash = cap.execute(
        AgentTaskRequest(
            task_id="t7",
            mission_id="m7",
            agent_type="GMAIL_CAPABILITY",
            objective="trash",
            parameters={"action": "trash_message", "message_id": "msg_99"},
            execution_context=ctx,
        )
    )
    assert res_trash.success is True
    assert calls[-1]["cmd"] == ["/fake/bin/gmail", "mutate", "trash", "msg_99"]


def test_gdrive_capability_refresh_token_and_cli_alignment(tmp_path, monkeypatch):
    for k in ("GDRIVE_ACCESS_TOKEN", "GOOGLE_ACCESS_TOKEN", "GOOGLE_REFRESH_TOKEN", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET"):
        monkeypatch.delenv(k, raising=False)

    # 1. Refresh-token fallback en GoogleDriveCapability
    vault = EncodedSecretProvider()
    vault.set_secret("GOOGLE_REFRESH_TOKEN", "1//drv_refresh")
    vault.set_secret("GOOGLE_CLIENT_ID", "cid")
    vault.set_secret("GOOGLE_CLIENT_SECRET", "csec")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and str(request.url) == "https://oauth2.googleapis.com/token":
            return httpx.Response(200, json={"access_token": "ya29.refreshed_drive"})
        if request.method == "GET" and "/drive/v3/files" in str(request.url):
            assert request.headers.get("Authorization") == "Bearer ya29.refreshed_drive"
            return httpx.Response(200, json={"files": [{"id": "f1", "name": "Manual.pdf", "mimeType": "application/pdf"}]})
        return httpx.Response(404)

    cap_rest = GoogleDriveCapability(secret_vault=vault, transport=httpx.MockTransport(handler))
    ctx = ExecutionContext(workspace_id="default_workspace", user_id="op")
    res_rest = cap_rest.execute(
        AgentTaskRequest(
            task_id="td1",
            mission_id="md1",
            agent_type="GDRIVE_CAPABILITY",
            objective="list",
            parameters={"action": "list_files"},
            execution_context=ctx,
        )
    )
    assert res_rest.success is True
    assert vault.get_secret("oauth:google:default_workspace:op:GDRIVE_ACCESS_TOKEN") == "ya29.refreshed_drive"
    assert vault.get_secret("oauth:google:default_workspace:op:GOOGLE_ACCESS_TOKEN") == "ya29.refreshed_drive"

    # 2. CLI alignment (list_files, search_files, read_file_content fallback, sync_knowledge_folder)
    calls: List[List[str]] = []

    def fake_run(cmd, **kwargs):
        calls.append(list(cmd))
        args = cmd[1:]
        assert kwargs["shell"] is False
        assert kwargs["encoding"] == "utf-8"
        assert kwargs["errors"] == "replace"
        if args[:2] == ["readonly", "ls"]:
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout="doc_cli_1\tArquitectura.txt\ttext/plain\n",
                stderr="",
            )
        if args[:2] == ["readonly", "search"]:
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout="doc_cli_2\tPresupuesto.md\ttext/markdown\n",
                stderr="",
            )
        if args[:2] == ["readonly", "export"]:
            # Simular archivo binario no exportable para probar fallback a download
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="export unsupported")
        if args[:2] == ["readonly", "download"]:
            out_idx = args.index("--out")
            Path(args[out_idx + 1]).write_text("Contenido descargado de Drive CLI", encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, stdout="downloaded", stderr="")
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="unknown")

    monkeypatch.setattr("jarvis.agents.capabilities.gdrive_capability.subprocess.run", fake_run)
    ws_id = f"ws_drv_cli_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    container = _make_real_container(tmp_path, "drv_cli")
    try:
        mem = container.resolve("MemoryEngine")
        cap_cli = GoogleDriveCapability(memory_engine=mem, cli_binary="/fake/bin/gdrive")
        ctx_ws = ExecutionContext(workspace_id=ws_id, user_id="op")

        r_ls = cap_cli.execute(
            AgentTaskRequest(
                task_id="td2",
                mission_id="md2",
                agent_type="GDRIVE_CAPABILITY",
                objective="ls",
                parameters={"action": "list_files", "folder_id": "fld1", "max_results": 10},
                execution_context=ctx_ws,
            )
        )
        assert r_ls.success is True
        assert r_ls.data["files"][0]["id"] == "doc_cli_1"
        assert calls[-1] == ["/fake/bin/gdrive", "readonly", "ls", "fld1", "--max", "10"]

        r_search = cap_cli.execute(
            AgentTaskRequest(
                task_id="td3",
                mission_id="md3",
                agent_type="GDRIVE_CAPABILITY",
                objective="search",
                parameters={"action": "search_files", "query": "Presu", "folder_id": "fld1"},
                execution_context=ctx_ws,
            )
        )
        assert r_search.success is True
        assert r_search.data["files"][0]["name"] == "Presupuesto.md"
        assert calls[-1] == ["/fake/bin/gdrive", "readonly", "search", "--name-contains", "Presu", "--parent-id", "fld1"]

        r_read = cap_cli.execute(
            AgentTaskRequest(
                task_id="td4",
                mission_id="md4",
                agent_type="GDRIVE_CAPABILITY",
                objective="read",
                parameters={"action": "read_file_content", "file_id": "doc_cli_1"},
                execution_context=ctx_ws,
            )
        )
        assert r_read.success is True
        assert "Contenido descargado de Drive CLI" in r_read.output_text

        r_sync = cap_cli.execute(
            AgentTaskRequest(
                task_id="td5",
                mission_id="md5",
                agent_type="GDRIVE_CAPABILITY",
                objective="sync",
                parameters={"action": "sync_knowledge_folder", "folder_id": "fld1"},
                execution_context=ctx_ws,
            )
        )
        assert r_sync.success is True
        assert r_sync.data["documents_count"] == 1
        assert r_sync.data["indexed_chunks"] >= 1
    finally:
        container.shutdown_resources()
        WorkspaceRegistry.unregister(ws_id)


def test_conversation_store_detailed_and_list_sessions(tmp_path):
    for db_path in (None, str(tmp_path / "conv.db")):
        store = ConversationStore(db_path=db_path)
        try:
            store.append_turn("ws_a", "sess_1", "user", "Hola JARVIS")
            time.sleep(0.01)
            store.append_turn("ws_a", "sess_1", "assistant", "Hola operador")
            time.sleep(0.01)
            store.append_turn("ws_a", "sess_2", "user", "Revisar métricas")
            store.append_turn("ws_b", "sess_other", "user", "Secreto otro workspace")

            # get_history conserva contrato original
            hist = store.get_history("ws_a", "sess_1")
            assert hist == [
                {"role": "user", "content": "Hola JARVIS"},
                {"role": "assistant", "content": "Hola operador"},
            ]

            detailed = store.get_history_detailed("ws_a", "sess_1")
            assert len(detailed) == 2
            assert detailed[0]["role"] == "user"
            assert isinstance(detailed[0]["timestamp"], float)

            sessions_a = store.list_sessions("ws_a")
            assert [s["session_id"] for s in sessions_a] == ["sess_2", "sess_1"]
            assert sessions_a[1]["turn_count"] == 2
            assert "Hola operador" in sessions_a[1]["preview"]
        finally:
            store.close()


def test_gateway_console_sessions_memory_catalog_whatsapp_and_google_oauth(tmp_path, monkeypatch):
    tok = "tracka-admin-token-9f99-strong"
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "true")
    monkeypatch.setenv("JARVIS_API_TOKEN", tok)
    monkeypatch.setenv("JARVIS_SKILLS_DIR", str(Path("skills").resolve()))
    for k in ("GMAIL_ACCESS_TOKEN", "GDRIVE_ACCESS_TOKEN", "GOOGLE_ACCESS_TOKEN", "GOOGLE_REFRESH_TOKEN"):
        monkeypatch.delenv(k, raising=False)

    ws_id = f"ws_tracka_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    container = _make_real_container(tmp_path, "gw_tracka")
    headers = {"Authorization": f"Bearer {tok}", "X-Workspace-ID": ws_id}

    # Sustituir transporte de GoogleOAuthManager por MockTransport determinista
    def oauth_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if request.method == "POST" and url == "https://oauth2.googleapis.com/token":
            return httpx.Response(200, json={"access_token": "ya29.gw_tok", "refresh_token": "1//gw_ref"})
        if request.method == "GET" and url == "https://www.googleapis.com/oauth2/v2/userinfo":
            return httpx.Response(200, json={"email": "operator@jarvis.local"})
        return httpx.Response(404)

    vault = container.resolve("SecretVault")
    assert isinstance(vault, FileBackedSecretProvider)
    container.register_instance(
        "GoogleOAuthManager",
        GoogleOAuthManager(secret_vault=vault, transport=httpx.MockTransport(oauth_handler)),
    )

    # Sembrar turnos en ConversationStore
    conv_store: ConversationStore = container.resolve("ConversationStore")
    conv_store.append_turn(ws_id, "sess_ui_1", "user", "Estado del cluster")
    conv_store.append_turn(ws_id, "sess_ui_1", "assistant", "Todo operativo")

    # Mock de httpx para WhatsApp bridge status + control (validando propagación de X-Jarvis-Bridge-Token)
    monkeypatch.setenv("JARVIS_WA_BRIDGE_SECRET", "console-bridge-secret-32bytes!!")

    def fake_wa_get(url: str, headers=None, timeout: float = 1.2):
        if url.endswith("/status"):
            assert (headers or {}).get("X-Jarvis-Bridge-Token") == "console-bridge-secret-32bytes!!"
            return httpx.Response(
                200,
                json={
                    "status": "ok",
                    "bridge_status": "awaiting_qr",
                    "connected": False,
                    "qr_data_url": "data:image/png;base64,FAKEQR",
                    "user": None,
                    "lastError": None,
                },
            )
        return httpx.Response(404)

    def fake_wa_post(url: str, json=None, headers=None, timeout: float = 5.0):
        assert (headers or {}).get("X-Jarvis-Bridge-Token") == "console-bridge-secret-32bytes!!"
        assert (headers or {}).get("Content-Type") == "application/json"
        if url.endswith("/reconnect"):
            return httpx.Response(200, json={"restarted": True})
        if url.endswith("/logout"):
            return httpx.Response(200, json={"logged_out": True})
        return httpx.Response(404)

    monkeypatch.setattr("jarvis.gateway.api.httpx.get", fake_wa_get)
    monkeypatch.setattr("jarvis.gateway.api.httpx.post", fake_wa_post)

    app.dependency_overrides[get_container] = lambda: container
    try:
        with TestClient(app) as client:
            # 1. Fail-closed 401 sin Bearer
            assert client.get("/api/v1/sessions", headers={"X-Workspace-ID": ws_id}).status_code == 401
            assert client.get("/api/v1/skills/catalog", headers={"X-Workspace-ID": ws_id}).status_code == 401

            # 2. WhatsApp status probe_bridge=true y bridge control
            wa_st = client.get("/api/v1/channels/whatsapp/status?probe_bridge=true", headers=headers)
            assert wa_st.status_code == 200
            bh = wa_st.json()["bridge_health"]
            assert bh["status"] == "ok"
            assert bh["bridge_status"] == "awaiting_qr"
            assert bh["qr_data_url"] == "data:image/png;base64,FAKEQR"

            assert client.post("/api/v1/channels/whatsapp/bridge/reconnect", headers=headers).json()["ok"] is True
            assert client.post("/api/v1/channels/whatsapp/bridge/logout", headers=headers).json()["ok"] is True
            assert client.post("/api/v1/channels/whatsapp/bridge/invalid", headers=headers).status_code == 400

            # 3. Sessions API
            sess_list = client.get("/api/v1/sessions", headers=headers)
            assert sess_list.status_code == 200
            assert sess_list.json()["sessions"][0]["session_id"] == "sess_ui_1"

            hist = client.get("/api/v1/sessions/sess_ui_1/history", headers=headers)
            assert hist.status_code == 200
            assert len(hist.json()["messages"]) == 2

            del_sess = client.delete("/api/v1/sessions/sess_ui_1", headers=headers)
            assert del_sess.status_code == 200 and del_sess.json()["deleted"] is True
            assert client.get("/api/v1/sessions/sess_ui_1/history", headers=headers).json()["messages"] == []

            # 4. Memory Search / Create / Delete & Skills Catalog
            mem_add = client.post(
                "/api/v1/memory",
                json={"content": "Runbook despliegue zero-downtime puerto 8000", "memory_type": "SEMANTIC"},
                headers=headers,
            )
            assert mem_add.status_code == 201
            mem_id = mem_add.json()["memory_id"]

            mem_search = client.get("/api/v1/memory/search?q=zero-downtime", headers=headers)
            assert mem_search.status_code == 200
            assert any(it["memory_id"] == mem_id for it in mem_search.json()["items"])

            mem_del = client.delete(f"/api/v1/memory/{mem_id}", headers=headers)
            assert mem_del.status_code == 200 and mem_del.json()["deleted"] is True

            cat = client.get("/api/v1/skills/catalog", headers=headers)
            assert cat.status_code == 200
            assert len(cat.json()["skills"]) >= 7
            assert "GMAIL_CAPABILITY" in cat.json()["capabilities"]

            # 5. Google OAuth2 flow vía Gateway
            cfg = client.post(
                "/api/v1/integrations/google/oauth/config",
                json={"client_id": "cid-gw", "client_secret": "csec-gw"},
                headers=headers,
            )
            assert cfg.status_code == 200 and cfg.json()["has_client_credentials"] is True

            start = client.get("/api/v1/integrations/google/oauth/start", headers=headers)
            assert start.status_code == 200
            state = start.json()["state"]

            cb = client.get(f"/api/v1/integrations/google/oauth/callback?code=gw-code&state={state}")
            assert cb.status_code == 200
            assert "JARVIS_GOOGLE_OAUTH_OK" in cb.text
            assert "operator@jarvis.local" in cb.text

            g_status = client.get("/api/v1/integrations/google/status", headers=headers)
            assert g_status.status_code == 200
            assert g_status.json()["auth_source"] == "oauth_vault"
            assert g_status.json()["connected_email"] == "operator@jarvis.local"

            # 6. Quick Omnichannel Gmail & Drive routes (con capabilities cableadas a SecretVault)
            agent_engine = container.resolve("AgentEngine")
            gmail_cap = agent_engine.capability_registry.resolve("GMAIL_CAPABILITY")
            drive_cap = agent_engine.capability_registry.resolve("GDRIVE_CAPABILITY")
            gmail_cap._transport = httpx.MockTransport(
                lambda req: httpx.Response(200, json={"messages": [{"id": "gm1"}]})
                if "messages?" in str(req.url)
                else httpx.Response(
                    200,
                    json={
                        "id": "gm1",
                        "snippet": "Resumen",
                        "payload": {"headers": [{"name": "From", "value": "ceo@acme.test"}, {"name": "Subject", "value": "OK"}]},
                    },
                )
            )
            drive_cap._transport = httpx.MockTransport(
                lambda req: httpx.Response(200, json={"files": [{"id": "gd1", "name": "Roadmap.md", "mimeType": "text/markdown"}]})
            )

            gm_res = client.get("/api/v1/integrations/gmail/messages?q=is:unread", headers=headers)
            assert gm_res.status_code == 200
            assert gm_res.json()["ok"] is True
            assert gm_res.json()["messages"][0]["subject"] == "OK"

            gd_res = client.get("/api/v1/integrations/gdrive/files?q=Roadmap", headers=headers)
            assert gd_res.status_code == 200
            assert gd_res.json()["ok"] is True
            assert gd_res.json()["files"][0]["name"] == "Roadmap.md"

            # Disconnect
            disc = client.post("/api/v1/integrations/google/oauth/disconnect", headers=headers)
            assert disc.status_code == 200 and disc.json()["disconnected"] is True
    finally:
        app.dependency_overrides.clear()
        container.shutdown_resources()
        WorkspaceRegistry.unregister(ws_id)
