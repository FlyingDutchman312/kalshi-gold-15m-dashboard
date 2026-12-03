import json
import unittest
from unittest.mock import Mock,patch
from gold_provider_runtime import run_collection,start_collection,valid_destination

CONFIG=("https://example.supabase.co","test-key")
def fake_collector(duration,interval,emit):
    for i in range(1,5):
        emit(json.dumps(dict(sequence=i,sampled_at="2026-12-03T21:30:00Z",status="fresh_provider_update",research_only=True,orders_enabled=False,model_eligible=False)))
    return {"status":"duration_completed","samples":4}

class RuntimeTests(unittest.TestCase):
    def test_disabled_default(self):
        with patch.dict("os.environ",{},clear=True),patch("gold_provider_runtime.Thread") as thread:
            self.assertIsNone(start_collection(CONFIG))
            thread.assert_not_called()
    def test_enabled_thread(self):
        with patch.dict("os.environ",{"GOLD_PROVIDER_COLLECT_ENABLED":"true"}),patch("gold_provider_runtime.Thread") as thread:
            start_collection(CONFIG)
            thread.return_value.start.assert_called_once()
    def test_destination(self):
        self.assertTrue(valid_destination(CONFIG[0]))
        for url in ("http://example.supabase.co","https://evil.org","https://example.supabase.co.evil.org","https://example.supabase.co/path","https://user@example.supabase.co"):
            self.assertFalse(valid_destination(url))
    def test_append_only(self):
        client=Mock()
        client.post.return_value.status_code=201
        result=run_collection(CONFIG,fake_collector,client)
        self.assertEqual(result["acknowledged"],4)
        self.assertEqual(result["write_failures"],0)
        for i,call in enumerate(client.post.call_args_list,1):
            self.assertEqual(call.args[0],CONFIG[0]+"/rest/v1/gold_provider_evidence_v12a")
            self.assertEqual(call.kwargs["json"]["sequence"],i)
            self.assertEqual(call.kwargs["json"]["run_id"],result["run_id"])
            self.assertFalse(call.kwargs["json"]["evidence"]["model_eligible"])
            self.assertFalse(call.kwargs["allow_redirects"])
    def test_stop_after_three_storage_failures(self):
        client=Mock()
        client.post.return_value.status_code=503
        result=run_collection(CONFIG,fake_collector,client)
        self.assertEqual(result["status"],"collection_failed")
        self.assertEqual(result["write_failures"],3)
        self.assertEqual(client.post.call_count,3)
    def test_invalid_config(self):
        with self.assertRaises(ValueError):run_collection(("https://evil.org","key"),fake_collector,Mock())
