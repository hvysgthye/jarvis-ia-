import unittest
import time
from typing import Any, Dict
from jarvis.agents.capabilities.sandbox import CapabilitySandbox
from jarvis.agents.capabilities.file_read import WorkspaceScopedFileReadCapability
from jarvis.agents.capabilities.contracts import CapabilityResult
from jarvis.agents.contracts import AgentTaskRequest, ExecutionContext

class TestPhase11CCapabilities(unittest.TestCase):
    def test_c1_c5_sandbox_fail_closed_and_timeout(self):
        sandbox = CapabilitySandbox(timeout_seconds=0.1)
        
        # Capability que duerme para forzar timeout
        class TimeoutCapability:
            @property
            def capability_name(self): return "TIMEOUT"
            def execute(self, req):
                time.sleep(0.5)
                return CapabilityResult(success=True, output_text="Done")
                
        req = AgentTaskRequest(
            task_id="t1",
            mission_id="m1",
            agent_type="TIMEOUT",
            objective="Wait",
            execution_context=ExecutionContext(workspace_id="ws1", user_id="u1")
        )
        
        res = sandbox.execute_in_sandbox(TimeoutCapability(), req)
        self.assertFalse(res.success)
        self.assertEqual(res.error_message, "CAPABILITY TIMEOUT")

        # Capability que lanza excepcion (crash)
        class CrashingCapability:
            @property
            def capability_name(self): return "CRASH"
            def execute(self, req):
                raise ValueError("BOOM")
                
        res2 = sandbox.execute_in_sandbox(CrashingCapability(), req)
        self.assertFalse(res2.success)
        self.assertTrue("SANDBOX ESCAPE OR CRASH" in res2.error_message)

    def test_c2_workspace_scoped_file_read(self):
        sandbox = CapabilitySandbox()
        cap = WorkspaceScopedFileReadCapability()
        
        # 1. Path valido
        req1 = AgentTaskRequest(
            task_id="t1", mission_id="m1", agent_type="WORKSPACE_FILE_READ", objective="Read",
            execution_context=ExecutionContext(workspace_id="ws_test", user_id="u1"),
            parameters={"file_path": "/workspaces/ws_test/data.txt"}
        )
        res1 = sandbox.execute_in_sandbox(cap, req1)
        # Should fail clean since file doesn't exist, but NOT escape
        self.assertFalse(res1.success)
        self.assertIn("FILE NOT FOUND", res1.error_message)
        
        # 2. Path escape (fuera del workspace)
        req2 = AgentTaskRequest(
            task_id="t2", mission_id="m1", agent_type="WORKSPACE_FILE_READ", objective="Read",
            execution_context=ExecutionContext(workspace_id="ws_test", user_id="u1"),
            parameters={"file_path": "/workspaces/ws_other/data.txt"}
        )
        res2 = sandbox.execute_in_sandbox(cap, req2)
        self.assertFalse(res2.success)
        self.assertIn("WORKSPACE ESCAPE DETECTED", res2.error_message)

        # 3. Path traversal
        req3 = AgentTaskRequest(
            task_id="t3", mission_id="m1", agent_type="WORKSPACE_FILE_READ", objective="Read",
            execution_context=ExecutionContext(workspace_id="ws_test", user_id="u1"),
            parameters={"file_path": "/workspaces/ws_test/../ws_other/data.txt"}
        )
        res3 = sandbox.execute_in_sandbox(cap, req3)
        self.assertFalse(res3.success)
        # normpath will resolve .. to /workspaces/ws_other/data.txt
        # Which will fail the startswith check!
        self.assertTrue("WORKSPACE ESCAPE DETECTED" in res3.error_message or "PATH TRAVERSAL DETECTED" in res3.error_message)

if __name__ == "__main__":
    unittest.main()