"""Offline Gold reliability tests: no real API, database or trading access."""
from datetime import datetime, timezone, timedelta
from unittest.mock import patch, Mock
import requests
import pytest
import gold_core as g
import gold_worker as w
from gold_runtime_health import Health

NOW=datetime(2026,12,3,2,0,tzinfo=timezone.utc)
CONFIG=("https://example.supabase.co","test")
def response(status, retry=None):
    r=requests.Response()
    r.status_code=status
    r._content=b'[]'
    if retry is not None: r.headers["Retry-After"]=retry
    return r

def test_cooldown_blocks_discovery_and_settlement_until_retry_after():
    t=[100.]
    gate=g.PublicReadGate(clock=lambda:t[0])
    session=Mock()
    session.get.side_effect=[response(429,"45"),response(200)]
    with patch.object(g,"GATE",gate):
        with pytest.raises(requests.HTTPError): g.get_json("/markets",session=session)
        with pytest.raises(g.ProviderCooldown): g.get_json("/markets/KXGOLD15M-A",session=session)
        assert session.get.call_count==1
        assert gate.diagnostics()==dict(rate_limited=1,deferred=1,cooldown_remaining_seconds=45.)
        t[0]+=45
        gate.before()

@pytest.mark.parametrize("value",["NaN","inf","invalid","-10"])
def test_bad_retry_after_is_bounded(value):
    gate=g.PublicReadGate(clock=lambda:100.)
    gate.response(response(429,value))
    assert gate.diagnostics()["cooldown_remaining_seconds"]==10

def test_exponential_backoff_and_success_reset():
    t=[100.]
    gate=g.PublicReadGate(clock=lambda:t[0])
    for delay in [10,20,40,80,120,120]:
        gate.response(response(429))
        assert gate.diagnostics()["cooldown_remaining_seconds"]==delay
        t[0]+=delay
    gate.response(response(200))
    gate.response(response(429))
    assert gate.diagnostics()["cooldown_remaining_seconds"]==10

@pytest.mark.parametrize("failure",[requests.Timeout(),requests.ConnectionError()])
def test_get_retries_transient_network_failure(failure):
    with patch.object(g.requests,"request",side_effect=[failure,response(200)]) as req, patch.object(g.time,"sleep"):
        assert g.supa("GET","gold_forward_signals",CONFIG)==[]
        assert req.call_count==2

def test_get_retries_service_unavailable_once():
    with patch.object(g.requests,"request",side_effect=[response(503),response(503)]) as req, patch.object(g.time,"sleep"):
        with pytest.raises(requests.HTTPError): g.supa("GET","gold_forward_signals",CONFIG)
        assert req.call_count==2

@pytest.mark.parametrize("method,status",[("GET",401),("GET",429),("POST",503),("PATCH",503)])
def test_no_retry_for_auth_rate_limit_or_writes(method,status):
    with patch.object(g.requests,"request",return_value=response(status)) as req:
        with pytest.raises(requests.HTTPError): g.supa(method,"gold_forward_signals",CONFIG)
        assert req.call_count==1

@pytest.mark.parametrize("method",["POST","PATCH"])
def test_ambiguous_write_timeout_not_replayed(method):
    with patch.object(g.requests,"request",side_effect=requests.Timeout()) as req:
        with pytest.raises(requests.Timeout): g.supa(method,"gold_forward_signals",CONFIG)
        assert req.call_count==1

def pending_rows(count):
    return [dict(market_ticker="KXGOLD15M-"+str(i),close_ts=int(NOW.timestamp())-300) for i in range(count)]

def test_settlement_isolates_bad_market_preserves_null_guard():
    errors=[]
    rows=pending_rows(3)
    with patch.object(g,"pending",return_value=[rows[0],rows[0],*rows[1:]]), patch.object(g,"settled_result",side_effect=[ValueError("bad"),1,0]) as read, patch.object(g,"supa") as db:
        found=g.settle_pending(CONFIG,NOW,on_error=errors.append)
        assert len(errors)==1 and read.call_count==3
        assert found=={rows[1]["market_ticker"]:1,rows[2]["market_ticker"]:0}
        assert db.call_count==2
        for call in db.call_args_list:
            assert call.args[0]=="PATCH" and call.args[3]["yes_won"]=="is.null"
            assert set(call.args[4])=={"yes_won","settled_at"}

def test_settlement_stops_on_cooldown_and_caps_work():
    with patch.object(g,"pending",return_value=pending_rows(20)), patch.object(g,"settled_result",side_effect=g.ProviderCooldown()) as read:
        assert g.settle_pending(CONFIG,NOW,on_error=lambda e:None)=={}
        assert read.call_count==1
    with patch.object(g,"pending",return_value=pending_rows(20)), patch.object(g,"settled_result",return_value=None) as read:
        assert len(g.settle_pending(CONFIG,NOW,on_error=lambda e:None))==12
        assert read.call_count==12

def test_no_unmatured_settlement():
    with patch.object(g,"pending",return_value=[dict(market_ticker="KXGOLD15M-X",close_ts=int(NOW.timestamp())-30)]), patch.object(g,"settled_result") as read:
        assert g.settle_pending(CONFIG,NOW)=={}
        read.assert_not_called()

def test_failure_evidence_survives_success_and_partial_cycle():
    with patch.dict("os.environ",{"GOLD_RUNTIME_HEALTH_ENABLED":"false"}):
        h=Health(CONFIG)
    h.enabled=True
    h.record("error",stage="settlement",category="http_503")
    h.record("settlement",checked=1,resolved=1,partial=True)
    assert h.data["last_error_category"]=="http_503"
    h.record("settlement",checked=1,resolved=1,partial=False)
    assert h.data["last_error_category"] is None
    assert h.data["last_failure_category"]=="http_503"
    assert h.data["last_failure_at"] and h.data["settlement_errors"]==1
    h.record("provider",rate_limited=2,deferred=3,cooldown_remaining_seconds=10)
    assert h.data["provider_deferred"]==3

def test_model_and_checkpoint_contract_unchanged():
    assert g.CHECKPOINTS==(3,5,7,9,11)
    market=dict(yes_bid_dollars=".40",yes_ask_dollars=".50")
    assert g.estimate(market,.35)["p_yes"]==pytest.approx(.47)

def test_worker_skips_expired_checkpoint_but_still_runs_settlement_and_heartbeat():
    close=NOW+timedelta(minutes=11,seconds=1)
    market=dict(ticker="KXGOLD15M-X",close_time=close.isoformat(),yes_bid_dollars=".40",yes_ask_dollars=".50")
    # At receipt: minute 3:59; before save: minute 4:00.
    clock=Mock()
    clock.now.side_effect=[NOW,NOW,NOW+timedelta(seconds=1),NOW+timedelta(seconds=2)]
    health=Mock()
    with patch.object(w,"datetime",clock), patch.object(w,"store_config",return_value=CONFIG), patch.object(w,"Health",return_value=health), patch.object(w,"discover",return_value=market), patch.object(w,"save_prediction") as save, patch.object(w,"settle_pending",return_value={}) as settle, patch.object(w.time,"monotonic",return_value=1000), patch.object(w.time,"sleep",side_effect=KeyboardInterrupt):
        with pytest.raises(KeyboardInterrupt): w.main()
        save.assert_not_called()
        settle.assert_called_once()
        health.submit.assert_called_once()
