import unittest
import sys
import os
sys.path.insert(0, os.path.abspath('codigo'))
from jarvis.core.contracts import CoreRequest
from jarvis.core.context_manager import ContextManager
from jarvis.core.exceptions import ContextResolutionException
import uuid

class TestArb6CoreDefaults(unittest.TestCase):
    def test_h02_core_request_no_default_workspace(self):
        # A request created without workspace_id should fail at construction (TypeError)
        with self.assertRaises(TypeError, msg="VULNERABILITY: CoreRequest allowed instantiation without workspace_id!"):
            req = CoreRequest(
                request_id=str(uuid.uuid4()),
                user_id="test_client",
                message="Test mission"
            )

    def _get_dummy_intent(self):
        from jarvis.core.contracts import ParsedIntent, IntentType
        return ParsedIntent(intent_type=IntentType.QUERY, confidence=1.0, target_capability="test")

    def test_h02_context_manager_rejects_none_workspace(self):
        ctx_manager = ContextManager()
        
        req_none = CoreRequest(
            request_id=str(uuid.uuid4()),
            user_id="test_client",
            message="Test mission",
            workspace_id=None
        )
        
        with self.assertRaises(ContextResolutionException, msg="ContextManager allowed None workspace_id!"):
            ctx_manager.resolve_context(req_none, self._get_dummy_intent())

    def test_h02_context_manager_rejects_empty_workspace(self):
        ctx_manager = ContextManager()
        
        req_empty = CoreRequest(
            request_id=str(uuid.uuid4()),
            user_id="test_client",
            message="Test mission",
            workspace_id="   "
        )
        
        with self.assertRaises(ContextResolutionException, msg="ContextManager allowed empty workspace_id!"):
            ctx_manager.resolve_context(req_empty, self._get_dummy_intent())

    def test_h02_context_manager_accepts_valid_workspace(self):
        ctx_manager = ContextManager()
        
        req_valid = CoreRequest(
            request_id=str(uuid.uuid4()),
            user_id="test_client",
            message="Test mission",
            workspace_id="tenant_123"
        )
        
        ctx = ctx_manager.resolve_context(req_valid, self._get_dummy_intent())
        self.assertEqual(ctx.workspace_id, "tenant_123")

if __name__ == '__main__':
    unittest.main()
