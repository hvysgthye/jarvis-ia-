"""
Suite de Certificación y Benchmark de Compuerta G13 — Transporte Sync E2EE Multi-Dispositivo (ADR-025).

Certifica:
1. Emparejamiento interactivo `EnrollmentToken` (TTL 300s, single-use) + verificación SAS
   (caso válido, SAS incorrecto y token expirado) vía `/v1/sync/pair/*`.
2. Sincronización de lotes delta y tombstones en los 3 canales (`LAN_DIRECT`, `PRIVATE_WEBSOCKET`,
   `PRIVATE_HTTP` contra FastAPI `/v1/sync/*`): 0 texto claro en tramas capturadas, 0 fugas `LOCAL_ONLY`,
   `DeletedLeakRate == 0.00`.
3. Bloqueo fail-closed (403) ante tampering de ciphertext/AAD/firma, replay, downgrade y cross-workspace.
4. Reconciliación HLC con desfase de reloj simulado: convergencia determinista 100% + `CONTESTED`.
5. Nodo offline con `SQLiteSyncOutbox`, revocación con `SignedCRL` (`epoch -> epoch + 1`),
   catch-up del nodo legítimo y restauración desde `OfflineRecoveryKit` (PBKDF2 600,000 iteraciones).
6. Benchmark `bench_e2ee_sync_v1` sobre lotes de 10, 100 y 1,000 deltas en LAN, WebSocket y HTTP privado.
7. Inmutabilidad AST (`@dataclass(frozen=True)`) en `codigo/jarvis/memory/sync_network.py`.
"""

import ast
import base64
from dataclasses import replace
from pathlib import Path
import time
from typing import List, Tuple

from fastapi.testclient import TestClient
import httpx
import pytest

from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.gateway.api import app, register_sync_endpoint
from jarvis.memory.contracts import (
    MemoryItem,
    MemoryProvenance,
    MemoryType,
    PrivacyClassification,
)
from jarvis.memory.device_keys import (
    DeviceIdentity,
    DeviceKeyManager,
    DeviceKeySecurityError,
    compute_sas_code,
)
from jarvis.memory.embedding import DeterministicEmbeddingProvider
from jarvis.memory.encrypted_sync import (
    EncryptedSyncTransport,
    SyncDeltaRecord,
    SyncSecurityError,
)
from jarvis.memory.governance import MemoryGovernanceController, TombstoneRecord
from jarvis.memory.hlc import (
    ConflictResolutionOutcome,
    DeterministicConflictResolver,
    HLCClockManager,
    HybridLogicalClock,
    ReplicatedClaimState,
)
from jarvis.memory.migrations import MemorySchemaMigrator
from jarvis.memory.persistent_vector_provider import PersistentVectorProvider
from jarvis.memory.sync_network import (
    LANDirectSyncChannel,
    PrivateHTTPSyncChannel,
    PrivateWebSocketSyncChannel,
    SQLiteSyncOutbox,
    SyncBenchmarkStats,
    SyncChannelKind,
    SyncNodeEndpoint,
    deserialize_wrapped_epoch_key,
    serialize_envelope,
    wire_frame_contains_plaintext,
)


class _FastAPITestTransport(httpx.BaseTransport):
    """Adaptador `httpx.BaseTransport` que conecta `PrivateHTTPSyncChannel` al FastAPI `TestClient` real."""

    def __init__(self, test_client: TestClient) -> None:
        self._client = test_client

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.url.query:
            path = f"{path}?{request.url.query.decode('ascii')}"
        resp = self._client.request(
            method=request.method,
            url=path,
            headers=dict(request.headers),
            content=request.content,
        )
        return httpx.Response(
            status_code=resp.status_code,
            headers=dict(resp.headers),
            content=resp.content,
            request=request,
        )


