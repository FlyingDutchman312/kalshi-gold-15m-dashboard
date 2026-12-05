"""Research-only scheduler. No trading or Gold forecast inputs."""
import logging
import os
import threading
import time
import requests

LOG = logging.getLogger(__name__)
URL = "https://research-command-center.onrender.com/api/collect-health"
INTERVAL = 300
_lock = threading.Lock()
_thread = None

def collect_once(token, client=requests):
    if not isinstance(token, str) or len(token) < 32 or any(c.isspace() for c in token):
        return False
    if not _lock.acquire(blocking=False):
        return False
    try:
        with client.post(URL, headers={"Authorization": "Bearer " + token,
                        "Accept": "application/json"}, timeout=(5, 35),
                         allow_redirects=False, stream=True) as response:
            ok = response.status_code == 204
            LOG.info("RCC_HEALTH_COLLECTION status=%s", "acknowledged" if ok else "rejected")
            return ok
    except Exception as exc:
        LOG.warning("RCC_HEALTH_COLLECTION_FAILED category=%s", type(exc).__name__)
        return False
    finally:
        _lock.release()

def run(token, stop):
    while not stop.is_set():
        started = time.monotonic()
        collect_once(token)
        stop.wait(max(0, INTERVAL - (time.monotonic() - started)))

_start_lock = threading.Lock()
def start_health_collection():
    global _thread
    if os.getenv("RCC_COLLECT_ENABLED", "false").lower() != "true":
        return None
    token = os.getenv("RCC_COLLECT_TOKEN", "")
    if len(token) < 32 or any(c.isspace() for c in token):
        LOG.warning("RCC_HEALTH_COLLECTION_INVALID_CONFIG")
        return None
    with _start_lock:
        if _thread is not None and _thread.is_alive():
            return _thread
        stop = threading.Event()
        _thread = threading.Thread(target=run, args=(token, stop),
                                   name="rcc-health-collector", daemon=True)
        _thread.start()
        return _thread
