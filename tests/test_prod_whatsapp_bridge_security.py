"""
Suite P0 de Seguridad del Puente WhatsApp y Aislamiento Multi-Tenant (Fase 2):
- Pruebas en vivo contra el proceso real `node scripts/whatsapp_bridge/server.js`:
  - `GET /health` mínimo sin QR, JID ni errores internos.
  - Rechazo 401 sin/con `X-Jarvis-Bridge-Token` inválido en `/status`, `/send`, `/reconnect`, `/logout`.
  - Rechazo 415 si `Content-Type != application/json` y corte 413 en cuerpos > 2 MB.
  - Bloqueo anti-LFI en `send_media`: traversal `../`, ruta absoluta externa, symlink, extensión prohibida y > 16 MB.
  - Rate-limit token-bucket anti-ban (HTTP 429 + `Retry-After`).
- Pruebas FastAPI + `WhatsAppChannelAdapter` + `WhatsAppSendCapability`:
  - Validación obligatoria HMAC-SHA256 (`X-Jarvis-Webhook-Signature` + `X-Jarvis-Webhook-Timestamp` ±300 s + anti-replay).
  - Ignorar `workspace_id` inyectado en el cuerpo del webhook (anti-escape cross-tenant).
  - Aislamiento multi-tenant estricto de `whatsapp_policies` y `whatsapp_pending_items` en SQLite WAL + retención acotada en RAM.
  - Confirmación ADR-002 obligatoria en `WhatsAppSendCapability` siempre que `action == "send_media"` (incluso hacia `owner_phone`) + confinamiento anti-LFI.
  - Verificación de endurecimiento en `docker-compose.yml`, `scripts/whatsapp_bridge/Dockerfile` y `package-lock.json`.
"""

import hashlib
import hmac
import json
import os
from pathlib import Path
import socket
import subprocess
import time
import uuid

from fastapi.testclient import TestClient
import httpx
import pytest

from jarvis.agents.capabilities.whatsapp_capability import (
    WhatsAppSendCapability,
    resolve_safe_whatsapp_media_path,
)
from jarvis.agents.contracts import AgentTaskRequest, ExecutionContext
from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.container import DependencyContainer
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.gateway.api import app, get_container
from jarvis.gateway.whatsapp_adapter import WhatsAppChannelAdapter, WhatsAppInboundMessageRequest


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _sign_webhook(raw_body: bytes, secret: str, ts: int) -> dict[str, str]:
    ts_str = str(ts)
    sig = "sha256=" + hmac.new(
        secret.encode("utf-8"),
        f"{ts_str}.".encode("utf-8") + raw_body,
        hashlib.sha256,
    ).hexdigest()
    return {
        "Content-Type": "application/json",
        "X-Jarvis-Webhook-Timestamp": ts_str,
        "X-Jarvis-Webhook-Signature": sig,
    }


