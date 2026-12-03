"""Opt-in provider evidence collection in the existing worker; no forecast inputs."""
import json
import logging
import os
from threading import Thread
from urllib.parse import urlparse
from uuid import uuid4
import requests
from gold_core import headers
from gold_provider_collect import collect

LOG=logging.getLogger(__name__)
TABLE="gold_provider_evidence_v12a"

def valid_destination(url):
    u=urlparse(url)
    return u.scheme=="https" and bool(u.hostname) and u.hostname.endswith(".supabase.co") and not any((u.username,u.password,u.port,u.query,u.fragment)) and u.path in ("","/")

def run_collection(config, collector=collect, client=requests):
    url,key=config
    if not valid_destination(url) or not key:
        raise ValueError("Invalid provider evidence destination")
    run_id=str(uuid4())
    ack=0
    failures=0
    consecutive=0
    def emit(line):
        nonlocal ack,failures,consecutive
        row=json.loads(line)
        data=dict(run_id=run_id,sequence=row["sequence"],sampled_at=row["sampled_at"],evidence=row)
        try:
            response=client.post(url.rstrip("/")+"/rest/v1/"+TABLE,json=data,
                headers=headers(key,"return=minimal"),timeout=(3,5),allow_redirects=False)
            if not 200<=response.status_code<300:
                raise RuntimeError("write_rejected")
            ack+=1
            consecutive=0
            LOG.info("GOLD_PROVIDER_SAMPLE_ACK run=%s sequence=%s status=%s",run_id,row["sequence"],row["status"])
        except Exception as exc:
            failures+=1
            consecutive+=1
            LOG.warning("GOLD_PROVIDER_SAMPLE_WRITE_FAILED run=%s sequence=%s category=%s",run_id,row["sequence"],type(exc).__name__)
            if consecutive>=3: raise RuntimeError("evidence_storage_unavailable") from None
    try:
        result=collector(duration=86400,interval=30,emit=emit)
        LOG.info("GOLD_PROVIDER_COLLECTION_END run=%s status=%s ack=%s failures=%s",run_id,result["status"],ack,failures)
    except Exception as exc:
        LOG.warning("GOLD_PROVIDER_COLLECTION_STOP run=%s category=%s ack=%s failures=%s",run_id,type(exc).__name__,ack,failures)
        result={"status":"collection_failed"}
    return dict(result,run_id=run_id,acknowledged=ack,write_failures=failures)

def start_collection(config):
    if os.getenv("GOLD_PROVIDER_COLLECT_ENABLED","false").lower()!="true":
        return None
    if not valid_destination(config[0]) or not config[1]:
        LOG.warning("GOLD_PROVIDER_COLLECTION_INVALID_CONFIG")
        return None
    thread=Thread(target=run_collection,args=(config,),name="gold-provider-diagnostics",daemon=True)
    thread.start()
    return thread