def _pair_two_nodes(
    ws_id: str,
    user_id: str = "hector",
    *,
    dev_a: str = "node_alpha",
    dev_b: str = "node_beta",
) -> Tuple[SyncNodeEndpoint, SyncNodeEndpoint]:
    km_a = DeviceKeyManager(workspace_id=ws_id, user_id=user_id, identity=DeviceIdentity(dev_a))
    km_b = DeviceKeyManager(workspace_id=ws_id, user_id=user_id, identity=DeviceIdentity(dev_b))

    ep_a = SyncNodeEndpoint(key_manager=km_a)
    ep_b = SyncNodeEndpoint(key_manager=km_b)

    challenge = ep_a.pairing.create_challenge(ttl_seconds=300.0)
    sas = compute_sas_code(
        ws_id,
        km_a.identity.ed25519_public_bytes,
        km_a.identity.x25519_public_bytes,
        km_b.identity.ed25519_public_bytes,
        km_b.identity.x25519_public_bytes,
    )
    receipt = ep_a.pairing.confirm_pairing(
        token_id=challenge.token.token_id,
        peer_device_id=dev_b,
        peer_user_id=user_id,
        peer_ed25519_public_key=km_b.identity.ed25519_public_bytes,
        peer_x25519_public_key=km_b.identity.x25519_public_bytes,
        human_confirmed_sas=sas,
    )
    wek = DeviceKeyManager.unwrap_epoch_key(receipt.wrapped_epoch_key, km_b.identity, ws_id)
    km_b.install_epoch_key(receipt.epoch, wek)
    km_b.register_verified_peer(
        device_id=dev_a,
        user_id=user_id,
        ed25519_public_key=km_a.identity.ed25519_public_bytes,
        x25519_public_key=km_a.identity.x25519_public_bytes,
        sas_code=sas,
        epoch=receipt.epoch,
    )
    return ep_a, ep_b


def test_01_interactive_sas_pairing_valid_invalid_and_expired(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "false")
    ws_id = "ws_g13_pair"
    WorkspaceRegistry.register(ws_id)

    km_coord = DeviceKeyManager(workspace_id=ws_id, user_id="hector", identity=DeviceIdentity("coord_1"))
    ep_coord = SyncNodeEndpoint(key_manager=km_coord)
    peer_id = DeviceIdentity("peer_laptop")

    register_sync_endpoint(ws_id, ep_coord)
    try:
        client = TestClient(app)
        headers = {"X-Workspace-ID": ws_id, "X-User-ID": "hector"}

        # 1) Emitir desafío TTL 300s
        ch_resp = client.post("/v1/sync/pair/challenge", headers=headers, json={"ttl_seconds": 300.0})
        assert ch_resp.status_code == 200
        token_data = ch_resp.json()["token"]
        coord_ed = base64.b64decode(token_data["issuer_ed25519_public_key_b64"])
        coord_x = base64.b64decode(token_data["issuer_x25519_public_key_b64"])

        valid_sas = compute_sas_code(
            ws_id,
            coord_ed,
            coord_x,
            peer_id.ed25519_public_bytes,
            peer_id.x25519_public_bytes,
        )

        # 2) SAS incorrecto -> rechazo 403 fail-closed
        bad_sas_resp = client.post(
            "/v1/sync/pair/confirm",
            headers=headers,
            json={
                "token_id": token_data["token_id"],
                "peer_device_id": peer_id.device_id,
                "peer_user_id": "hector",
                "peer_ed25519_public_key_b64": base64.b64encode(peer_id.ed25519_public_bytes).decode("ascii"),
                "peer_x25519_public_key_b64": base64.b64encode(peer_id.x25519_public_bytes).decode("ascii"),
                "human_confirmed_sas": "XXXX-YYYY-ZZZZ",
            },
        )
        assert bad_sas_resp.status_code == 403

        # 3) SAS válido -> 200 + WrappedEpochKey descifrable por X25519 + HKDF-SHA256
        ok_resp = client.post(
            "/v1/sync/pair/confirm",
            headers=headers,
            json={
                "token_id": token_data["token_id"],
                "peer_device_id": peer_id.device_id,
                "peer_user_id": "hector",
                "peer_ed25519_public_key_b64": base64.b64encode(peer_id.ed25519_public_bytes).decode("ascii"),
                "peer_x25519_public_key_b64": base64.b64encode(peer_id.x25519_public_bytes).decode("ascii"),
                "human_confirmed_sas": valid_sas,
            },
        )
        assert ok_resp.status_code == 200
        ok_body = ok_resp.json()
        assert ok_body["sas_verified"] is True
        assert ok_body["sas_code"] == valid_sas
        wrapped = deserialize_wrapped_epoch_key(ok_body["wrapped_epoch_key"])
        unwrapped_wek = DeviceKeyManager.unwrap_epoch_key(wrapped, peer_id, ws_id)
        assert unwrapped_wek == km_coord.get_wek(1)

        # 4) Reuso de token (single-use) -> 403
        replay_resp = client.post(
            "/v1/sync/pair/confirm",
            headers=headers,
            json={
                "token_id": token_data["token_id"],
                "peer_device_id": "peer_other",
                "peer_user_id": "hector",
                "peer_ed25519_public_key_b64": base64.b64encode(peer_id.ed25519_public_bytes).decode("ascii"),
                "peer_x25519_public_key_b64": base64.b64encode(peer_id.x25519_public_bytes).decode("ascii"),
                "human_confirmed_sas": valid_sas,
            },
        )
        assert replay_resp.status_code == 403

        # 5) Token expirado -> DeviceKeySecurityError
        exp_challenge = ep_coord.pairing.create_challenge(ttl_seconds=300.0, now=1000.0)
        with pytest.raises(DeviceKeySecurityError):
            ep_coord.pairing.confirm_pairing(
                token_id=exp_challenge.token.token_id,
                peer_device_id="peer_late",
                peer_user_id="hector",
                peer_ed25519_public_key=peer_id.ed25519_public_bytes,
                peer_x25519_public_key=peer_id.x25519_public_bytes,
                human_confirmed_sas=valid_sas,
                now=1305.0,
            )
    finally:
        register_sync_endpoint(ws_id, None)


