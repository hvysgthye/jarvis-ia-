"""
Gestión de Claves y Dispositivos E2EE para Memory Engine 2.0 (ADR-017, KEY-012).

Primitivas criptográficas (exclusivamente `cryptography`):
- Identidad y firma de sobres/CRL: Ed25519
- Acuerdo de claves por dispositivo: X25519 + HKDF-SHA256 + AES-256-GCM (WEK_epoch)
- Inscripción con token efímero (TTL = 300s) y código SAS verificable fuera de banda
- Revocación de dispositivos con CRL firmada, incremento epoch -> epoch + 1 y re-envoltura solo para ACTIVE
- Offline Recovery Kit con PBKDF2-HMAC-SHA256 (600,000 iteraciones) + AES-256-GCM
"""

import base64
from dataclasses import dataclass, replace
import hashlib
import json
import os
import threading
import time
from typing import Dict, Optional, Tuple
import uuid

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.asymmetric.x25519 import (
    X25519PrivateKey,
    X25519PublicKey,
)
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from .contracts import DeviceCertificateRegistration

ENROLLMENT_DEFAULT_TTL_SECONDS = 300.0
RECOVERY_KDF_ITERATIONS = 600_000
_NONCE_SIZE = 12
_SALT_SIZE = 16


class DeviceKeySecurityError(RuntimeError):
    """Error criptográfico o de seguridad en gestión de dispositivos E2EE."""


@dataclass(frozen=True)
class EnrollmentToken:
    token_id: str
    workspace_id: str
    issuer_device_id: str
    issuer_ed25519_public_key: bytes
    issuer_x25519_public_key: bytes
    issued_at: float
    expires_at: float
    ed25519_signature: bytes


@dataclass(frozen=True)
class WrappedEpochKey:
    workspace_id: str
    device_id: str
    epoch: int
    sender_device_id: str
    sender_x25519_public_key: bytes
    nonce: bytes
    ciphertext: bytes


@dataclass(frozen=True)
class SignedCRL:
    workspace_id: str
    epoch: int
    revoked_device_ids: Tuple[str, ...]
    issued_at: float
    issuer_device_id: str
    ed25519_signature: bytes


@dataclass(frozen=True)
class OfflineRecoveryKit:
    version: str
    workspace_id: str
    user_id: str
    kdf: str
    iterations: int
    salt: bytes
    nonce: bytes
    aad: bytes
    ciphertext: bytes


class DeviceIdentity:
    """Par criptográfico Ed25519 (firma) + X25519 (ECDH) de un nodo local."""

    def __init__(
        self,
        device_id: str,
        *,
        ed25519_private: Optional[Ed25519PrivateKey] = None,
        x25519_private: Optional[X25519PrivateKey] = None,
    ):
        if not device_id or not device_id.strip():
            raise ValueError("device_id no puede estar vacío.")
        self.device_id = device_id.strip()
        self._ed25519_private = ed25519_private or Ed25519PrivateKey.generate()
        self._x25519_private = x25519_private or X25519PrivateKey.generate()

    @classmethod
    def from_raw_private_bytes(
        cls, device_id: str, ed25519_raw: bytes, x25519_raw: bytes
    ) -> "DeviceIdentity":
        return cls(
            device_id=device_id,
            ed25519_private=Ed25519PrivateKey.from_private_bytes(ed25519_raw),
            x25519_private=X25519PrivateKey.from_private_bytes(x25519_raw),
        )

    @property
    def ed25519_public_bytes(self) -> bytes:
        return self._ed25519_private.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )

    @property
    def x25519_public_bytes(self) -> bytes:
        return self._x25519_private.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )

    def export_raw_private_bytes(self) -> Tuple[bytes, bytes]:
        ed_raw = self._ed25519_private.private_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PrivateFormat.Raw,
            encryption_algorithm=serialization.NoEncryption(),
        )
        x_raw = self._x25519_private.private_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PrivateFormat.Raw,
            encryption_algorithm=serialization.NoEncryption(),
        )
        return ed_raw, x_raw

    def sign(self, message: bytes) -> bytes:
        return self._ed25519_private.sign(message)

    @staticmethod
    def verify_signature(public_key_bytes: bytes, message: bytes, signature: bytes) -> bool:
        try:
            pub = Ed25519PublicKey.from_public_bytes(public_key_bytes)
            pub.verify(signature, message)
            return True
        except (ValueError, InvalidSignature):
            return False

    def derive_shared_key(
        self,
        peer_x25519_public_bytes: bytes,
        *,
        info: bytes,
        salt: Optional[bytes] = None,
    ) -> bytes:
        peer_pub = X25519PublicKey.from_public_bytes(peer_x25519_public_bytes)
        shared_secret = self._x25519_private.exchange(peer_pub)
        hkdf = HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=salt,
            info=info,
        )
        return hkdf.derive(shared_secret)