def test_p0_live_whatsapp_bridge_auth_csrf_lfi_and_ratelimit(tmp_path):
    """Levanta el proceso real `node scripts/whatsapp_bridge/server.js` y valida todos los controles P0."""
    port = _find_free_port()
    bridge_secret = "wa-live-bridge-secret-32-bytes!!"
    staging_dir = tmp_path / "media_staging"
    staging_dir.mkdir(parents=True, exist_ok=True)
    outside_secret = tmp_path / "secret.env"
    outside_secret.write_text("GEMINI_API_KEY=AIzaTopSecret", encoding="utf-8")

    # Archivo legítimo dentro de staging y archivo prohibido (.json) dentro de staging
    valid_pdf = staging_dir / "reporte.pdf"
    valid_pdf.write_bytes(b"%PDF-1.4\n%ok\n")
    disallowed_json = staging_dir / "creds.json"
    disallowed_json.write_text('{"priv":"secret"}', encoding="utf-8")

    # Symlink dentro de staging apuntando fuera (si el OS permite crearlo)
    symlink_path = staging_dir / "escape.txt"
    symlink_created = False
    try:
        os.symlink(str(outside_secret), str(symlink_path))
        symlink_created = True
    except (OSError, NotImplementedError):
        symlink_created = False

    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "production",
            "WA_BRIDGE_HOST": "127.0.0.1",
            "WA_BRIDGE_PORT": str(port),
            "WA_BRIDGE_SKIP_SOCKET": "1",
            "WA_AUTH_DIR": str(tmp_path / "auth_info"),
            "WA_MEDIA_STAGING_DIR": str(staging_dir),
            "JARVIS_WA_BRIDGE_SECRET": bridge_secret,
            "WA_RATE_LIMIT_BURST": "6",
            "WA_RATE_LIMIT_RPS": "0.1",
        }
    )

    bridge_script = str(Path("scripts/whatsapp_bridge/server.js").resolve())
    proc = subprocess.Popen(
        ["node", bridge_script],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    base_url = f"http://127.0.0.1:{port}"
    try:
        # Esperar arranque HTTP
        deadline = time.time() + 10.0
        ready = False
        while time.time() < deadline:
            try:
                r = httpx.get(f"{base_url}/health", timeout=0.5)
                if r.status_code == 200:
                    ready = True
                    break
            except Exception:
                time.sleep(0.1)
        assert ready, "whatsapp_bridge server.js no respondió en /health"

        # 1. GET /health mínimo sin QR, sin JID ni errores internos
        h = httpx.get(f"{base_url}/health", timeout=2.0)
        assert h.status_code == 200
        assert h.json() == {"status": "ok"}

        # 2. Todas las rutas protegidas rechazan 401 sin token o con token incorrecto
        for method, route in (
            ("GET", "/status"),
            ("POST", "/send"),
            ("POST", "/reconnect"),
            ("POST", "/logout"),
        ):
            r_no = httpx.request(method, f"{base_url}{route}", headers={"Content-Type": "application/json"}, content="{}", timeout=2.0)
            assert r_no.status_code == 401, f"{method} {route} sin token debía dar 401, dio {r_no.status_code}"
            r_bad = httpx.request(
                method,
                f"{base_url}{route}",
                headers={"Content-Type": "application/json", "X-Jarvis-Bridge-Token": "wrong-token"},
                content="{}",
                timeout=2.0,
            )
            assert r_bad.status_code == 401

        auth_hdrs = {"X-Jarvis-Bridge-Token": bridge_secret, "Content-Type": "application/json"}

        # 3. GET /status con token válido -> 200
        st = httpx.get(f"{base_url}/status", headers={"X-Jarvis-Bridge-Token": bridge_secret}, timeout=2.0)
        assert st.status_code == 200
        assert st.json()["bridge_status"] == "TEST_IDLE"

        # 4. POST con Content-Type: text/plain (simple-POST CSRF) -> 415
        csrf_r = httpx.post(
            f"{base_url}/send",
            headers={"X-Jarvis-Bridge-Token": bridge_secret, "Content-Type": "text/plain"},
            content='{"to":"5215512345678","message":"csrf"}',
            timeout=2.0,
        )
        assert csrf_r.status_code == 415

        # 5. Bloqueo anti-LFI en send_media (traversal, absoluto fuera, extensión prohibida, symlink)
        lfi_cases = [
            "../secret.env",
            str(outside_secret),
            str(disallowed_json),
        ]
        if symlink_created:
            lfi_cases.append(str(symlink_path))

        for bad_media in lfi_cases:
            r_lfi = httpx.post(
                f"{base_url}/send",
                headers=auth_hdrs,
                json={"action": "send_media", "to": "5215512345678", "media_path": bad_media},
                timeout=2.0,
            )
            assert r_lfi.status_code == 403, f"LFI debió dar 403 para {bad_media}, dio {r_lfi.status_code}: {r_lfi.text}"

        # Archivo válido dentro de staging pasa validación anti-LFI y llega al check de socket desconectado (503)
        r_ok_media = httpx.post(
            f"{base_url}/send",
            headers=auth_hdrs,
            json={"action": "send_media", "to": "5215512345678", "media_path": "reporte.pdf"},
            timeout=2.0,
        )
        assert r_ok_media.status_code == 503

        # 6. Rate-limit anti-ban: agotar burst -> 429 + Retry-After
        got_429 = False
        for _ in range(8):
            r_rl = httpx.post(
                f"{base_url}/send",
                headers=auth_hdrs,
                json={"action": "send_message", "to": "5215512345678", "message": "hola"},
                timeout=2.0,
            )
            if r_rl.status_code == 429:
                assert int(r_rl.headers.get("retry-after", "0")) >= 1
                got_429 = True
                break
        assert got_429, "El rate-limiter token-bucket anti-ban debió disparar HTTP 429"

        # 7. Cuerpo > 2 MB rechazado con 413 o corte de conexión
        oversized = '{"to":"5215512345678","message":"' + ("A" * (2 * 1024 * 1024 + 512)) + '"}'
        try:
            r_big = httpx.post(f"{base_url}/send", headers=auth_hdrs, content=oversized, timeout=5.0)
            assert r_big.status_code == 413
        except httpx.HTTPError:
            # Corte inmediato vía req.destroy() es igualmente válido y esperado
            pass
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            proc.kill()


def test_p0_whatsapp_webhook_hmac_antireplay_and_multitenant_isolation(tmp_path, monkeypatch):
    """Valida HMAC-SHA256, anti-replay ±300s, bloqueo de escape workspace_id y aislamiento multi-tenant SQLite."""
    api_token = "wa-multitenant-admin-token-32b!!"
    wa_secret = "wa-webhook-hmac-secret-32-bytes!"
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "true")
    monkeypatch.setenv("JARVIS_API_TOKEN", api_token)
    monkeypatch.setenv("JARVIS_WA_BRIDGE_SECRET", wa_secret)
    monkeypatch.delenv("JARVIS_WA_OWNER_PHONE", raising=False)
    monkeypatch.delenv("JARVIS_WA_WHITELIST", raising=False)

    ws_a = f"ws_wa_a_{uuid.uuid4().hex[:6]}"
    ws_b = f"ws_wa_b_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_a)
    WorkspaceRegistry.register(ws_b)

    cfg = SystemConfiguration(
        environment="test",
        infrastructure_mode="real",
        llm_provider="mock",
        db_path=str(tmp_path / "wa_mt_events.db"),
        vector_db_path=str(tmp_path / "wa_mt_vectors.db"),
        telemetry_db_path=str(tmp_path / "wa_mt_telemetry.db"),
    )
    container = DependencyContainer.build_default(cfg)
    app.dependency_overrides[get_container] = lambda: container
    try:
        with TestClient(app) as client:
            hdr_a = {"Authorization": f"Bearer {api_token}", "X-Workspace-ID": ws_a}
            hdr_b = {"Authorization": f"Bearer {api_token}", "X-Workspace-ID": ws_b}

            # 1. Políticas independientes por workspace en SQLite
            assert client.post(
                "/api/v1/channels/whatsapp/policy",
                json={"owner_phone": "5215511111111", "whitelist_phones": ["5215510000002"], "copilot_default": True},
                headers=hdr_a,
            ).status_code == 200
            assert client.post(
                "/api/v1/channels/whatsapp/policy",
                json={"owner_phone": "5215522222222", "whitelist_phones": ["5215520000002"], "copilot_default": True},
                headers=hdr_b,
            ).status_code == 200

            st_a = client.get("/api/v1/channels/whatsapp/status", headers=hdr_a).json()
            st_b = client.get("/api/v1/channels/whatsapp/status", headers=hdr_b).json()
            assert st_a["policy"]["owner_phone"] == "5215511111111"
            assert st_b["policy"]["owner_phone"] == "5215522222222"

            # 2. Webhook sin firma HMAC -> 401
            body_dict = {
                "from": "5215599990001@s.whatsapp.net",
                "sender_name": "Externo",
                "text": "Quiero información",
                "workspace_id": ws_b,  # Intento de escape cross-tenant en el body
            }
            raw_body = json.dumps(body_dict).encode("utf-8")
            assert client.post(
                "/api/v1/channels/whatsapp/webhook?auto_send=false",
                content=raw_body,
                headers={**hdr_a, "Content-Type": "application/json"},
            ).status_code == 401

            # 3. Webhook con firma HMAC inválida -> 401
            assert client.post(
                "/api/v1/channels/whatsapp/webhook?auto_send=false",
                content=raw_body,
                headers={
                    **hdr_a,
                    "Content-Type": "application/json",
                    "X-Jarvis-Webhook-Timestamp": str(int(time.time())),
                    "X-Jarvis-Webhook-Signature": "sha256=" + ("0" * 64),
                },
            ).status_code == 401

            # 4. Webhook con timestamp expirado (> 300 s) -> 401
            old_ts = int(time.time()) - 400
            assert client.post(
                "/api/v1/channels/whatsapp/webhook?auto_send=false",
                content=raw_body,
                headers={**hdr_a, **_sign_webhook(raw_body, wa_secret, old_ts)},
            ).status_code == 401

            # 5. Webhook firmado válido: IGNORA payload["workspace_id"]=ws_b y procesa en ws_a
            now_ts = int(time.time())
            signed_hdrs = {**hdr_a, **_sign_webhook(raw_body, wa_secret, now_ts)}
            ok_wh = client.post(
                "/api/v1/channels/whatsapp/webhook?auto_send=false",
                content=raw_body,
                headers=signed_hdrs,
            )
            assert ok_wh.status_code == 200
            item_id = ok_wh.json()["results"][0]["pending_item_id"]
            assert item_id

            # 6. Anti-replay: reenviar exactamente la misma petición firmada -> 401
            replay_wh = client.post(
                "/api/v1/channels/whatsapp/webhook?auto_send=false",
                content=raw_body,
                headers=signed_hdrs,
            )
            assert replay_wh.status_code == 401

            # 7. Aislamiento de cola pendiente: ws_a ve 1 ítem, ws_b ve 0 y NO puede decidir el ítem de ws_a
            assert client.get("/api/v1/channels/whatsapp/status", headers=hdr_a).json()["pending_count"] == 1
            assert client.get("/api/v1/channels/whatsapp/status", headers=hdr_b).json()["pending_count"] == 0

            cross_dec = client.post(
                f"/api/v1/channels/whatsapp/pending/{item_id}/decision",
                json={"approved": True, "auto_send": False},
                headers=hdr_b,
            )
            assert cross_dec.status_code == 404

            # ws_a sí decide su propio ítem
            own_dec = client.post(
                f"/api/v1/channels/whatsapp/pending/{item_id}/decision",
                json={"approved": False, "reason": "No autorizado", "auto_send": False},
                headers=hdr_a,
            )
            assert own_dec.status_code == 200
            assert own_dec.json()["pending"] == []
    finally:
        app.dependency_overrides.clear()
        container.shutdown_resources()
        WorkspaceRegistry.unregister(ws_a)
        WorkspaceRegistry.unregister(ws_b)