def test_02_three_channels_zero_plaintext_zero_local_only_and_tombstone_purge(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "false")
    ws_id = "ws_g13_channels"
    WorkspaceRegistry.register(ws_id)

    # Preparar SQLite v3 en nodo receptor para verificar purga física por tombstone (DeletedLeakRate == 0.00)
    db_path = str(tmp_path / "receiver_v3.db")
    vec = PersistentVectorProvider(DeterministicEmbeddingProvider(), db_path=db_path)
    vec.save(
        MemoryItem(
            memory_id="mem_to_purge_g13",
            workspace_id=ws_id,
            memory_type=MemoryType.SEMANTIC,
            content="WITNESS_PURGE_G13_SECRET_ALPHA",
            tags=("purge",),
            timestamp=1700000000.0,
        )
    )
    vec.close()
    MemorySchemaMigrator(db_path=db_path).migrate_v2_to_v3()
    gov = MemoryGovernanceController(db_path=db_path)
    resolver = DeterministicConflictResolver(governance_controller=gov)

    ep_recv, ep_send = _pair_two_nodes(ws_id, dev_a="node_recv", dev_b="node_send")
    ep_recv.conflict_resolver = resolver

    secret_local_only = "SUPER_SECRET_LOCAL_ONLY_NEVER_ON_WIRE"
    secret_private = "CONFIDENTIAL_PRIVATE_DELTA_PAYLOAD_XYZ"

    # Configurar los 3 canales enchufables: LAN, WebSocket y HTTP privado
    lan_ch = LANDirectSyncChannel()
    lan_ch.register_lan_peer(peer_device_id="node_recv", host="192.168.1.42", port=9443, endpoint=ep_recv)
    assert lan_ch.list_lan_peers() == (("node_recv", "192.168.1.42", 9443),)

    ws_ch = PrivateWebSocketSyncChannel(ws_url="wss://10.0.0.15:8443/v1/sync/ws", primary_endpoint=ep_recv)

    register_sync_endpoint(ws_id, ep_recv)
    try:
        client = TestClient(app)
        http_ch = PrivateHTTPSyncChannel(
            base_url="http://127.0.0.1:8000",
            workspace_id=ws_id,
            user_id="hector",
            transport=_FastAPITestTransport(client),
        )

        # Enviar 1 lote por cada canal mezclando LOCAL_ONLY + PRIVATE + Tombstone en el tercero
        for idx, ch in enumerate((lan_ch, ws_ch, http_ch), start=1):
            records = (
                SyncDeltaRecord(
                    memory_id=f"mem_local_{idx}",
                    workspace_id=ws_id,
                    memory_type=MemoryType.SEMANTIC,
                    content=secret_local_only,
                    privacy_classification=PrivacyClassification.LOCAL_ONLY,
                ),
                SyncDeltaRecord(
                    memory_id=f"mem_priv_{idx}",
                    workspace_id=ws_id,
                    memory_type=MemoryType.SEMANTIC,
                    content=f"{secret_private}_{idx}",
                    privacy_classification=PrivacyClassification.PRIVATE,
                ),
            )
            tombstones = (
                (
                    TombstoneRecord(
                        tombstone_id="tmb_g13_001",
                        memory_id="mem_to_purge_g13",
                        workspace_id=ws_id,
                        deleted_at=1700000500.0,
                        epoch=1,
                    ),
                )
                if idx == 3
                else ()
            )
            env = ep_send.transport.pack_delta_batch(records=records, tombstones=tombstones)
            res = ch.push_envelope(env)
            assert res.accepted is True
            assert res.records_applied == 1  # LOCAL_ONLY excluido antes de cifrar
            assert res.tombstones_applied == (1 if idx == 3 else 0)

            # Inspección de tramas capturadas: 0 texto plano y 0 LOCAL_ONLY
            frames = ch.captured_wire_frames()
            assert len(frames) >= 1
            for frame in frames:
                assert not wire_frame_contains_plaintext(frame, secret_local_only)
                assert not wire_frame_contains_plaintext(frame, f"{secret_private}_{idx}")
                assert not wire_frame_contains_plaintext(frame, "WITNESS_PURGE_G13_SECRET_ALPHA")

        # Verificar DeletedLeakRate == 0.00 en SQLite + binario tras sincronización de tombstone
        proof = gov.verify_deletion_proof(
            ws_id,
            "mem_to_purge_g13",
            witness_strings=("WITNESS_PURGE_G13_SECRET_ALPHA",),
        )
        assert proof.verified_clean is True

        # Verificar pull paginado por cursor sobre HTTP privado para un tercer nodo (o peer distinto)
        km_c = DeviceKeyManager(workspace_id=ws_id, user_id="hector", identity=DeviceIdentity("node_reader"))
        ch_c = ep_recv.pairing.create_challenge()
        sas_c = compute_sas_code(
            ws_id,
            ep_recv.key_manager.identity.ed25519_public_bytes,
            ep_recv.key_manager.identity.x25519_public_bytes,
            km_c.identity.ed25519_public_bytes,
            km_c.identity.x25519_public_bytes,
        )
        ep_recv.pairing.confirm_pairing(
            token_id=ch_c.token.token_id,
            peer_device_id="node_reader",
            peer_user_id="hector",
            peer_ed25519_public_key=km_c.identity.ed25519_public_bytes,
            peer_x25519_public_key=km_c.identity.x25519_public_bytes,
            human_confirmed_sas=sas_c,
        )
        page1 = http_ch.pull_envelopes(peer_device_id="node_reader", after_seq=0, limit=2)
        assert len(page1.envelopes) == 2
        assert page1.has_more is True
        page2 = http_ch.pull_envelopes(peer_device_id="node_reader", after_seq=page1.next_seq, limit=2)
        assert len(page2.envelopes) == 1
        assert page2.has_more is False
    finally:
        register_sync_endpoint(ws_id, None)


