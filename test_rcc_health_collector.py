import unittest
from unittest.mock import Mock, patch
import rcc_health_collector as c

TOKEN = "t" * 40

class CollectorTests(unittest.TestCase):
    def client(self, status=204):
        client = Mock()
        client.post.return_value.__enter__ = Mock(return_value=Mock(status_code=status))
        client.post.return_value.__exit__ = Mock(return_value=False)
        return client

    def test_disabled_default(self):
        with patch.dict(c.os.environ, {}, clear=True):
            self.assertIsNone(c.start_health_collection())

    def test_invalid_configuration(self):
        with patch.dict(c.os.environ, {"RCC_COLLECT_ENABLED":"true","RCC_COLLECT_TOKEN":"short"}, clear=True):
            self.assertIsNone(c.start_health_collection())

    def test_invalid_token_never_requests(self):
        client = self.client()
        self.assertFalse(c.collect_once("short", client))
        self.assertFalse(c.collect_once("a"*40+"\n", client))
        client.post.assert_not_called()

    def test_success_and_request_bounds(self):
        client = self.client()
        self.assertTrue(c.collect_once(TOKEN, client))
        client.post.assert_called_once_with(c.URL, headers={"Authorization":"Bearer "+TOKEN,"Accept":"application/json"},timeout=(5,35),allow_redirects=False,stream=True)

    def test_non_acknowledgement(self):
        for status in (200, 302, 401, 429, 503):
            self.assertFalse(c.collect_once(TOKEN,self.client(status)))

    def test_network_failure_releases_lock(self):
        client = self.client()
        client.post.side_effect = TimeoutError()
        self.assertFalse(c.collect_once(TOKEN, client))
        self.assertTrue(c.collect_once(TOKEN,self.client()))

    def test_overlapping_request_rejected(self):
        client = self.client()
        with c._lock:
            self.assertFalse(c.collect_once(TOKEN,client))
        client.post.assert_not_called()

if __name__ == "__main__":
    unittest.main()
