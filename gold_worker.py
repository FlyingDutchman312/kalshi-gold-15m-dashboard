"""Separate 24/7 Gold OBSERVATION worker; zero trading capability."""
from gold_runtime_health import Health
import logging
import time
from collections import deque
from datetime import datetime, timezone
from gold_core import (CHECKPOINTS, discover, estimate, minute_of_market, bid_ask,
                       store_config, save_prediction, settle_pending)

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
LOG=logging.getLogger('gold-worker')


def main():
    config=store_config()
    if not all(config): raise RuntimeError('Supabase variables missing. Gold worker refused to start.')
    health=Health(config)
    history={}
    attempted=set()
    previous_ticker=None
    last_settle=0
    last_idle=0
    LOG.info('KXGOLD15M gold observation worker started: 5-second polling; NO ORDER EXECUTION')
    while True:
        now=datetime.now(timezone.utc)
        stage='discovery'
        try:
            market=discover(now)
            health.record('discovery',market=bool(market))
            stage='processing'
            if market:
                ticker=market['ticker']
                if ticker!=previous_ticker:
                    LOG.info('GOLD MARKET FOUND ticker=%s close=%s',ticker,market.get('close_time'))
                    previous_ticker=ticker
                minute=minute_of_market(market,now)
                ba=bid_ask(market)
                if ba:
                    health.record('quote')
                    series=history.setdefault(ticker,deque(maxlen=100))
                    mid=sum(ba)/2
                    series.append((now.timestamp(),mid))
                    older=[v for t,v in series if t <= now.timestamp()-20]
                    prev=older[-1] if older else None
                    if minute in CHECKPOINTS and (ticker,minute) not in attempted:
                        est=estimate(market,prev)
                        if est:
                            stage='prediction'
                            row=save_prediction(market,minute,est,config,now)
                            health.record('prediction')
                            stage='processing'
                            attempted.add((ticker,minute))
                            LOG.info('GOLD FORECAST SAVED ticker=%s minute=%s direction=%s p_yes=%.4f',
                                     ticker,minute,row['direction'],row['p_yes'])
                elif minute in CHECKPOINTS and (ticker,minute) not in attempted:
                    LOG.warning('GOLD CHECKPOINT WAITING: invalid/missing YES bid and ask ticker=%s minute=%s',ticker,minute)
            elif time.monotonic()-last_idle > 60:
                LOG.info('GOLD MARKET CLOSED/UNAVAILABLE: waiting for an open KXGOLD15M market')
                last_idle=time.monotonic()
        except Exception as exc:
            health.record('error',stage=stage,category=type(exc).__name__)
            LOG.warning('GOLD DISCOVERY/FORECAST FAILED type=%s',type(exc).__name__)
        try:
            if time.monotonic()-last_settle > 120:
                stage='settlement'
                last_settle=time.monotonic()
                states=settle_pending(config,now)
                health.record('settlement',checked=len(states),resolved=sum(v is not None for v in states.values()))
                stage='processing'
                if states: LOG.info('GOLD SETTLEMENT CHECK: checked=%s resolved=%s',len(states),sum(v is not None for v in states.values()))
                last_settle=time.monotonic()
            if len(attempted)>2000:
                attempted={x for x in attempted if x[0]==previous_ticker}
            if len(history)>8:
                history={k:v for k,v in history.items() if k==previous_ticker}
        except Exception as exc:
            health.record('error',stage=stage,category=type(exc).__name__)
            LOG.warning('GOLD FAIL-CLOSED (observation only): %s',type(exc).__name__)
        finally:
            health.submit()
        time.sleep(5)

if __name__=='__main__': main()
