import unittest
from jarvis.events.event_bus import SystemEventBus, EventStorageException
from jarvis.events.event_store import EventStore
from jarvis.events.contracts import SystemEvent
import time

class FailingEventStore(EventStore):
    def append(self, event: SystemEvent) -> None:
        raise IOError("Disk failure")

    def persist_security_alert(self, event: SystemEvent) -> None:
        pass

    def get(self, event_id: str, workspace_id: str) -> SystemEvent:
        return None

    def list(self, workspace_id: str):
        return []

    def check_correlation_exists(self, correlation_id: str) -> bool:
        return False
    def get_events_by_correlation(self, correlation_id: str, workspace_id: str):
        return []

    def query(self, event_type: str, workspace_id: str):
        return []

class TestArb6CriticalEventGovernance(unittest.TestCase):
    def test_h05_critical_events_fail_closed(self):
        store = FailingEventStore()
        bus = SystemEventBus(store=store)
        
        # Lista de eventos críticos reales que deben abortar si falla el disco
        real_critical_events = [
            "MissionAccepted",
            "MissionCompleted",
            "MissionFailed",
            "AgentExecutionStarted",
            "AgentCompleted",
            "AgentFailed",
            "MemoryWritten",
            "RuntimeBootstrapping",
            "RuntimeStopped",
            "CoreStarted",
            "CoreStopped"
        ]
        
        for event_type in real_critical_events:
            event = SystemEvent(
                event_id="evt_test", timestamp=time.time(), correlation_id="c1", causation_id="c1",
                aggregate_id="agg1", aggregate_type="Test", event_type=event_type,
                payload={}, metadata={}, workspace_id="ws1"
            )
            
            # They should all raise EventStorageException (fail-closed)
            with self.assertRaises(EventStorageException, msg=f"VULNERABILITY: Event {event_type} did not trigger fail-closed policy!"):
                bus.publish(event)

if __name__ == '__main__':
    unittest.main()
