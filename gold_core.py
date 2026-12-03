"""Market-quote based Gold KXGOLD15M observation engine. NO order endpoints."""
import os
import math
import time
from datetime import datetime, timezone
from urllib.parse import quote
import requests
from threading import Lock
from email.utils import parsedate_to_datetime

SERIES = 'KXGOLD15M'
API = 'https://external-api.kalshi.com/trade-api/v2'
CHECKPOINTS = (3, 5, 7, 9, 11)


def utc(s):
    if not s: return None
    return datetime.fromisoformat(str(s).replace('Z', '+00:00')).astimezone(timezone.utc)


def number(x):
    try:
        z = float(x)
        return z if 0 <= z <= 1 else None
    except (TypeError, ValueError):
        return None


class ProviderCooldown(RuntimeError):
    pass

class PublicReadGate:
    """Worker-local Kalshi cooldown; no cross-service coordination claimed."""
    def __init__(self, clock=time.monotonic):
        self.clock=clock
        self.until=0
        self.strikes=0
        self.rate_limited=0
        self.deferred=0
        self.lock=Lock()
    def before(self):
        with self.lock:
            if self.clock()<self.until:
                self.deferred+=1
                raise ProviderCooldown("Kalshi cooldown")
    def response(self, response):
        with self.lock:
            if response.status_code==429:
                self.rate_limited+=1
                self.strikes+=1
                delay=min(120, 10*2**min(4,self.strikes-1))
                raw=response.headers.get("Retry-After","")
                try:
                    retry_after=float(raw)
                    if math.isfinite(retry_after): delay=max(delay,retry_after)
                except (TypeError,ValueError):
                    try: delay=max(delay,(parsedate_to_datetime(raw)-datetime.now(timezone.utc)).total_seconds())
                    except (TypeError,ValueError,OverflowError): pass
                self.until=max(self.until,self.clock()+delay)
            elif 200<=response.status_code<300:
                self.strikes=0
    def diagnostics(self):
        with self.lock:
            return dict(rate_limited=self.rate_limited,deferred=self.deferred,cooldown_remaining_seconds=max(0,round(self.until-self.clock(),1)))

GATE=PublicReadGate()

def error_category(exc):
    if isinstance(exc,ProviderCooldown): return "provider_cooldown"
    if isinstance(exc,requests.Timeout): return "timeout"
    if isinstance(exc,requests.HTTPError) and exc.response is not None: return "http_"+str(exc.response.status_code)
    if isinstance(exc,requests.ConnectionError): return "connection_error"
    return type(exc).__name__

def get_json(path, params=None, session=None):
    client = session or requests
    GATE.before()
    response = client.get(API + path, params=params, timeout=15)
    GATE.response(response)
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict): raise ValueError('Kalshi response was not a JSON object')
    return data


def discover(now=None, session=None):
    now = now or datetime.now(timezone.utc)
    result = get_json('/markets', {'series_ticker': SERIES, 'status': 'open', 'limit': 100}, session)
    candidates = []
    for m in result.get('markets', []):
        if not str(m.get('ticker', '')).startswith(SERIES + '-'): continue
        close = utc(m.get('close_time'))
        opened = utc(m.get('open_time'))
        if not close or not (0 < (close-now).total_seconds() <= 900): continue
        # Guard against old markets whose trading windows don't match a 15m contract.
        if opened and now < opened: continue
        candidates.append(m)
    candidates.sort(key=lambda m: utc(m['close_time']))
    return candidates[0] if candidates else None


def bid_ask(m):
    bid = number(m.get('yes_bid_dollars'))
    ask = number(m.get('yes_ask_dollars'))
    # Older snapshots may use cents; do not interpret a missing quote as zero.
    if bid is None and m.get('yes_bid') is not None: bid = number(float(m['yes_bid'])/100)
    if ask is None and m.get('yes_ask') is not None: ask = number(float(m['yes_ask'])/100)
    if bid is None or ask is None or bid <= 0 or ask >= 1 or bid > ask: return None
    return bid, ask