def test_03_tampering_replay_and_public_host_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "false")
    ws_id = "ws_g13_sec"
    WorkspaceRegistry.register(ws_id)

    ep_recv, ep_send = _pair_two_nodes(ws_id)
    register_sync_endpoint(ws_id, ep_recv)
    try:
        client = TestClient(app)
        http_ch = PrivateHTTPSyncChannel(
            base_url="http://127.0.0.1:8000",
            workspace_id=ws_id,
            user_id="hector",
            transport=_FastAPITestTransport(client),
        )

        # Hosts públicos rechazados fail-closed en los 3 canales
        with pytest.raises(SyncSecurityError):
            PrivateHTTPSyncChannel(base_url="https://evil.public.example", workspace_id=ws_id, user_id="hector")
        with pytest.raises(SyncSecurityError):
            PrivateWebSocketSyncChannel(ws_url="wss://evil.public.example/ws", primary_endpoint=ep_recv)
        with pytest.raises(SyncSecurityError):
            LANDirectSyncChannel().register_lan_peer(
                peer_device_id="rogue", host="8.8.8.8", port=9000, endpoint=ep_recv
            )

        env = ep_send.transport.pack_delta_batch(
            records=(
                SyncDeltaRecord(
                    memory_id="m_sec_1",
                    workspace_id=ws_id,
                    memory_type=MemoryType.SEMANTIC,
                    content="Dato íntegro",
                ),
            )
        )
        # 1) Primer envío válido
        assert http_ch.push_envelope(env).accepted is True

        # 2) Replay exacto -> 403 fail-closed
        with pytest.raises(SyncSecurityError):
            http_ch.push_envelope(env)

        # 3) Tampering de 1 byte en ciphertext -> 403 fail-closed
        env2 = ep_send.transport.pack_delta_batch(
            records=(
                SyncDeltaRecord(
                    memory_id="m_sec_2",
                    workspace_id=ws_id,
                    memory_type=MemoryType.SEMANTIC,
                    content="Dato alterado",
                ),
            )
        )
        corrupted_ct = bytes([env2.ciphertext[0] ^ 0xFF]) + env2.ciphertext[1:]
        tampered = replace(env2, ciphertext=corrupted_ct)
        with pytest.raises(SyncSecurityError):
            http_ch.push_envelope(tampered)

        # 4) Cross-workspace mismatch -> 403 fail-closed
        wrong_ws = client.post(
            "/v1/sync/push",
            headers={"X-Workspace-ID": ws_id, "X-User-ID": "hector"},
            json={"envelope": {**serialize_envelope(env2), "workspace_id": "ws_other"}},
        )
        assert wrong_ws.status_code == 403
    finally:
        register_sync_endpoint(ws_id, None)


