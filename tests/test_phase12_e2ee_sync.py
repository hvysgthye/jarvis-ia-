"""
Pruebas E2EE Sync, Inscripción SAS, CRL/Epoch Rotation y Offline Recovery Kit (ADR-017 / KEY-012).
"""

from dataclasses import replace
import pytest

from jarvis.memory.contracts import MemoryType, PrivacyClassification
from jarvis.memory.device_keys import (
    ENROLLMENT_DEFAULT_TTL_SECONDS,
    RECOVERY_KDF_ITERATIONS,
    DeviceIdentity,
    DeviceKeyManager,
    DeviceKeySecurityError,
    compute_sas_code,
)
from jarvis.memory.encrypted_sync import (
    EncryptedSyncTransport,
    SyncDeltaRecord,
    SyncSecurityError,
    envelope_contains_plaintext,
)
from jarvis.memory.governance import TombstoneRecord


def _pair_two_nodes(ws_id: str = "ws_e2ee_sync", user_id: str = "hector"):
    node_a = DeviceKeyManager(
        workspace_id=ws_id,
        user_id=user_id,
        identity=DeviceIdentity("dev_laptop_a"),
    )
    node_b_identity = DeviceIdentity("dev_mobile_b")
    token = node_a.issue_enrollment_token(ttl_seconds=ENROLLMENT_DEFAULT_TTL_SECONDS, now=1000.0)

    sas_a_view = compute_sas_code(
        ws_id,
        token.issuer_ed25519_public_key,
        token.issuer_x25519_public_key,
        node_b_identity.ed25519_public_bytes,
        node_b_identity.x25519_public_bytes,
    )
    sas_b_view = compute_sas_code(
        ws_id,
        node_b_identity.ed25519_public_bytes,
        node_b_identity.x25519_public_bytes,
        token.issuer_ed25519_public_key,
        token.issuer_x25519_public_key,
    )
    assert sas_a_view == sas_b_view

    reg_b, wrapped_wek = node_a.enroll_device(
        token=token,
        peer_device_id=node_b_identity.device_id,
        peer_user_id=user_id,
        peer_ed25519_public_key=node_b_identity.ed25519_public_bytes,
        peer_x25519_public_key=node_b_identity.x25519_public_bytes,
        expected_sas=sas_b_view,
        now=1050.0,
    )
    assert reg_b.sas_verified is True

    wek_epoch1 = DeviceKeyManager.unwrap_epoch_key(wrapped_wek, node_b_identity, ws_id)
    node_b = DeviceKeyManager(
        workspace_id=ws_id,
        user_id=user_id,
        identity=node_b_identity,
        initial_epoch=wrapped_wek.epoch,
        initial_wek=wek_epoch1,
    )
    node_b.register_verified_peer(
        device_id=node_a.identity.device_id,
        user_id=user_id,
        ed25519_public_key=node_a.identity.ed25519_public_bytes,
        x25519_public_key=node_a.identity.x25519_public_bytes,
        sas_code=sas_b_view,
        epoch=wrapped_wek.epoch,
    )
    return node_a, node_b


