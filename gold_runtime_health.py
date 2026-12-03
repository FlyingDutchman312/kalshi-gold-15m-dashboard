"""Observation telemetry only. No orders, trading permissions or prediction changes."""
import os, re, time, logging
from datetime import datetime, timezone
from threading import Thread, Lock
from queue import Queue, Full
from urllib.parse import urlparse
import requests
from gold_core import headers
LOG = logging.getLogger(__name__)
def utc_now():
    return datetime.now(timezone.utc).isoformat()
class Health:
    def __init__(self, config):
        self.url,self.key=config
        self.enabled=os.getenv("GOLD_RUNTIME_HEALTH_ENABLED","false").lower()=="true"
        if self.enabled:
            u=urlparse(self.url)
            if u.scheme!="https" or not u.hostname or not u.hostname.endswith(".supabase.co") or u.username or u.password or u.port or u.path not in ("","/") or u.query or u.fragment:
                raise ValueError("Invalid Gold health database destination")
        self.lock=Lock()
        self.queue=Queue(maxsize=1)
        self.last=float('-inf')
        self.started=utc_now()
        self.data=dict(discovery_state="unknown",last_discovery_at=None,last_open_market_at=None,
            last_quote_at=None,last_prediction_request_at=None,last_settlement_cycle_at=None,
            discovery_errors=0,quote_reads=0,prediction_requests=0,settlement_checked=0,
            settlement_resolved=0,settlement_cycles=0,prediction_errors=0,settlement_errors=0,
            last_error_stage=None,last_error_category=None,last_failure_at=None,last_failure_stage=None,last_failure_category=None,provider_rate_limited=0,provider_deferred=0,provider_cooldown_remaining_seconds=0)
        if self.enabled: Thread(target=self.publish,daemon=True,name="gold-health").start()
    def record(self, event, **kw):
        if not self.enabled:return
        with self.lock:
            d=self.data
            if event=="discovery":
                d.update(discovery_state="open_market" if kw["market"] else "no_open_market",last_discovery_at=utc_now())
                if kw["market"]:d["last_open_market_at"]=utc_now()
                if d["last_error_stage"]=="discovery":d.update(last_error_stage=None,last_error_category=None)
            elif event=="quote":
                d["quote_reads"]+=1
                d["last_quote_at"]=utc_now()
            elif event=="prediction":
                d["prediction_requests"]+=1
                d["last_prediction_request_at"]=utc_now()
                if d["last_error_stage"]=="prediction":d.update(last_error_stage=None,last_error_category=None)
            elif event=="settlement":
                d["settlement_cycles"]+=1
                d["settlement_checked"]+=kw["checked"]
                d["settlement_resolved"]+=kw["resolved"]
                d["last_settlement_cycle_at"]=utc_now()
                if not kw.get("partial",False) and d["last_error_stage"]=="settlement":d.update(last_error_stage=None,last_error_category=None)
            elif event=="provider":
                for k in ("rate_limited","deferred","cooldown_remaining_seconds"):
                    d["provider_"+k]=kw[k]
            elif event=="error":
                stage=kw["stage"]
                if stage in ("discovery","prediction","settlement"):
                    d[stage+"_errors"]+=1
                    if stage=="discovery":d["discovery_state"]="provider_error"
                d.update(last_error_stage=stage,last_error_category=kw["category"],last_failure_at=utc_now(),last_failure_stage=stage,last_failure_category=kw["category"])
    def submit(self):
        if not self.enabled or time.monotonic()-self.last<60:return
        revision=os.getenv("RAILWAY_GIT_COMMIT_SHA","")
        with self.lock:
            row=dict(component="gold-observation",observed_at=utc_now(),
                revision=revision if re.fullmatch(r"[0-9a-fA-F]{40,64}",revision) else None,
                started_at=self.started,evidence=dict(self.data),
                safety=dict(orders_enabled=False,real_money_enabled=False),
                scope="Kalshi contract quote reception and single-source official settlement; no spot price or broker permission verification")
        try:self.queue.put_nowait(row);self.last=time.monotonic()
        except Full:pass
    def publish(self):
        while True:
            row=self.queue.get()
            try:
                r=requests.post(self.url+"/rest/v1/gold_runtime_health",
                    params={"on_conflict":"component"},json=row,
                    headers=headers(self.key,"resolution=merge-duplicates,return=minimal"),
                    timeout=5,allow_redirects=False)
                if not 200<=r.status_code<300:LOG.warning("GOLD_HEALTH_WRITE_FAILED HTTP %s",r.status_code)
            except Exception as exc:LOG.warning("GOLD_HEALTH_WRITE_FAILED type=%s",type(exc).__name__)
            finally:self.queue.task_done()
