import unittest
from unittest.mock import patch, Mock
from datetime import datetime, timezone
import gold_core as core
import gold_runtime_health as h
class GoldTest(unittest.TestCase):
 def test_disabled(self):
  with patch.dict('os.environ',{'GOLD_RUNTIME_HEALTH_ENABLED':'false'}):
   x=h.Health(('https://example.supabase.co','test'))
   x.record('quote');x.submit()
   self.assertTrue(x.queue.empty())
 def test_evidence(self):
  with patch.dict('os.environ',{'GOLD_RUNTIME_HEALTH_ENABLED':'true','RAILWAY_GIT_COMMIT_SHA':'a'*40}),patch.object(h,'Thread'):
   x=h.Health(('https://example.supabase.co','test'))
   x.record('discovery',market=False);x.record('error',stage='discovery',category='Timeout')
   self.assertEqual(x.data['discovery_state'],'provider_error')
   x.record('discovery',market=True);x.record('quote');x.record('prediction');x.record('settlement',checked=2,resolved=1)
   x.submit()
   row=x.queue.get_nowait()
   self.assertEqual(row['evidence']['prediction_requests'],1)
   self.assertEqual(row['evidence']['settlement_resolved'],1)
   self.assertFalse(row['safety']['orders_enabled'])
   self.assertFalse(row['safety']['real_money_enabled'])
   self.assertNotIn("'test'",str(row))
 def test_invalid_destination(self):
  with patch.dict('os.environ',{'GOLD_RUNTIME_HEALTH_ENABLED':'true'}):
   with self.assertRaises(ValueError):h.Health(('https://example.org','test'))
 def test_estimate_unchanged(self):
  self.assertAlmostEqual(core.estimate({'yes_bid_dollars':.4,'yes_ask_dollars':.5},.4)['p_yes'],.46)
 def test_settlement_only_null(self):
  now=datetime(2026,12,1,tzinfo=timezone.utc)
  with patch.object(core,'pending',return_value=[{'market_ticker':'KXGOLD15M-test','close_ts':1}]),patch.object(core,'settled_result',return_value=1),patch.object(core,'supa') as s:
   self.assertEqual(core.settle_pending(('u','k'),now),{'KXGOLD15M-test':1})
   self.assertEqual(s.call_args.args[3]['yes_won'],'is.null')
