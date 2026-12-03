"""Optional bounded 24-hour diagnostic collector; separate from prediction inputs."""
import argparse
from datetime import datetime, timezone
import json
import math
import time
import requests
from gold_provider_probe import probe

def collect(duration=86400, interval=30, emit=print, clock=time.monotonic, sleep=time.sleep, sampler=probe):
    if not math.isfinite(duration) or not 30<=duration<=86400 or not math.isfinite(interval) or not 30<=interval<=300:
        raise ValueError("invalid collection bounds")
    start=clock()
    previous=None
    count=0
    with requests.Session() as session:
        while clock()-start<duration:
            row=sampler(session,previous)
            count+=1
            if row.get("status")=="fresh_provider_update":
                previous=row
            row=dict(row,sequence=count,collector_version="gold_provider_24h_v12a",
                     sampled_at=datetime.now(timezone.utc).isoformat(),
                     elapsed_seconds=round(clock()-start,3),
                     model_eligible=False,research_only=True,orders_enabled=False)
            emit(json.dumps(row))
            if row.get("status") in ("http_401","http_403","http_429"):
                return {"status":"provider_stop","samples":count}
            remaining=duration-(clock()-start)
            if remaining>0: sleep(min(interval,remaining))
    return {"status":"duration_completed","samples":count}

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--duration",type=float,default=86400)
    parser.add_argument("--interval",type=float,default=30)
    args=parser.parse_args()
    print(json.dumps(collect(args.duration,args.interval,emit=lambda line:print(line,flush=True))))
