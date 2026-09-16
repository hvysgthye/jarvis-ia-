import unittest
import sys
import os
sys.path.insert(0, os.path.abspath('codigo'))
import time
from typing import List, Optional
from jarvis.events.contracts import SystemEvent
from jarvis.events.event_store import EventStore
from jarvis.events.event_bus import SystemEventBus, EventStorageException
from jarvis.core.engine import CoreEngine
from jarvis.core.services import CoreServices
from jarvis.core.contracts import CoreRequest, CoreStatus

class FailingEventStore(EventStore):
    """EventStore malicioso que siempre falla (simulando disco lleno o red caída)."""
    def append(self, event: SystemEvent) -> None:
        raise Exception("Disk full")

    def persist_security_alert(self, event: SystemEvent) -> None:
        pass

    def get(self, event_id: str, workspace_id: str) -> Optional[SystemEvent]:
        return None

    def list(self, workspace_id: str) -> List[SystemEvent]:
        return []

    def check_correlation_exists(self, correlation_id: str) -> bool:
        return False
    def get_events_by_correlation(self, correlation_id: str, workspace_id: str):
        return []

    def query(self, event_type: str, workspace_id: str) -> List[SystemEvent]:
        return []

class TestArb5CoreCrashLoop(unittest.TestCase):
    def setUp(self):
        self.failing_store = FailingEventStore()
        self.bus = SystemEventBus(store=self.failing_store)
        self.services = CoreServices.create_default(event_bus=self.bus)
        self.core = CoreEngine(services=self.services)
        try:
            self.core.start()
        except EventStorageException:
            pass # Expected since CoreStarted is critical and store fails
        
        # Actually CoreEngine.start calls _publish_event which calls bus.publish which raises EventStorageException since CoreStarted is not critical? Wait, CoreStateChanged is critical. CoreStarted is not in CRITICAL_EVENTS!
        # Let's check: in EventBus CRITICAL_EVENTS has: "MissionStarted", "MissionCompleted", "MissionFailed", "RuntimeStateChanged", "CoreStateChanged", etc.
        # "CoreStarted" is not critical. So it will just log error.

    def test_h04_core_crash_loop(self):
        req = CoreRequest(
            request_id="req_123",
            workspace_id="test_ws",
            message="Do something"
        )
        
        # When Core processes this, it publishes "MissionAccepted" (Wait, is MissionAccepted critical? MissionStarted is).
        # Actually, let's see. If _publish_event("MissionFailed") is called, it might fail if MissionFailed is critical.
        # If the bug exists, CoreEngine.process will raise an unhandled exception (EventStorageException) instead of returning a CoreResponse!
        try:
            response = self.core.process(req)
            # If we reach here, it means it didn't crash.
            # It should return a CoreResponse indicating an error.
            self.assertEqual(response.status, CoreStatus.ERROR)
            print(f"DEBUG STATUS: {response.status}, ERROR: {response.error.code} - {response.error.message}")
            self.assertEqual(response.error.code, "EVENT_INFRASTRUCTURE_FAILURE")
        except EventStorageException:
            self.fail("H-04 VULNERABILIDAD: Crash Loop de EventStore! La excepción escapó de CoreEngine.process()")
        except Exception as e:
            self.fail(f"H-04 VULNERABILIDAD: Excepción no manejada escapó: {e}")

if __name__ == '__main__':
    unittest.main()