def test_01_sas_enrollment_ttl_expiry_and_mitm_rejection():
    ws_id = "ws_sas_enroll"
    node_a = DeviceKeyManager(workspace_id=ws_id, user_id="u1", identity=DeviceIdentity("dev_root"))
    peer = DeviceIdentity("dev_peer")

    # Token expirado (> 300s) debe rechazarse
    expired_token = node_a.issue_enrollment_token(ttl_seconds=300.0, now=2000.0)
    sas = compute_sas_code(
        ws_id,
        node_a.identity.ed25519_public_bytes,
        node_a.identity.x25519_public_bytes,
        peer.ed25519_public_bytes,
        peer.x25519_public_bytes,
    )
    with pytest.raises(DeviceKeySecurityError, match="expirado"):
        node_a.enroll_device(
            token=expired_token,
            peer_device_id=peer.device_id,
            peer_user_id="u1",
            peer_ed25519_public_key=peer.ed25519_public_bytes,
            peer_x25519_public_key=peer.x25519_public_bytes,
            expected_sas=sas,
            now=2301.0,
        )

    # SAS incorrecto (MitM) debe rechazarse
    valid_token = node_a.issue_enrollment_token(ttl_seconds=300.0, now=3000.0)
    with pytest.raises(DeviceKeySecurityError, match="SAS"):
        node_a.enroll_device(
            token=valid_token,
            peer_device_id=peer.device_id,
            peer_user_id="u1",
            peer_ed25519_public_key=peer.ed25519_public_bytes,
            peer_x25519_public_key=peer.x25519_public_bytes,
            expected_sas="XXXX-YYYY-ZZZZ",
            now=3010.0,
        )

    # Inscripción válida + rechazo de reutilización (single-use)
    reg, wrapped = node_a.enroll_device(
        token=valid_token,
        peer_device_id=peer.device_id,
        peer_user_id="u1",
        peer_ed25519_public_key=peer.ed25519_public_bytes,
        peer_x25519_public_key=peer.x25519_public_bytes,
        expected_sas=sas,
        now=3015.0,
    )
    assert reg.sas_verified is True
    assert DeviceKeyManager.unwrap_epoch_key(wrapped, peer, ws_id) == node_a.get_wek(1)

    with pytest.raises(DeviceKeySecurityError, match="consumido"):
        node_a.enroll_device(
            token=valid_token,
            peer_device_id="dev_peer_2",
            peer_user_id="u1",
            peer_ed25519_public_key=peer.ed25519_public_bytes,
            peer_x25519_public_key=peer.x25519_public_bytes,
            expected_sas=sas,
            now=3020.0,
        )


def test_02_delta_sync_between_two_nodes_and_strict_local_only_exclusion():
    node_a, node_b = _pair_two_nodes()
    tx_a = EncryptedSyncTransport(node_a)
    tx_b = EncryptedSyncTransport(node_b)

    local_only_secret = "ULTRA_SECRET_LOCAL_ONLY_TOKEN_9911"
    synced_text = "Preferencia de arquitectura: DAG con cero ciclos"

    envelope = tx_a.pack_delta_batch(
        records=(
            SyncDeltaRecord(
                memory_id="mem_sync_01",
                workspace_id=node_a.workspace_id,
                memory_type=MemoryType.SEMANTIC,
                content=synced_text,
                tags=("dag",),
                timestamp=1700000100.0,
                privacy_classification=PrivacyClassification.PRIVATE,
            ),
            SyncDeltaRecord(
                memory_id="mem_local_only_01",
                workspace_id=node_a.workspace_id,
                memory_type=MemoryType.CONTEXTUAL,
                content=local_only_secret,
                tags=("secret",),
                timestamp=1700000101.0,
                privacy_classification=PrivacyClassification.LOCAL_ONLY,
            ),
        ),
        tombstones=(
            TombstoneRecord(
                tombstone_id="tomb_sync_01",
                memory_id="mem_deleted_99",
                workspace_id=node_a.workspace_id,
                deleted_at=1700000102.0,
                epoch=1,
            ),
        ),
    )

    # Nada en texto claro en el sobre E2EE
    assert envelope_contains_plaintext(envelope, synced_text) is False
    assert envelope_contains_plaintext(envelope, local_only_secret) is False

    decrypted = tx_b.receive_delta_batch(envelope)
    assert len(decrypted.records) == 1
    assert decrypted.records[0].memory_id == "mem_sync_01"
    assert decrypted.records[0].content == synced_text
    assert all(r.memory_id != "mem_local_only_01" for r in decrypted.records)
    assert len(decrypted.tombstones) == 1
    assert decrypted.tombstones[0].memory_id == "mem_deleted_99"
    assert tx_b.get_peer_cursor(node_a.identity.device_id) == (1, 2)