def test_p0_whatsapp_capability_send_media_adr002_and_anti_lfi(tmp_path):
    """WhatsAppSendCapability exige ADR-002 siempre en send_media (aun al OWNER) y bloquea LFI/symlinks."""
    staging = tmp_path / "staging"
    staging.mkdir()
    outside = tmp_path / ".env"
    outside.write_text("SECRET=123", encoding="utf-8")
    valid_doc = staging / "factura.pdf"
    valid_doc.write_bytes(b"%PDF-1.4\n")
    bad_ext = staging / "vault.json"
    bad_ext.write_text("{}", encoding="utf-8")

    captured_headers = {}

    def mock_handler(req: httpx.Request) -> httpx.Response:
        captured_headers.update(dict(req.headers))
        return httpx.Response(200, json={"ok": True, "id": "msg_1"})

    cap = WhatsAppSendCapability(
        bridge_url="http://127.0.0.1:8090",
        owner_phone="5215511111111",
        http_transport=httpx.MockTransport(mock_handler),
        bridge_secret="cap-secret-32-bytes-minimum-ok!!",
        media_staging_dir=str(staging),
    )

    # 1. send_media hacia el MISMO owner_phone SIEMPRE exige ADR-002
    req_owner_media = AgentTaskRequest(
        task_id="t1",
        mission_id="m1",
        agent_type="WHATSAPP_CAPABILITY",
        objective="enviar archivo al owner",
        parameters={"action": "send_media", "to": "5215511111111", "media_path": "factura.pdf"},
        execution_context=ExecutionContext(workspace_id="ws1", user_id="u1"),
    )
    assert cap.confirmation_required(req_owner_media) is True

    # 2. Traversal, ruta absoluta externa, extensión prohibida y UNC bloqueados
    for bad_path in ("../.env", str(outside), "vault.json", "\\\\server\\share\\file.pdf", "CON.pdf"):
        res_bad = cap.execute(
            AgentTaskRequest(
                task_id="t_bad",
                mission_id="m_bad",
                agent_type="WHATSAPP_CAPABILITY",
                objective="lfi",
                parameters={"action": "send_media", "to": "5215511111111", "media_path": bad_path},
                execution_context=ExecutionContext(workspace_id="ws1", user_id="u1"),
            )
        )
        assert res_bad.success is False, f"Debió bloquear {bad_path}"

    # Archivo > 16 MB rechazado
    big_file = staging / "huge.txt"
    with open(big_file, "wb") as fh:
        fh.seek(16 * 1024 * 1024 + 1)
        fh.write(b"x")
    with pytest.raises(PermissionError, match="16 MB"):
        resolve_safe_whatsapp_media_path("huge.txt", staging_dir=str(staging))

    # 3. Archivo válido en staging -> éxito + cabecera X-Jarvis-Bridge-Token enviada
    res_ok = cap.execute(req_owner_media)
    assert res_ok.success is True
    assert captured_headers.get("x-jarvis-bridge-token") == "cap-secret-32-bytes-minimum-ok!!"