def minute_of_market(m, now=None):
    now = now or datetime.now(timezone.utc)
    close = utc(m.get('close_time'))
    if not close: return None
    elapsed = now.timestamp() - (close.timestamp()-900)
    if elapsed < 0 or elapsed >= 900: return None
    return int(elapsed//60)


def estimate(m, previous_mid=None):
    """Uncalibrated quote-momentum heuristic; not a statistical confidence level."""
    ba = bid_ask(m)
    if not ba: return None
    bid, ask = ba
    mid = (bid+ask)/2
    spread = ask-bid
    # 20% of the observed quote midpoint change, capped at 3pp to avoid false precision.
    move = max(-.03, min(.03, .2*(mid-previous_mid))) if previous_mid is not None else 0.0
    p_yes = max(.01, min(.99, mid+move))
    return {'p_yes': p_yes, 'mid': mid, 'bid': bid, 'ask': ask, 'spread': spread,
            'momentum_adjustment':move, 'direction':'UP' if p_yes >= .5 else 'DOWN'}


def settled_result(ticker, session=None):
    if not ticker.startswith(SERIES+'-'): raise ValueError('Non-Gold ticker')
    escaped = quote(ticker, safe='')
    for path in ('/markets/'+escaped, '/historical/markets/'+escaped):
        try: m = get_json(path, session=session).get('market', {})
        except requests.HTTPError as exc:
            if exc.response is not None and exc.response.status_code == 404: continue
            raise
        result = str(m.get('result') or '').lower()
        if result in ('yes','no') and str(m.get('status','')).lower() in ('settled', 'finalized'):
            return 1 if result == 'yes' else 0
    return None


def store_config():
    u=os.getenv('SUPABASE_URL','').strip().rstrip('/')
    k=os.getenv('SUPABASE_SECRET_KEY','').strip()
    if u.endswith('/rest/v1'): u=u[:-8]
    return u,k


def headers(key, prefer=None):
    h={'apikey':key, 'Content-Type':'application/json'}
    # Opaque sb_publishable_/sb_secret_ keys go in 'apikey' only.
    # The legacy anon JWT can be used as Bearer for backward compatibility.
    if not (key.startswith('sb_secret_') or key.startswith('sb_publishable_')):
        h['Authorization']='Bearer '+key
    if prefer: h['Prefer']=prefer
    return h


def supa(method, table, config, params=None, data=None):
    url,key=config
    if not url or not key: raise RuntimeError('SUPABASE_URL and SUPABASE_SECRET_KEY required')
    pref='resolution=ignore-duplicates,return=minimal' if method=='POST' else None
    # GET only: a single bounded retry. Do not replay ambiguous POST/PATCH writes.
    for attempt in range(2 if method=='GET' else 1):
        try:
            resp=requests.request(method, f'{url}/rest/v1/{table}', params=params, headers=headers(key,pref), json=data, timeout=20)
            resp.raise_for_status()
            return resp.json() if resp.content else []
        except (requests.Timeout,requests.ConnectionError,requests.HTTPError) as exc:
            transient=isinstance(exc,(requests.Timeout,requests.ConnectionError)) or (exc.response is not None and exc.response.status_code in (502,503,504))
            if method!='GET' or attempt or not transient: raise
            time.sleep(.25)


def save_prediction(m, minute, estimate_data, config, now=None):
    now=now or datetime.now(timezone.utc)
    ticker=str(m['ticker'])
    if not ticker.startswith(SERIES+'-') or minute not in CHECKPOINTS: raise ValueError('Invalid Gold market or minute')
    close=utc(m['close_time'])
    if not close or now >= close: raise ValueError('Closed market')
    row={'market_ticker':ticker, 'minute':minute, 'close_ts':int(close.timestamp()),
         'observed_at':now.isoformat(), 'p_yes':estimate_data['p_yes'],
         'yes_bid':estimate_data['bid'], 'yes_ask':estimate_data['ask'],
         'baseline_mid':estimate_data['mid'], 'direction':estimate_data['direction'],
         'decision':'OBSERVATION', 'model_version':estimate_data.get('model_version','gold_quote_momentum_v1'),
         'quote_p_yes':estimate_data.get('quote_p_yes',estimate_data['p_yes']),
         'fundamentals':estimate_data.get('fundamentals',{})}
    supa('POST','gold_forward_signals',config,{'on_conflict':'market_ticker,minute'},row)
    return row


def pending(config, limit=120):
    return supa('GET','gold_forward_signals',config,{'select':'market_ticker,close_ts','yes_won':'is.null','order':'close_ts.asc','limit':str(limit)})


def settle_pending(config, now=None, on_error=None):
    now=now or datetime.now(timezone.utc)
    found={}
    attempted=set()
    for row in pending(config):
        ticker=row['market_ticker']
        if ticker in attempted: continue
        if int(row['close_ts']) > now.timestamp()-120: continue
        if len(attempted)>=12: break
        attempted.add(ticker)
        try:
            result=settled_result(ticker)
            if result is not None:
                # Count resolution only after successful conditional update request.
                supa('PATCH','gold_forward_signals',config,
                     {'market_ticker':'eq.'+ticker,'yes_won':'is.null'},
                     {'yes_won':result,'settled_at':datetime.now(timezone.utc).isoformat()})
            found[ticker]=result
        except Exception as exc:
            if on_error is None: raise
            on_error(exc)
            if isinstance(exc,ProviderCooldown) or error_category(exc) in ("http_429","http_401","http_403","timeout","connection_error","http_502","http_503","http_504"): break
    return found