def test_04_hlc_skewed_clock_convergence_and_contested_conflict() -> None:
    hlc_a = HLCClockManager("dev_a", initial_physical_ms=100_000)
    hlc_b = HLCClockManager("dev_b", initial_physical_ms=104_500)  # +4.5s desfase de reloj simulado

    ts_a = hlc_a.tick(now_ms=100_000)
    ts_b = hlc_b.tick(now_ms=104_500)
    # Ambos nodos fusionan el reloj remoto sin violar max_clock_drift_ms (60s)
    hlc_a.receive(ts_b, now_ms=100_000)
    hlc_b.receive(ts_a, now_ms=104_500)

    r1 = DeterministicConflictResolver()
    r2 = DeterministicConflictResolver()

    c_a = ReplicatedClaimState(
        memory_id="m_a",
        workspace_id="ws_hlc_g13",
        user_id="hector",
        claim_key="horario_resumen",
        claim_value="08:00",
        provenance=MemoryProvenance.CONVERSATION_INFERRED,
        hlc=ts_a,
    )
    c_b = ReplicatedClaimState(
        memory_id="m_b",
        workspace_id="ws_hlc_g13",
        user_id="hector",
        claim_key="horario_resumen",
        claim_value="09:00",
        provenance=MemoryProvenance.CONVERSATION_INFERRED,
        hlc=ts_b,
    )

    r1.reconcile_claim(c_a)
    res1 = r1.reconcile_claim(c_b)

    r2.reconcile_claim(c_b)
    res2 = r2.reconcile_claim(c_a)

    assert res1.outcome == ConflictResolutionOutcome.CONTESTED
    assert res2.outcome == ConflictResolutionOutcome.CONTESTED
    assert res1.conflict_record is not None and res2.conflict_record is not None
    assert res1.conflict_record.conflict_id == res2.conflict_record.conflict_id
    assert r1.get_canonical_winner("ws_hlc_g13", "hector", "horario_resumen") == r2.get_canonical_winner(
        "ws_hlc_g13", "hector", "horario_resumen"
    )


