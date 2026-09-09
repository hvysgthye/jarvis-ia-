import unittest
import sys
import os
sys.path.insert(0, os.path.abspath('codigo'))
from jarvis.events.event_bus import SystemEventBus
from jarvis.events.contracts import SystemEvent
import time
from jarvis.events.exceptions import InvalidEventPayloadException

class TestArb6EventPoisoning(unittest.TestCase):
    def test_h07_rejects_dunder_keys(self):
        bus = SystemEventBus()
        
        with self.assertRaises(InvalidEventPayloadException, msg="VULNERABILITY: Dunder keys allowed in event payload"):
            event = SystemEvent(
                event_id="evt_poison", timestamp=time.time(), correlation_id="c1", causation_id="c1",
                aggregate_id="agg1", aggregate_type="Test", event_type="TestEvent",
                payload={"normal_key": "ok", "__class__": "malicious_override"}, metadata={}, workspace_id="ws1"
            )
            bus.publish(event)

    def test_h07_rejects_callable_payloads(self):
        bus = SystemEventBus()
        
        def malicious_func():
            pass
            
        with self.assertRaises(InvalidEventPayloadException, msg="VULNERABILITY: Callable objects allowed in event payload"):
            event = SystemEvent(
                event_id="evt_poison", timestamp=time.time(), correlation_id="c1", causation_id="c1",
                aggregate_id="agg1", aggregate_type="Test", event_type="TestEvent",
                payload={"func": malicious_func}, metadata={}, workspace_id="ws1"
            )
            bus.publish(event)

if __name__ == '__main__':
    unittest.main()
