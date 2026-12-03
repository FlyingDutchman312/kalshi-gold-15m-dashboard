"""Bounded, standalone XAU/USD diagnostic. No orders, credentials or persistence."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import math
import time
import requests

URL = "https://api.gold-api.com/price/XAU"
VERSION = "gold_provider_probe_v12a"
MAX_AGE = 45.0
MIN_INTERVAL = 30.0

def evaluate(payload, received, latency, previous=None):
    row = dict(provider="gold-api.com", instrument="XAU/USD",
               received_at=received.isoformat(), latency_seconds=latency,
               timestamp_kind="provider_fetch_time", exchange_time_verified=False,
               settlement_reference_verified=False, model_eligible=False)
    try:
        if not isinstance(payload, dict) or payload.get("symbol") != "XAU" or payload.get("currency") != "USD":
            raise ValueError("instrument_mismatch")
        price = payload.get("price")
        if isinstance(price, bool) or not isinstance(price, (int,float)) or not math.isfinite(price) or price <= 0:
            raise ValueError("invalid_price")
        stamp = datetime.fromisoformat(payload["updatedAt"].replace("Z","+00:00"))
        if stamp.tzinfo is None:
            raise ValueError("missing_timezone")
        age = (received-stamp).total_seconds()
        row.update(price=price, provider_at=stamp.isoformat(), provider_age_seconds=age)
        if age < -2: status="future_timestamp"
        elif age > MAX_AGE: status="stale"
        elif previous and stamp < datetime.fromisoformat(previous["provider_at"]): status="out_of_order"
        elif previous and stamp == datetime.fromisoformat(previous["provider_at"]):
            status="duplicate" if price==previous["price"] else "timestamp_conflict"
        else: status="fresh_provider_update"
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        status="invalid_payload"
    row["status"]=status
    return row

def probe(session, previous=None):
    start=time.monotonic()
    try:
        response=session.get(URL, timeout=(3,5), allow_redirects=False)
        if response.status_code != 200:
            return {"status":"http_"+str(response.status_code),"model_eligible":False}
        payload=response.json()
        return evaluate(payload, datetime.now(timezone.utc), time.monotonic()-start, previous)
    except requests.RequestException:
        return {"status":"network_or_decode_error","model_eligible":False}
    except ValueError:
        return {"status":"invalid_payload","model_eligible":False}

def run(samples=5, interval=30):
    if not isinstance(samples,int) or not 1<=samples<=120 or not math.isfinite(interval) or interval<MIN_INTERVAL:
        raise ValueError("invalid probe bounds")
    counts=Counter()
    previous=None
    ages=[]; latencies=[]; update_gaps=[]
    with requests.Session() as session:
        for i in range(samples):
            row=probe(session,previous)
            counts[row["status"]]+=1
            if row["status"]=="fresh_provider_update":
                if previous:
                    update_gaps.append((datetime.fromisoformat(row["provider_at"])-datetime.fromisoformat(previous["provider_at"])).total_seconds())
                previous=row
                ages.append(row["provider_age_seconds"])
                latencies.append(row["latency_seconds"])
            print(json.dumps(row),flush=True)
            if row["status"] in ("http_429","http_401","http_403"): break
            if i+1<samples: time.sleep(interval)
    return dict(version=VERSION, counts=dict(counts), unique_fresh_updates=len(ages),
                max_provider_age_seconds=max(ages,default=None),
                max_latency_seconds=max(latencies,default=None),
                observed_update_gaps_seconds=update_gaps,
                session_status="unverified", settlement_compatibility="unverified",
                research_only=True, orders_enabled=False, model_eligible=False)

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--samples",type=int,default=5)
    p.add_argument("--interval",type=float,default=30)
    a=p.parse_args()
    print(json.dumps(run(a.samples,a.interval)))