def test_03_tampering_and_replay_attacks_are_rejected():
    node_a, node_b = _pair_two_nodes()
    tx_a = EncryptedSyncTransport(node_a)
    tx_b = EncryptedSyncTransport(node_b)

    envelope = tx_a.pack_delta_batch(
        records=(
            SyncDeltaRecord(
                memory_id="mem_ok_01",
                workspace_id=node_a.workspace_id,
                memory_type=MemoryType.EPISODIC,
                content="Evento autenticado",
                privacy_classification=PrivacyClassification.WORKSPACE,
            ),
        )
    )

    # 1. Tampering en ciphertext
    flipped_ct = bytes([envelope.ciphertext[0] ^ 0xFF]) + envelope.ciphertext[1:]
    tampered_ct = replace(envelope, ciphertext=flipped_ct)
    with pytest.raises(SyncSecurityError):
        tx_b.receive_delta_batch(tampered_ct)

    # 2. Tampering en cabecera / AAD
    tampered_aad = replace(envelope, seq_end=envelope.seq_end + 10)
    with pytest.raises(SyncSecurityError):
        tx_b.receive_delta_batch(tampered_aad)

    # 3. Tampering en firma Ed25519
    bad_sig = bytes([envelope.ed25519_signature[0] ^ 0x01]) + envelope.ed25519_signature[1:]
    with pytest.raises(SyncSecurityError):
        tx_b.receive_delta_batch(replace(envelope, ed25519_signature=bad_sig))

    # 4. Recepción válida seguida de REPLAY exacto -> rechazado
    decrypted = tx_b.receive_delta_batch(envelope)
    assert len(decrypted.records) == 1
    with pytest.raises(SyncSecurityError, match="Replay"):
        tx_b.receive_delta_batch(envelope)


def test_04_device_revocation_emits_signed_crl_rotates_epoch_and_blocks_revoked_node():
    node_a, node_b = _pair_two_nodes()

    # Inscribir un tercer nodo C activo antes de revocar B
    node_c_id = DeviceIdentity("dev_tablet_c")
    tok_c = node_a.issue_enrollment_token(ttl_seconds=300.0, now=5000.0)
    sas_c = compute_sas_code(
        node_a.workspace_id,
        node_a.identity.ed25519_public_bytes,
        node_a.identity.x25519_public_bytes,
        node_c_id.ed25519_public_bytes,
        node_c_id.x25519_public_bytes,
    )
    _, wrapped_c_ep1 = node_a.enroll_device(
        token=tok_c,
        peer_device_id=node_c_id.device_id,
        peer_user_id=node_a.user_id,
        peer_ed25519_public_key=node_c_id.ed25519_public_bytes,
        peer_x25519_public_key=node_c_id.x25519_public_bytes,
        expected_sas=sas_c,
        now=5010.0,
    )
    node_c = DeviceKeyManager(
        workspace_id=node_a.workspace_id,
        user_id=node_a.user_id,
        identity=node_c_id,
        initial_epoch=1,
        initial_wek=DeviceKeyManager.unwrap_epoch_key(wrapped_c_ep1, node_c_id, node_a.workspace_id),
    )
    node_c.register_verified_peer(
        device_id=node_a.identity.device_id,
        user_id=node_a.user_id,
        ed25519_public_key=node_a.identity.ed25519_public_bytes,
        x25519_public_key=node_a.identity.x25519_public_bytes,
        sas_code=sas_c,
        epoch=1,
    )
    node_c.register_verified_peer(
        device_id=node_b.identity.device_id,
        user_id=node_a.user_id,
        ed25519_public_key=node_b.identity.ed25519_public_bytes,
        x25519_public_key=node_b.identity.x25519_public_bytes,
        sas_code="PEER-B-VERIFIED",
        epoch=1,
    )

    # Revocar nodo B -> CRL firmada + epoch 1 -> 2 + WEK_2 envuelta SOLO para C (ACTIVE)
    signed_crl, rewrapped = node_a.revoke_device(node_b.identity.device_id, now=5100.0)
    assert signed_crl.epoch == 2
    assert node_b.identity.device_id in signed_crl.revoked_device_ids
    assert DeviceKeyManager.verify_crl(signed_crl, node_a.identity.ed25519_public_bytes) is True
    assert node_c.identity.device_id in rewrapped
    assert node_b.identity.device_id not in rewrapped

    # C instala CRL + WEK_2
    node_c.apply_crl(signed_crl, node_a.identity.ed25519_public_bytes)
    wek_ep2 = DeviceKeyManager.unwrap_epoch_key(
        rewrapped[node_c.identity.device_id], node_c.identity, node_a.workspace_id
    )
    node_c.install_epoch_key(2, wek_ep2)

    # B intenta enviar un lote (epoch 1 o revocado) -> rechazado en A y en C
    tx_b = EncryptedSyncTransport(node_b)
    tx_a = EncryptedSyncTransport(node_a)
    tx_c = EncryptedSyncTransport(node_c)

    revoked_env = tx_b.pack_delta_batch(
        records=(
            SyncDeltaRecord(
                memory_id="mem_from_revoked_b",
                workspace_id=node_a.workspace_id,
                memory_type=MemoryType.EPISODIC,
                content="Intento tras revocación",
            ),
        )
    )
    with pytest.raises(SyncSecurityError, match="revocado"):
        tx_a.receive_delta_batch(revoked_env)
    with pytest.raises(SyncSecurityError, match="revocado"):
        tx_c.receive_delta_batch(revoked_env)

    # A envía lote en epoch 2 -> C lo descifra, B NO puede (no tiene WEK_2)
    ep2_env = tx_a.pack_delta_batch(
        records=(
            SyncDeltaRecord(
                memory_id="mem_epoch2_01",
                workspace_id=node_a.workspace_id,
                memory_type=MemoryType.SEMANTIC,
                content="Mensaje confidencial de epoch 2",
            ),
        )
    )
    assert ep2_env.epoch == 2
    dec_c = tx_c.receive_delta_batch(ep2_env)
    assert dec_c.records[0].content == "Mensaje confidencial de epoch 2"
    with pytest.raises(DeviceKeySecurityError):
        tx_b.receive_delta_batch(ep2_env)