def test_p0_whatsapp_adapter_bounded_retention_and_docker_supply_chain(tmp_path):
    """Verifica retención acotada en RAM y endurecimiento de Docker / package-lock.json."""
    adapter = WhatsAppChannelAdapter(db_path=str(tmp_path / "ret.db"), max_pending_items=10)
    try:
        for i in range(25):
            adapter.process_inbound(
                WhatsAppInboundMessageRequest(
                    sender_phone=f"521550000{i:04d}",
                    text=f"Consulta {i}",
                    workspace_id="ws_ret",
                ),
                auto_send=False,
            )
        assert len(adapter._pending_items) <= 10
    finally:
        adapter.close()

    compose_text = Path("docker-compose.yml").read_text(encoding="utf-8")
    assert "8090:8090" not in compose_text
    assert "jarvis_internal" in compose_text
    assert 'expose:\n      - "8090"' in compose_text

    dockerfile_text = Path("scripts/whatsapp_bridge/Dockerfile").read_text(encoding="utf-8")
    assert "npm ci --omit=dev" in dockerfile_text
    final_stage = dockerfile_text.split("FROM node:20-alpine")[-1]
    assert "apk add" not in final_stage and "git" not in final_stage

    lock_path = Path("scripts/whatsapp_bridge/package-lock.json")
    assert lock_path.is_file()
    lock_json = json.loads(lock_path.read_text(encoding="utf-8"))
    assert lock_json.get("lockfileVersion") in (2, 3)
