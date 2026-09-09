import unittest
import threading
import time
from jarvis.events.contracts import SystemEvent
from jarvis.events.event_bus import SystemEventBus
from jarvis.events.subscribers import EventSubscriber
from jarvis.events.event_store import InMemoryEventStore

class DynamicSubscriber(EventSubscriber):
    def __init__(self, bus, count, name="Dynamic"):
        self.bus = bus
        self.count = count
        self.name = name

    def handle_event(self, event: SystemEvent) -> None:
        if self.count > 0:
            self.bus.subscribe(event.event_type, DynamicSubscriber(self.bus, 0, f"{self.name}_child"))

class TestArb5EventBusConcurrency(unittest.TestCase):
    def test_h08_event_bus_concurrency(self):
        store = InMemoryEventStore()
        bus = SystemEventBus(store=store)

        sub = DynamicSubscriber(bus, 5)
        bus.subscribe("TestEvent", sub)

        event = SystemEvent(
            event_id="evt_conc_01",
            timestamp=time.time(),
            correlation_id="corr_01",
            causation_id=None,
            aggregate_id="agg_01",
            aggregate_type="Test",
            event_type="TestEvent",
            payload={},
            metadata={},
            workspace_id="test_ws"
        )

        try:
            # Si el bus itera sobre self._subscribers.get(event_type) directamente,
            # mutar la lista durante la iteración causará problemas (omisiones) o
            # si fuera un diccionario, lanzaría RuntimeError: dictionary changed size during iteration.
            # Como SystemEventBus usa listas (subscribers = self._subscribers.get(event.event_type, [])),
            # mutar la lista (append) mientras se itera sobre ella es muy peligroso.
            bus.publish(event)
        except Exception as e:
            self.fail(f"H-08 VULNERABILIDAD: EventBus falló durante iteración concurrente: {e}")

        # Para asegurar que la vulnerabilidad se demuestra si no falla ruidosamente,
        # podemos lanzar threads publicando y suscribiendo al mismo tiempo
        
        exceptions = []
        def publisher():
            try:
                for i in range(100):
                    e = SystemEvent(
                        event_id=f"evt_conc_{i}",
                        timestamp=time.time(),
                        correlation_id="corr_01",
                        causation_id=None,
                        aggregate_id="agg_01",
                        aggregate_type="Test",
                        event_type="AsyncEvent",
                        payload={},
                        metadata={},
                        workspace_id="test_ws"
                    )
                    bus.publish(e)
            except Exception as ex:
                exceptions.append(ex)

        def subscriber():
            try:
                for i in range(100):
                    bus.subscribe("AsyncEvent", DynamicSubscriber(bus, 0))
            except Exception as ex:
                exceptions.append(ex)

        t1 = threading.Thread(target=publisher)
        t2 = threading.Thread(target=subscriber)
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        # En la versión vulnerable, _subscribers puede corromperse o lanzar excepciones
        # dependiendo de cómo se maneja internamente.
        # En la versión segura, debe usar threading.Lock() y copias defensivas al iterar.
        
        # Validaremos en la implementación que se use threading.Lock
        import inspect
        source = inspect.getsource(SystemEventBus)
        if "threading.Lock()" not in source and "Lock()" not in source:
            self.fail("H-08 VULNERABILIDAD: SystemEventBus no utiliza mecanismos de sincronización (Lock).")
            
        if len(exceptions) > 0:
            self.fail(f"H-08 VULNERABILIDAD: Excepción de concurrencia: {exceptions[0]}")

if __name__ == '__main__':
    unittest.main()
