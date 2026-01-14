# policy_cache.py
from __future__ import annotations
import time
from typing import Any

from state import read_json, write_json, POLICY_FILE

def save_policy_cache(policy: dict) -> None:
    ttl = int(policy.get("ttl_seconds") or 0)

    # TTL defensivo mínimo (tolerancia, no inventa estados)
    if ttl <= 0:
        ttl = 300  # 5 min

    now = time.time()

    cache = {
        "policy": policy,
        "ttl_seconds": ttl,
        "fetched_at_ts": now,
        "expires_at_ts": now + ttl,
        "server_time": policy.get("server_time"),
        "policy_fingerprint": policy.get("policy_fingerprint"),
    }

    write_json(POLICY_FILE, cache)




    now = time.time()
    cache = {
        "policy": policy,
        "ttl_seconds": ttl,
        "fetched_at_ts": now,
        "expires_at_ts": (now + ttl) if ttl > 0 else 0.0,
        "server_time": policy.get("server_time"),
        "policy_fingerprint": policy.get("policy_fingerprint"),
    }
    write_json(POLICY_FILE, cache)


def load_policy_cache() -> dict[str, Any]:
    data = read_json(POLICY_FILE)
    if not isinstance(data, dict):
        return {}

    # Compat: versiones antiguas que guardaban policy directo
    if "policy" not in data and ("policy_version" in data or "actions" in data):
        now = time.time()
        ttl = int(data.get("ttl_seconds") or 300)
        return {
            "policy": data,
            "ttl_seconds": ttl,
            "fetched_at_ts": now,
            "expires_at_ts": now + ttl,
        }

    return data




def cache_is_valid(cache: dict) -> bool:
    try:
        exp = float(cache.get("expires_at_ts") or 0.0)
        if exp <= 0:
            return False
        return time.time() <= exp
    except Exception:
        return False

