"""
Pruebas Unitarias del Sistema Oficial de Plugins (codigo/plugins/).
Fase III — Programa C.
"""

import sys
import unittest
from pathlib import Path

# Añadir directorio 'codigo' al path
codigo_path = Path(__file__).resolve().parent.parent / "codigo"
if str(codigo_path) not in sys.path:
    sys.path.insert(0, str(codigo_path))

from jarvis.plugins import (
    PluginLoader,
    PluginManifest,
    PluginMetadata,
    PluginRegistry,
    PluginSandbox,
    PluginSignature,
    PluginState,
)


class TestEnterprisePlugins(unittest.TestCase):

    def test_01_plugin_manifest_and_loader(self):
        registry = PluginRegistry()
        sandbox = PluginSandbox(allowed_permissions=["read", "execute"])
        loader = PluginLoader(registry, sandbox)

        meta = PluginMetadata(plugin_id="plugin_analytics", name="Analytics Plugin", version="1.0.0", author="JARVIS Team")
        sig = PluginSignature(plugin_id="plugin_analytics", version="1.0.0", hash_signature="hash123", author="JARVIS Team")
        manifest = PluginManifest(metadata=meta, signature=sig, permissions=["read"])

        success = loader.load_plugin(manifest)
        self.assertTrue(success)
        self.assertEqual(registry.get_state("plugin_analytics"), PluginState.ENABLED)

    def test_02_plugin_sandbox_permission_rejection(self):
        sandbox = PluginSandbox(allowed_permissions=["read"])
        loader = PluginLoader(PluginRegistry(), sandbox)

        meta = PluginMetadata(plugin_id="plugin_dangerous", name="Dangerous Plugin", version="1.0.0", author="Unknown")
        sig = PluginSignature(plugin_id="plugin_dangerous", version="1.0.0", hash_signature="hash999", author="Unknown")
        manifest = PluginManifest(metadata=meta, signature=sig, permissions=["admin_root"])

        success = loader.load_plugin(manifest)
        self.assertFalse(success)

    def test_03_plugin_lifecycle_transitions(self):
        registry = PluginRegistry()
        meta = PluginMetadata(plugin_id="plugin_test", name="Test Plugin", version="1.0.0", author="JARVIS Team")
        sig = PluginSignature(plugin_id="plugin_test", version="1.0.0", hash_signature="hash1", author="JARVIS Team")
        manifest = PluginManifest(metadata=meta, signature=sig)

        registry.register_plugin(manifest)
        self.assertEqual(registry.get_state("plugin_test"), PluginState.INSTALLED)

        registry.set_state("plugin_test", PluginState.DISABLED)
        self.assertEqual(registry.get_state("plugin_test"), PluginState.DISABLED)

    def test_04_unknown_plugin_state(self):
        registry = PluginRegistry()
        self.assertIsNone(registry.get_state("non_existent_plugin"))


if __name__ == "__main__":
    unittest.main()