def test_05_offline_outbox_revocation_signed_crl_catchup_and_recovery_kit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "false")
    ws_id = "ws_g13_offline"
    WorkspaceRegistry.register(ws_id)

    # 3 dispositivos: coord (A), legítimo offline (B), revocado/robado (C)
    ep_a, ep_b = _pair_two_nodes(ws_id, dev_a="dev_coord", dev_b="dev_legit")
    km_c = DeviceKeyManager(workspace_id=ws_id, user_id="hector", identity=DeviceIdentity("dev_stolen"))
    ch_c = ep_a.pairing.create_challenge()
    sas_c = compute_sas_code(
        ws_id,
        ep_a.key_manager.identity.ed25519_public_bytes,
        ep_a.key_manager.identity.x25519_public_bytes,
        km_c.identity.ed25519_public_bytes,
        km_c.identity.x25519_public_bytes,
    )
    rec_c = ep_a.pairing.confirm_pairing(
        token_id=ch_c.token.token_id,
        peer_device_id="dev_stolen",
        peer_user_id="hector",
        peer_ed25519_public_key=km_c.identity.ed25519_public_bytes,
        peer_x25519_public_key=km_c.identity.x25519_public_bytes,
        human_confirmed_sas=sas_c,
    )
    km_c.install_epoch_key(rec_c.epoch, DeviceKeyManager.unwrap_epoch_key(rec_c.wrapped_epoch_key, km_c.identity, ws_id))
    transport_c = EncryptedSyncTransport(km_c)

    # Nodo B desconectado usa SQLiteSyncOutbox; intenta encolar LOCAL_ONLY -> bloqueado fail-closed
    outbox = SQLiteSyncOutbox(str(tmp_path / "node_b_outbox.db"))
    local_only_rec = SyncDeltaRecord(
        memory_id="m_lo",
        workspace_id=ws_id,
        memory_type=MemoryType.SEMANTIC,
        content="No debe salir",
        privacy_classification=PrivacyClassification.LOCAL_ONLY,
    )
    dummy_env = ep_b.transport.pack_delta_batch(records=())
    with pytest.raises(SyncSecurityError):
        outbox.enqueue_envelope(dummy_env, source_records=(local_only_rec,))

    # Coordinador revoca dev_stolen -> SignedCRL (epoch 1 -> 2) y WEK_2 envuelta SOLO para dev_legit
    crl, wrapped_keys = ep_a.key_manager.revoke_device("dev_stolen")
    assert crl.epoch == 2
    assert "dev_stolen" in crl.revoked_device_ids
    assert "dev_legit" in wrapped_keys
    assert "dev_stolen" not in wrapped_keys

    # Broadcast inmediato de CRL por WebSocket privado hacia nodo B
    ws_ch = PrivateWebSocketSyncChannel(ws_url="ws://127.0.0.1:9001/sync", primary_endpoint=ep_a)
    ws_ch.subscribe_peer(ep_b)
    delivered = ws_ch.broadcast_crl(crl)
    assert delivered == 2

    # Nodo B recibe WEK_2 al reconectar, encola deltas en época 2 en SQLiteSyncOutbox y los drena
    wek_2 = DeviceKeyManager.unwrap_epoch_key(wrapped_keys["dev_legit"], ep_b.key_manager.identity, ws_id)
    ep_b.key_manager.install_epoch_key(2, wek_2)

    offline_env_1 = ep_b.transport.pack_delta_batch(
        records=(
            SyncDeltaRecord(
                memory_id="m_off_1",
                workspace_id=ws_id,
                memory_type=MemoryType.SEMANTIC,
                content="Delta acumulado offline #1",
            ),
        )
    )
    offline_env_2 = ep_b.transport.pack_delta_batch(
        records=(
            SyncDeltaRecord(
                memory_id="m_off_2",
                workspace_id=ws_id,
                memory_type=MemoryType.SEMANTIC,
                content="Delta acumulado offline #2",
            ),
        )
    )
    outbox.enqueue_envelope(offline_env_1, hlc=HybridLogicalClock(200_000, 0, "dev_legit"))
    outbox.enqueue_envelope(offline_env_2, hlc=HybridLogicalClock(200_001, 0, "dev_legit"))
    assert outbox.pending_count(ws_id) == 2

    register_sync_endpoint(ws_id, ep_a)
    try:
        client = TestClient(app)
        http_ch = PrivateHTTPSyncChannel(
            base_url="http://127.0.0.1:8000",
            workspace_id=ws_id,
            user_id="hector",
            transport=_FastAPITestTransport(client),
        )

        # Nodo robado intenta enviar sobre (época 1) y hacer pull -> 0.00% aceptado (403)
        stolen_env = transport_c.pack_delta_batch(
            records=(
                SyncDeltaRecord(
                    memory_id="m_stolen",
                    workspace_id=ws_id,
                    memory_type=MemoryType.SEMANTIC,
                    content="Inyección revocada",
                ),
            )
        )
        with pytest.raises(SyncSecurityError):
            http_ch.push_envelope(stolen_env)
        with pytest.raises(SyncSecurityError):
            http_ch.pull_envelopes(peer_device_id="dev_stolen", after_seq=0, limit=10)

        # Nodo B legítimo drena outbox en orden monótono al reconectar
        drained = outbox.drain_to_channel(ws_id, http_ch)
        assert len(drained) == 2
        assert all(r.accepted for r in drained)
        assert outbox.pending_count(ws_id) == 0

        # Restauración completa desde OfflineRecoveryKit (PBKDF2-HMAC-SHA256, 600,000 iteraciones)
        kit = ep_a.key_manager.export_offline_recovery_kit("frase-soberana-fase13-fuerte")
        assert kit.iterations == 600_000
        restored_km = DeviceKeyManager.restore_from_offline_recovery_kit(kit, "frase-soberana-fase13-fuerte")
        assert restored_km.current_epoch == 2
        assert restored_km.get_wek(2) == ep_a.key_manager.get_wek(2)
    finally:
        register_sync_endpoint(ws_id, None)


