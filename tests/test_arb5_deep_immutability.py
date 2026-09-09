import unittest
import time
from jarvis.events.contracts import SystemEvent

class CustomMutableObject:
    def __init__(self, value):
        self.value = value
        
class TestArb5DeepImmutability(unittest.TestCase):
    def test_h07_deep_immutability_bypass(self):
        from jarvis.events.workspace_registry import WorkspaceRegistry
        from jarvis.events.exceptions import InvalidEventPayloadException
        WorkspaceRegistry.register("test_ws")
        mutable_obj = CustomMutableObject("safe")
        mutable_bytes = bytearray(b"safe")
        
        with self.assertRaises(InvalidEventPayloadException):
            event = SystemEvent(
                event_id="evt_001",
                timestamp=time.time(),
                correlation_id="corr_01",
                causation_id=None,
                aggregate_id="agg_01",
                aggregate_type="Agent",
                event_type="TestEvent",
                payload={"obj": mutable_obj, "bytes": mutable_bytes},
                metadata={},
                workspace_id="test_ws"
            )

if __name__ == '__main__':
    unittest.main()
