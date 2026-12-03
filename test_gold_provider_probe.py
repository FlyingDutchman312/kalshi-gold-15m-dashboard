import unittest
from unittest.mock import patch, Mock
from datetime import datetime, timezone, timedelta
import requests
from gold_provider_probe import evaluate, probe, run

class GoldProviderTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,3,21,25,tzinfo=timezone.utc)
        self.payload=dict(symbol="XAU",currency="USD",price=3738.07,updatedAt=(self.now-timedelta(seconds=10)).isoformat())
    def check(self, **changes):
        return evaluate(dict(self.payload,**changes),self.now,0.2)
    def test_fresh(self):
        r=self.check()
        self.assertEqual(r["status"],"fresh_provider_update")
        self.assertEqual(r["provider_age_seconds"],10)
        self.assertFalse(r["model_eligible"])
        self.assertFalse(r["exchange_time_verified"])
        self.assertFalse(r["settlement_reference_verified"])
    def test_invalid_prices(self):
        for p in (0,-1,True,float("nan"),float("inf"),"3738",None):
            with self.subTest(price=p): self.assertEqual(self.check(price=p)["status"],"invalid_payload")
    def test_wrong_instrument(self):
        self.assertEqual(self.check(symbol="XAG")["status"],"invalid_payload")
        self.assertEqual(self.check(currency="EUR")["status"],"invalid_payload")
    def test_invalid_timestamp(self):
        for t in ("bad","2026-12-03T21:25:00",None):
            self.assertEqual(self.check(updatedAt=t)["status"],"invalid_payload")
    def test_stale_and_future(self):
        for offset,status in ((-46,"stale"),(3,"future_timestamp"),(-45,"fresh_provider_update"),(2,"fresh_provider_update")):
            self.assertEqual(self.check(updatedAt=(self.now+timedelta(seconds=offset)).isoformat())["status"],status)
    def test_duplicates_conflicts_order(self):
        prev=self.check()
        for changes,status in (({},"duplicate"),({"price":3700},"timestamp_conflict"),({"updatedAt":(self.now-timedelta(seconds=11)).isoformat()},"out_of_order")):
            self.assertEqual(evaluate(dict(self.payload,**changes),self.now,0.2,prev)["status"],status)
    def test_http_failure(self):
        client=Mock()
        for status in (301,401,403,429,500):
            client.get.return_value.status_code=status
            self.assertEqual(probe(client)["status"],"http_"+str(status))
        self.assertFalse(client.get.call_args.kwargs["allow_redirects"])
    def test_network_failure(self):
        client=Mock()
        client.get.side_effect=requests.Timeout()
        self.assertEqual(probe(client)["status"],"network_or_decode_error")
    def test_run_stops_on_rate_limit(self):
        with patch("gold_provider_probe.probe",return_value={"status":"http_429","model_eligible":False}) as p, patch("gold_provider_probe.time.sleep") as sleep:
            result=run(5,30)
            self.assertEqual(p.call_count,1)
            sleep.assert_not_called()
            self.assertFalse(result["model_eligible"])
    def test_bounds(self):
        for samples,interval in ((0,30),(121,30),(1,29),(1,float("inf"))):
            with self.assertRaises(ValueError): run(samples,interval)
    def test_unique_updates(self):
        row=self.check()
        newer=dict(row,provider_at=self.now.isoformat(),provider_age_seconds=0)
        duplicate=dict(row,status="duplicate")
        with patch("gold_provider_probe.probe",side_effect=[row,duplicate,newer]),patch("gold_provider_probe.time.sleep"):
            result=run(3,30)
        self.assertEqual(result["unique_fresh_updates"],2)
        self.assertEqual(result["observed_update_gaps_seconds"],[10])
        self.assertEqual(result["counts"]["duplicate"],1)
        self.assertFalse(result["orders_enabled"])

if __name__=="__main__": unittest.main()