def test_05_offline_recovery_kit_pbkdf2_600k_restores_identity_and_decrypts_sync():
    node_a, node_b = _pair_two_nodes()
    passphrase = "Stark-Sovereign-Recovery-2026!"

    kit = node_a.export_offline_recovery_kit(passphrase)
    assert kit.kdf == "PBKDF2-HMAC-SHA256"
    assert kit.iterations == RECOVERY_KDF_ITERATIONS == 600_000

    # Passphrase errónea falla con error criptográfico
    with pytest.raises(DeviceKeySecurityError):
        DeviceKeyManager.restore_from_offline_recovery_kit(kit, "Wrong-Passphrase-123")

    # Restauración completa desde Offline Recovery Kit
    restored_a = DeviceKeyManager.restore_from_offline_recovery_kit(kit, passphrase)
    assert restored_a.identity.device_id == node_a.identity.device_id
    assert restored_a.identity.ed25519_public_bytes == node_a.identity.ed25519_public_bytes
    assert restored_a.identity.x25519_public_bytes == node_a.identity.x25519_public_bytes
    assert restored_a.get_wek(1) == node_a.get_wek(1)

    # El nodo restaurado puede descifrar lotes enviados por B
    restored_a.register_verified_peer(
        device_id=node_b.identity.device_id,
        user_id=node_b.user_id,
        ed25519_public_key=node_b.identity.ed25519_public_bytes,
        x25519_public_key=node_b.identity.x25519_public_bytes,
        sas_code="RESTORED-PEER-B",
        epoch=1,
    )
    tx_b = EncryptedSyncTransport(node_b)
    tx_restored_a = EncryptedSyncTransport(restored_a)
    env = tx_b.pack_delta_batch(
        records=(
            SyncDeltaRecord(
                memory_id="mem_post_recovery",
                workspace_id=node_b.workspace_id,
                memory_type=MemoryType.SEMANTIC,
                content="Recuperado tras Offline Recovery Kit",
            ),
        )
    )
    dec = tx_restored_a.receive_delta_batch(env)
    assert dec.records[0].content == "Recuperado tras Offline Recovery Kit"