def compute_sas_code(
    workspace_id: str,
    ed25519_pub_a: bytes,
    x25519_pub_a: bytes,
    ed25519_pub_b: bytes,
    x25519_pub_b: bytes,
) -> str:
    """Calcula un Short Authentication String (SAS) simétrico e idéntico en ambos nodos."""
    pair_a = ed25519_pub_a + x25519_pub_a
    pair_b = ed25519_pub_b + x25519_pub_b
    ordered = sorted([pair_a, pair_b])
    digest = hashlib.sha256(
        b"jarvis-sas-v1|"
        + workspace_id.encode("utf-8")
        + b"|"
        + ordered[0]
        + b"|"
        + ordered[1]
    ).digest()
    encoded = base64.b32encode(digest[:8]).decode("ascii").rstrip("=")
    return f"{encoded[0:4]}-{encoded[4:8]}-{encoded[8:12]}"


def _canonical_token_payload(
    token_id: str,
    workspace_id: str,
    issuer_device_id: str,
    issuer_ed25519_pub: bytes,
    issuer_x25519_pub: bytes,
    issued_at: float,
    expires_at: float,
) -> bytes:
    body = {
        "token_id": token_id,
        "workspace_id": workspace_id,
        "issuer_device_id": issuer_device_id,
        "issuer_ed25519_b64": base64.b64encode(issuer_ed25519_pub).decode("ascii"),
        "issuer_x25519_b64": base64.b64encode(issuer_x25519_pub).decode("ascii"),
        "issued_at": round(float(issued_at), 6),
        "expires_at": round(float(expires_at), 6),
    }
    return json.dumps(body, separators=(",", ":"), sort_keys=True).encode("utf-8")


def _canonical_crl_payload(
    workspace_id: str,
    epoch: int,
    revoked_device_ids: Tuple[str, ...],
    issued_at: float,
    issuer_device_id: str,
) -> bytes:
    body = {
        "workspace_id": workspace_id,
        "epoch": int(epoch),
        "revoked_device_ids": list(sorted(revoked_device_ids)),
        "issued_at": round(float(issued_at), 6),
        "issuer_device_id": issuer_device_id,
    }
    return json.dumps(body, separators=(",", ":"), sort_keys=True).encode("utf-8")


