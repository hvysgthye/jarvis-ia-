import unittest
from jarvis.runtime.engine import RuntimeEngine
from jarvis.bootstrap.container import DependencyContainer

class FailingBootstrapContainer(DependencyContainer):
    def resolve(self, dependency_type: type) -> object:
        raise Exception("IoC Error: Dependency missing")

class TestArb5RuntimeBlindStart(unittest.TestCase):
    def test_h05_runtime_blind_start(self):
        container = FailingBootstrapContainer()
        
        try:
            # En la versión vulnerable, __init__ captura Exception y continúa sin EventBus
            runtime = RuntimeEngine(container)
            
            # Si llegamos aquí sin excepción, es una vulnerabilidad
            if runtime._event_bus is None:
                self.fail("H-05 VULNERABILIDAD: RuntimeEngine inició silenciosamente a pesar del fallo crítico de IoC.")
        except Exception as e:
            # En la versión segura, la excepción del contenedor debería propagarse y detener el arranque
            self.assertIn("IoC Error", str(e))
            
if __name__ == '__main__':
    unittest.main()
