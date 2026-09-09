"""
Pruebas Unitarias del Contenedor de Inyección de Dependencias (codigo/bootstrap/).
Misión 021 & Fase II.
"""

import sys
import unittest
from pathlib import Path

# Añadir directorio 'codigo' al path
codigo_path = Path(__file__).resolve().parent.parent / "codigo"
if str(codigo_path) not in sys.path:
    sys.path.insert(0, str(codigo_path))

from jarvis.bootstrap import (
    DependencyContainer,
    DependencyContainerException,
    Scope,
    SystemConfiguration,
)
from jarvis.core import CoreEngine
from jarvis.gateway import GatewayEngine
from jarvis.memory import MemoryEngine
from jarvis.agents import AgentEngine


class TestBootstrapContainer(unittest.TestCase):

    def test_01_build_default_container_and_resolve_subsystems(self):
        """Verifica la construcción del contenedor y resolución de los subsistemas oficiales."""
        container = DependencyContainer.build_default()

        config = container.resolve("SystemConfiguration")
        self.assertIsInstance(config, SystemConfiguration)

        memory_engine = container.resolve("MemoryEngine")
        self.assertIsInstance(memory_engine, MemoryEngine)

        agent_engine = container.resolve("AgentEngine")
        self.assertIsInstance(agent_engine, AgentEngine)

        core_engine = container.resolve("CoreEngine")
        self.assertIsInstance(core_engine, CoreEngine)

        gateway_engine = container.resolve("GatewayEngine")
        self.assertIsInstance(gateway_engine, GatewayEngine)

    def test_02_singleton_uniqueness(self):
        """Verifica que componentes registrados como SINGLETON devuelvan la misma instancia."""
        container = DependencyContainer.build_default()

        core1 = container.resolve("CoreEngine")
        core2 = container.resolve("CoreEngine")
        self.assertIs(core1, core2)

    def test_03_provider_override_for_testing(self):
        """Verifica que se pueda reemplazar una fábrica/proveedor mediante override."""
        container = DependencyContainer.build_default()

        class DummyCustomEngine:
            pass

        container.override_provider("CustomEngine", lambda c: DummyCustomEngine())
        resolved = container.resolve("CustomEngine")
        self.assertIsInstance(resolved, DummyCustomEngine)

    def test_04_circular_dependency_detection(self):
        """Verifica que el contenedor detecte dependencias circulares y lance excepción."""
        container = DependencyContainer()
        container.register_factory("A", lambda c: c.resolve("B"))
        container.register_factory("B", lambda c: c.resolve("A"))

        with self.assertRaises(DependencyContainerException):
            container.resolve("A")


if __name__ == "__main__":
    unittest.main()