class DeviceKeyManager:
    """Administra identidad de nodo, inscripción SAS, WEK_epoch, CRL firmada y Offline Recovery Kit."""

    def __init__(
        self,
        workspace_id: str,
        user_id: str,
        identity: Optional[DeviceIdentity] = None,
        *,
        initial_epoch: int = 1,
        initial_wek: Optional[bytes] = None,
        wek_by_epoch: Optional[Dict[int, bytes]] = None,
    ):
        if not workspace_id or not workspace_id.strip():
            raise ValueError("workspace_id es obligatorio.")
        if not user_id or not user_id.strip():
            raise ValueError("user_id es obligatorio.")
        if initial_epoch < 1:
            raise ValueError("initial_epoch debe ser >= 1.")

        self.workspace_id = workspace_id.strip()
        self.user_id = user_id.strip()
        self.identity = identity or DeviceIdentity(device_id=f"dev_{uuid.uuid4().hex[:10]}")
        self._lock = threading.RLock()
        self._current_epoch: int = int(initial_epoch)
        self._wek_by_epoch: Dict[int, bytes] = {}
        if wek_by_epoch:
            for ep, key_bytes in wek_by_epoch.items():
                if len(key_bytes) != 32:
                    raise ValueError("Cada WEK debe tener exactamente 32 bytes.")
                self._wek_by_epoch[int(ep)] = bytes(key_bytes)
        if self._current_epoch not in self._wek_by_epoch:
            wek = bytes(initial_wek) if initial_wek is not None else AESGCM.generate_key(bit_length=256)
            if len(wek) != 32:
                raise ValueError("WEK debe tener exactamente 32 bytes.")
            self._wek_by_epoch[self._current_epoch] = wek

        self._devices: Dict[str, DeviceCertificateRegistration] = {}
        self._issued_tokens: Dict[str, EnrollmentToken] = {}
        self._consumed_token_ids: set = set()
        self._latest_crl: Optional[SignedCRL] = None

        # Registrar el propio nodo local como ACTIVE y verificado
        now = time.time()
        self._devices[self.identity.device_id] = DeviceCertificateRegistration(
            device_id=self.identity.device_id,
            workspace_id=self.workspace_id,
            user_id=self.user_id,
            ed25519_public_key=self.identity.ed25519_public_bytes,
            x25519_public_key=self.identity.x25519_public_bytes,
            sas_code="SELF-LOCAL-NODE",
            sas_verified=True,
            epoch=self._current_epoch,
            revoked=False,
            registered_at=now,
            revoked_at=None,
        )

    @property
    def current_epoch(self) -> int:
        with self._lock:
            return self._current_epoch

    @property
    def latest_crl(self) -> Optional[SignedCRL]:
        with self._lock:
            return self._latest_crl

    def get_wek(self, epoch: Optional[int] = None) -> bytes:
        with self._lock:
            target = self._current_epoch if epoch is None else int(epoch)
            key = self._wek_by_epoch.get(target)
            if key is None:
                raise DeviceKeySecurityError(f"WEK no disponible para epoch={target}.")
            return key

    def install_epoch_key(self, epoch: int, wek: bytes) -> None:
        if len(wek) != 32:
            raise ValueError("WEK debe tener exactamente 32 bytes.")
        with self._lock:
            ep = int(epoch)
            self._wek_by_epoch[ep] = bytes(wek)
            if ep > self._current_epoch:
                self._current_epoch = ep

    def register_verified_peer(
        self,
        *,
        device_id: str,
        user_id: str,
        ed25519_public_key: bytes,
        x25519_public_key: bytes,
        sas_code: str,
        epoch: Optional[int] = None,
    ) -> DeviceCertificateRegistration:
        """Registra un dispositivo par ya autenticado por SAS en el registro local."""
        with self._lock:
            reg = DeviceCertificateRegistration(
                device_id=device_id,
                workspace_id=self.workspace_id,
                user_id=user_id,
                ed25519_public_key=bytes(ed25519_public_key),
                x25519_public_key=bytes(x25519_public_key),
                sas_code=sas_code,
                sas_verified=True,
                epoch=self._current_epoch if epoch is None else int(epoch),
                revoked=False,
                registered_at=time.time(),
                revoked_at=None,
            )
            self._devices[device_id] = reg
            return reg

    def get_device(self, device_id: str) -> Optional[DeviceCertificateRegistration]:
        with self._lock:
            return self._devices.get(device_id)

    def list_active_devices(self) -> Tuple[DeviceCertificateRegistration, ...]:
        with self._lock:
            return tuple(
                reg
                for reg in self._devices.values()
                if not reg.revoked and reg.sas_verified
            )

    def issue_enrollment_token(
        self,
        *,
        ttl_seconds: float = ENROLLMENT_DEFAULT_TTL_SECONDS,
        now: Optional[float] = None,
    ) -> EnrollmentToken:
        """Emite un token efímero firmado con Ed25519 y TTL máximo de 300s (KEY-012)."""
        if ttl_seconds <= 0.0 or ttl_seconds > ENROLLMENT_DEFAULT_TTL_SECONDS:
            raise ValueError(f"ttl_seconds debe estar en (0, {ENROLLMENT_DEFAULT_TTL_SECONDS}].")
        issued = time.time() if now is None else float(now)
        expires = issued + float(ttl_seconds)
        token_id = f"enr_{uuid.uuid4().hex[:12]}"
        payload = _canonical_token_payload(
            token_id=token_id,
            workspace_id=self.workspace_id,
            issuer_device_id=self.identity.device_id,
            issuer_ed25519_pub=self.identity.ed25519_public_bytes,
            issuer_x25519_pub=self.identity.x25519_public_bytes,
            issued_at=issued,
            expires_at=expires,
        )
        sig = self.identity.sign(payload)
        token = EnrollmentToken(
            token_id=token_id,
            workspace_id=self.workspace_id,
            issuer_device_id=self.identity.device_id,
            issuer_ed25519_public_key=self.identity.ed25519_public_bytes,
            issuer_x25519_public_key=self.identity.x25519_public_bytes,
            issued_at=issued,
            expires_at=expires,
            ed25519_signature=sig,
        )
        with self._lock:
            self._issued_tokens[token_id] = token
        return token

    def _wrap_wek_for_device(
        self,
        *,
        device_id: str,
        peer_x25519_public_key: bytes,
        epoch: int,
        wek: bytes,
    ) -> WrappedEpochKey:
        salt = hashlib.sha256(f"{self.workspace_id}|{epoch}".encode("utf-8")).digest()
        info = f"jarvis-e2ee-wek-wrap-v1|{self.workspace_id}|{device_id}|{epoch}".encode("utf-8")
        kek = self.identity.derive_shared_key(peer_x25519_public_key, info=info, salt=salt)
        nonce = os.urandom(_NONCE_SIZE)
        aad = f"wek-wrap|v1|{self.workspace_id}|{self.identity.device_id}|{device_id}|{epoch}".encode("utf-8")
        ciphertext = AESGCM(kek).encrypt(nonce, wek, aad)
        return WrappedEpochKey(
            workspace_id=self.workspace_id,
            device_id=device_id,
            epoch=int(epoch),
            sender_device_id=self.identity.device_id,
            sender_x25519_public_key=self.identity.x25519_public_bytes,
            nonce=nonce,
            ciphertext=ciphertext,
        )

    @staticmethod
    def unwrap_epoch_key(
        wrapped: WrappedEpochKey,
        recipient_identity: DeviceIdentity,
        workspace_id: str,
    ) -> bytes:
        """Desenvuelve WEK_epoch en el nodo destino usando X25519 + HKDF-SHA256 + AES-256-GCM."""
        if wrapped.workspace_id != workspace_id:
            raise DeviceKeySecurityError("Workspace mismatch al desenvolver WEK.")
        if wrapped.device_id != recipient_identity.device_id:
            raise DeviceKeySecurityError("WrappedEpochKey no corresponde a este dispositivo.")
        salt = hashlib.sha256(f"{workspace_id}|{wrapped.epoch}".encode("utf-8")).digest()
        info = f"jarvis-e2ee-wek-wrap-v1|{workspace_id}|{recipient_identity.device_id}|{wrapped.epoch}".encode(
            "utf-8"
        )
        kek = recipient_identity.derive_shared_key(
            wrapped.sender_x25519_public_key, info=info, salt=salt
        )
        aad = (
            f"wek-wrap|v1|{workspace_id}|{wrapped.sender_device_id}|"
            f"{wrapped.device_id}|{wrapped.epoch}"
        ).encode("utf-8")
        try:
            return AESGCM(kek).decrypt(wrapped.nonce, wrapped.ciphertext, aad)
        except InvalidTag as exc:
            raise DeviceKeySecurityError("Fallo de autenticación AES-GCM al desenvolver WEK.") from exc

    def enroll_device(
        self,
        *,
        token: EnrollmentToken,
        peer_device_id: str,
        peer_user_id: str,
        peer_ed25519_public_key: bytes,
        peer_x25519_public_key: bytes,
        expected_sas: str,
        now: Optional[float] = None,
    ) -> Tuple[DeviceCertificateRegistration, WrappedEpochKey]:
        """Inscribe un dispositivo verificando token efímero (TTL <= 300s), firma Ed25519 y SAS."""
        current_ts = time.time() if now is None else float(now)
        with self._lock:
            if token.workspace_id != self.workspace_id:
                raise DeviceKeySecurityError("Token de inscripción pertenece a otro workspace.")
            if token.token_id not in self._issued_tokens:
                raise DeviceKeySecurityError("Token de inscripción desconocido.")
            if token.token_id in self._consumed_token_ids:
                raise DeviceKeySecurityError("Token de inscripción ya fue consumido (single-use).")
            if current_ts > token.expires_at:
                raise DeviceKeySecurityError("Token de inscripción expirado (TTL > 300s).")

            payload = _canonical_token_payload(
                token_id=token.token_id,
                workspace_id=token.workspace_id,
                issuer_device_id=token.issuer_device_id,
                issuer_ed25519_pub=token.issuer_ed25519_public_key,
                issuer_x25519_pub=token.issuer_x25519_public_key,
                issued_at=token.issued_at,
                expires_at=token.expires_at,
            )
            if not DeviceIdentity.verify_signature(
                self.identity.ed25519_public_bytes, payload, token.ed25519_signature
            ):
                raise DeviceKeySecurityError("Firma Ed25519 inválida en token de inscripción.")

            computed_sas = compute_sas_code(
                self.workspace_id,
                self.identity.ed25519_public_bytes,
                self.identity.x25519_public_bytes,
                peer_ed25519_public_key,
                peer_x25519_public_key,
            )
            if expected_sas != computed_sas:
                raise DeviceKeySecurityError("Código SAS no coincide; posible ataque MitM.")

            self._consumed_token_ids.add(token.token_id)
            registration = DeviceCertificateRegistration(
                device_id=peer_device_id,
                workspace_id=self.workspace_id,
                user_id=peer_user_id,
                ed25519_public_key=bytes(peer_ed25519_public_key),
                x25519_public_key=bytes(peer_x25519_public_key),
                sas_code=computed_sas,
                sas_verified=True,
                epoch=self._current_epoch,
                revoked=False,
                registered_at=current_ts,
                revoked_at=None,
            )
            self._devices[peer_device_id] = registration
            wrapped_wek = self._wrap_wek_for_device(
                device_id=peer_device_id,
                peer_x25519_public_key=peer_x25519_public_key,
                epoch=self._current_epoch,
                wek=self._wek_by_epoch[self._current_epoch],
            )
            return registration, wrapped_wek

    def revoke_device(
        self,
        device_id: str,
        *,
        now: Optional[float] = None,
    ) -> Tuple[SignedCRL, Dict[str, WrappedEpochKey]]:
        """Revoca un dispositivo, emite CRL firmada, incrementa epoch -> epoch + 1 y re-envuelve WEK solo para ACTIVE."""
        revoked_ts = time.time() if now is None else float(now)
        with self._lock:
            existing = self._devices.get(device_id)
            if existing is None:
                raise KeyError(f"Dispositivo no registrado: {device_id}")
            if device_id == self.identity.device_id:
                raise DeviceKeySecurityError("Un nodo no puede auto-revocarse como raíz activa.")

            self._devices[device_id] = replace(existing, revoked=True, revoked_at=revoked_ts)

            # Incremento obligatorio epoch -> epoch + 1 y nueva WEK
            next_epoch = self._current_epoch + 1
            next_wek = AESGCM.generate_key(bit_length=256)
            self._current_epoch = next_epoch
            self._wek_by_epoch[next_epoch] = next_wek

            revoked_ids = tuple(
                sorted(dev_id for dev_id, reg in self._devices.items() if reg.revoked)
            )
            crl_payload = _canonical_crl_payload(
                workspace_id=self.workspace_id,
                epoch=next_epoch,
                revoked_device_ids=revoked_ids,
                issued_at=revoked_ts,
                issuer_device_id=self.identity.device_id,
            )
            crl_sig = self.identity.sign(crl_payload)
            signed_crl = SignedCRL(
                workspace_id=self.workspace_id,
                epoch=next_epoch,
                revoked_device_ids=revoked_ids,
                issued_at=revoked_ts,
                issuer_device_id=self.identity.device_id,
                ed25519_signature=crl_sig,
            )
            self._latest_crl = signed_crl

            # Re-envolver WEK_{epoch+1} EXCLUSIVAMENTE para dispositivos ACTIVE (no revocados)
            rewrapped: Dict[str, WrappedEpochKey] = {}
            for dev_id, reg in list(self._devices.items()):
                if reg.revoked or not reg.sas_verified:
                    continue
                self._devices[dev_id] = replace(reg, epoch=next_epoch)
                if dev_id == self.identity.device_id:
                    continue
                rewrapped[dev_id] = self._wrap_wek_for_device(
                    device_id=dev_id,
                    peer_x25519_public_key=reg.x25519_public_key,
                    epoch=next_epoch,
                    wek=next_wek,
                )

            return signed_crl, rewrapped

    @staticmethod
    def verify_crl(crl: SignedCRL, issuer_ed25519_public_key: bytes) -> bool:
        payload = _canonical_crl_payload(
            workspace_id=crl.workspace_id,
            epoch=crl.epoch,
            revoked_device_ids=crl.revoked_device_ids,
            issued_at=crl.issued_at,
            issuer_device_id=crl.issuer_device_id,
        )
        return DeviceIdentity.verify_signature(
            issuer_ed25519_public_key, payload, crl.ed25519_signature
        )

    def apply_crl(self, crl: SignedCRL, issuer_ed25519_public_key: bytes) -> None:
        """Valida firma de CRL y sincroniza el estado local de revocación y epoch."""
        if crl.workspace_id != self.workspace_id:
            raise DeviceKeySecurityError("CRL corresponde a otro workspace.")
        if not self.verify_crl(crl, issuer_ed25519_public_key):
            raise DeviceKeySecurityError("Firma Ed25519 de CRL inválida.")
        with self._lock:
            if crl.epoch < self._current_epoch:
                raise DeviceKeySecurityError("CRL con epoch obsoleto (posible downgrade).")
            for dev_id in crl.revoked_device_ids:
                reg = self._devices.get(dev_id)
                if reg is not None and not reg.revoked:
                    self._devices[dev_id] = replace(reg, revoked=True, revoked_at=crl.issued_at)
            if crl.epoch > self._current_epoch:
                self._current_epoch = crl.epoch
            self._latest_crl = crl

    def export_offline_recovery_kit(
        self,
        passphrase: str,
        *,
        iterations: int = RECOVERY_KDF_ITERATIONS,
    ) -> OfflineRecoveryKit:
        """Genera Offline Recovery Kit con PBKDF2-HMAC-SHA256 (600,000 iteraciones) + AES-256-GCM."""
        if not passphrase or len(passphrase) < 8:
            raise ValueError("passphrase debe tener al menos 8 caracteres.")
        if int(iterations) < RECOVERY_KDF_ITERATIONS:
            raise ValueError(f"iterations debe ser >= {RECOVERY_KDF_ITERATIONS}.")

        salt = os.urandom(_SALT_SIZE)
        nonce = os.urandom(_NONCE_SIZE)
        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(),
            length=32,
            salt=salt,
            iterations=int(iterations),
        )
        kek = kdf.derive(passphrase.encode("utf-8"))

        with self._lock:
            ed_raw, x_raw = self.identity.export_raw_private_bytes()
            secret_doc = {
                "device_id": self.identity.device_id,
                "workspace_id": self.workspace_id,
                "user_id": self.user_id,
                "current_epoch": self._current_epoch,
                "ed25519_private_b64": base64.b64encode(ed_raw).decode("ascii"),
                "x25519_private_b64": base64.b64encode(x_raw).decode("ascii"),
                "wek_by_epoch": {
                    str(ep): base64.b64encode(key).decode("ascii")
                    for ep, key in sorted(self._wek_by_epoch.items())
                },
            }

        aad = f"jarvis-recovery-kit|v1|{self.workspace_id}|{self.user_id}|{int(iterations)}".encode(
            "utf-8"
        )
        plaintext = json.dumps(secret_doc, separators=(",", ":"), sort_keys=True).encode("utf-8")
        ciphertext = AESGCM(kek).encrypt(nonce, plaintext, aad)
        return OfflineRecoveryKit(
            version="1",
            workspace_id=self.workspace_id,
            user_id=self.user_id,
            kdf="PBKDF2-HMAC-SHA256",
            iterations=int(iterations),
            salt=salt,
            nonce=nonce,
            aad=aad,
            ciphertext=ciphertext,
        )

    @classmethod
    def restore_from_offline_recovery_kit(
        cls,
        kit: OfflineRecoveryKit,
        passphrase: str,
    ) -> "DeviceKeyManager":
        """Restaura identidad raíz y todas las WEK_epoch desde un OfflineRecoveryKit."""
        if kit.kdf != "PBKDF2-HMAC-SHA256" or kit.iterations < RECOVERY_KDF_ITERATIONS:
            raise DeviceKeySecurityError("Parámetros KDF inseguros en OfflineRecoveryKit.")
        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(),
            length=32,
            salt=kit.salt,
            iterations=kit.iterations,
        )
        kek = kdf.derive(passphrase.encode("utf-8"))
        try:
            plaintext = AESGCM(kek).decrypt(kit.nonce, kit.ciphertext, kit.aad)
        except InvalidTag as exc:
            raise DeviceKeySecurityError("Passphrase incorrecta o OfflineRecoveryKit alterado.") from exc

        secret_doc = json.loads(plaintext.decode("utf-8"))
        identity = DeviceIdentity.from_raw_private_bytes(
            device_id=str(secret_doc["device_id"]),
            ed25519_raw=base64.b64decode(secret_doc["ed25519_private_b64"]),
            x25519_raw=base64.b64decode(secret_doc["x25519_private_b64"]),
        )
        wek_by_epoch = {
            int(ep): base64.b64decode(b64_key)
            for ep, b64_key in secret_doc["wek_by_epoch"].items()
        }
        return cls(
            workspace_id=str(secret_doc["workspace_id"]),
            user_id=str(secret_doc["user_id"]),
            identity=identity,
            initial_epoch=int(secret_doc["current_epoch"]),
            wek_by_epoch=wek_by_epoch,
        )
