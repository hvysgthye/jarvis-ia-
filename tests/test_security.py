"""
Pruebas Unitarias de Seguridad Enterprise (codigo/security/).
Fase III — Programa A.
"""

import sys
import unittest
from pathlib import Path

# Añadir directorio 'codigo' al path
codigo_path = Path(__file__).resolve().parent.parent / "codigo"
if str(codigo_path) not in sys.path:
    sys.path.insert(0, str(codigo_path))

from jarvis.security import (
    AuthenticationManager,
    CredentialStore,
    EncodedSecretProvider,
    EnvironmentSecretProvider,
    EventSigner,
    IdentityProvider,
    RBACManager,
    Role,
    SessionManager,
    UserIdentity,
)


class TestEnterpriseSecurity(unittest.TestCase):

    def test_01_authentication_and_session_management(self):
        cred_store = CredentialStore()
        id_provider = IdentityProvider()
        sess_mgr = SessionManager()

        user = UserIdentity(user_id="user_admin", username="admin", role=Role.ADMIN)
        id_provider.register_identity(user)
        cred_store.register_user("admin", "secret_pass_123")

        auth_mgr = AuthenticationManager(cred_store, id_provider, sess_mgr)
        token = auth_mgr.authenticate("admin", "secret_pass_123", "user_admin")

        self.assertIsNotNone(token)
        validated_user = sess_mgr.validate_session(token)
        self.assertEqual(validated_user.user_id, "user_admin")

    def test_02_rbac_permissions(self):
        rbac = RBACManager()
        admin_user = UserIdentity(user_id="u1", username="admin", role=Role.ADMIN)
        guest_user = UserIdentity(user_id="u2", username="guest", role=Role.GUEST)

        self.assertTrue(rbac.has_permission(admin_user, "write"))
        self.assertFalse(rbac.has_permission(guest_user, "write"))

    def test_03_secret_manager(self):
        encrypted_vault = EncodedSecretProvider()
        encrypted_vault.set_secret("OPENAI_KEY", "sk-123456789")

        retrieved = encrypted_vault.get_secret("OPENAI_KEY")
        self.assertEqual(retrieved, "sk-123456789")
        self.assertIsNone(encrypted_vault.get_secret("NON_EXISTENT"))

    def test_04_sha256_event_signing_and_verification(self):
        signed_event = EventSigner.sign_event(
            event_type="UnauthorizedToolAccess",
            user_id="user_guest",
            workspace_id="ws_prod",
            details={"tool": "shell_command"}
        )

        self.assertTrue(EventSigner.verify_event(signed_event))

    def test_05_failed_login_handling(self):
        cred_store = CredentialStore()
        id_provider = IdentityProvider()
        sess_mgr = SessionManager()

        auth_mgr = AuthenticationManager(cred_store, id_provider, sess_mgr)
        token = auth_mgr.authenticate("invalid_user", "wrong_pass", "user_unknown")
        self.assertIsNone(token)

    def test_06_env_secret_provider(self):
        env_prov = EnvironmentSecretProvider()
        val = env_prov.get_secret("NON_EXISTENT_ENV_VAR_XYZ")
        self.assertIsNone(val)


if __name__ == "__main__":
    unittest.main()