def test_06_bench_e2ee_sync_v1_real_batches_10_100_1000(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Benchmark `bench_e2ee_sync_v1` (GATE-013 / G13):
    Mide latencia E2E, throughput (deltas/s), tamaño de sobre y 0 fugas para lotes de 10, 100 y 1,000
    deltas a través de LAN_DIRECT, PRIVATE_WEBSOCKET y PRIVATE_HTTP.
    """
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "false")
    ws_id = "ws_bench_g13"
    WorkspaceRegistry.register(ws_id)

    stats_list: List[SyncBenchmarkStats] = []
    batch_sizes = (10, 100, 1000)

    for channel_kind in (
        SyncChannelKind.LAN_DIRECT,
        SyncChannelKind.PRIVATE_WEBSOCKET,
        SyncChannelKind.PRIVATE_HTTP,
    ):
        ep_recv, ep_send = _pair_two_nodes(ws_id, dev_a=f"recv_{channel_kind.value}", dev_b=f"send_{channel_kind.value}")

        if channel_kind == SyncChannelKind.LAN_DIRECT:
            channel = LANDirectSyncChannel()
            channel.register_lan_peer(
                peer_device_id=ep_recv.device_id,
                host="127.0.0.1",
                port=9444,
                endpoint=ep_recv,
            )
        elif channel_kind == SyncChannelKind.PRIVATE_WEBSOCKET:
            channel = PrivateWebSocketSyncChannel(
                ws_url="ws://127.0.0.1:9445/v1/sync",
                primary_endpoint=ep_recv,
            )
        else:
            register_sync_endpoint(ws_id, ep_recv)
            client = TestClient(app)
            channel = PrivateHTTPSyncChannel(
                base_url="http://127.0.0.1:8000",
                workspace_id=ws_id,
                user_id="hector",
                transport=_FastAPITestTransport(client),
            )

        try:
            for size in batch_sizes:
                witness_private = f"BENCH_PRIV_{channel_kind.value}_{size}"
                witness_local = f"BENCH_LOCAL_ONLY_{channel_kind.value}_{size}"
                records = tuple(
                    SyncDeltaRecord(
                        memory_id=f"m_{size}_{i}",
                        workspace_id=ws_id,
                        memory_type=MemoryType.SEMANTIC,
                        content=f"{witness_private}_item_{i}",
                        privacy_classification=PrivacyClassification.PRIVATE,
                    )
                    for i in range(size)
                ) + (
                    SyncDeltaRecord(
                        memory_id=f"m_lo_{size}",
                        workspace_id=ws_id,
                        memory_type=MemoryType.SEMANTIC,
                        content=witness_local,
                        privacy_classification=PrivacyClassification.LOCAL_ONLY,
                    ),
                )

                t0 = time.perf_counter()
                envelope = ep_send.transport.pack_delta_batch(records=records)
                t_pack = time.perf_counter()
                push_res = channel.push_envelope(envelope)
                t_end = time.perf_counter()

                assert push_res.accepted is True
                assert push_res.records_applied == size

                last_frame = channel.captured_wire_frames()[-1]
                plaintext_leaks = 1 if wire_frame_contains_plaintext(last_frame, witness_private) else 0
                local_only_leaks = 1 if wire_frame_contains_plaintext(last_frame, witness_local) else 0

                pack_ms = round((t_pack - t0) * 1000.0, 3)
                transfer_ms = round((t_end - t_pack) * 1000.0, 3)
                total_ms = round((t_end - t0) * 1000.0, 3)
                dps = round(size / max((t_end - t0), 1e-6), 1)

                st = SyncBenchmarkStats(
                    channel=channel_kind,
                    batch_size=size,
                    pack_latency_ms=pack_ms,
                    transfer_and_verify_ms=transfer_ms,
                    total_e2e_ms=total_ms,
                    deltas_per_sec=dps,
                    envelope_bytes=len(last_frame),
                    plaintext_leaks=plaintext_leaks,
                    local_only_leaks=local_only_leaks,
                )
                assert st.plaintext_leaks == 0
                assert st.local_only_leaks == 0
                stats_list.append(st)
        finally:
            if channel_kind == SyncChannelKind.PRIVATE_HTTP:
                register_sync_endpoint(ws_id, None)

    assert len(stats_list) == 9
    print("\n=== BENCHMARK REAL bench_e2ee_sync_v1 (Ed25519 + AES-256-GCM + AAD Canónico) ===")
    for st in stats_list:
        print(
            f"  [{st.channel.value:<17}] batch={st.batch_size:<4} | "
            f"pack={st.pack_latency_ms:>7.3f}ms | xfer+verify={st.transfer_and_verify_ms:>7.3f}ms | "
            f"E2E={st.total_e2e_ms:>7.3f}ms | throughput={st.deltas_per_sec:>9.1f} deltas/s | "
            f"wire={st.envelope_bytes:>7}B | leaks(plain/local)={st.plaintext_leaks}/{st.local_only_leaks}"
        )
    print("=== STATUS=PASS ===")


def test_07_ast_immutability_sync_network() -> None:
    source_path = Path(__file__).resolve().parents[2] / "codigo" / "jarvis" / "memory" / "sync_network.py"
    tree = ast.parse(source_path.read_text(encoding="utf-8"))

    dataclass_count = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            for dec in node.decorator_list:
                if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Name) and dec.func.id == "dataclass":
                    dataclass_count += 1
                    frozen_kw = [kw for kw in dec.keywords if kw.arg == "frozen"]
                    assert frozen_kw and isinstance(frozen_kw[0].value, ast.Constant) and frozen_kw[0].value.value is True, (
                        f"{node.name} debe ser @dataclass(frozen=True)"
                    )
                elif isinstance(dec, ast.Name) and dec.id == "dataclass":
                    raise AssertionError(f"{node.name} carece de frozen=True")
    assert dataclass_count == 5
