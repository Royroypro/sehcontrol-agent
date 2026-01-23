# ============================================================
# policy_cache.py
# Responsabilidad: Cache local de POLICY respetando ttl_seconds
#
# Puntos clave (SPEC):
# 1) Guardar policy + ttl_seconds
# 2) No inventar estados: si no hay conexión, usar cache SOLO si aún está en TTL
# 3) Compatibilidad: soportar formatos antiguos (policy guardada "plana")
# 4) Metadatos: fetched_at / expires_at / fingerprint / server_time
# ============================================================

from __future__ import annotations

import time
from typing import Any, Dict

from state import read_json, write_json, POLICY_FILE


# ============================================================
# 1) Guardar cache
# ============================================================

def save_policy_cache(policy: Dict[str, Any]) -> None:
    """
    Guarda el policy en POLICY_FILE con TTL.

    - Usa ttl_seconds del backend.
    - Si ttl_seconds viene inválido o 0, usa un mínimo defensivo (5 min).
    """
    if not isinstance(policy, dict):
        return

    ttl = int(policy.get("ttl_seconds") or 0)

    # TTL defensivo mínimo (tolerancia, no inventa estados)
    if ttl <= 0:
        ttl = 300  # 5 min

    now = time.time()

    cache: Dict[str, Any] = {
        "policy": policy,
        "ttl_seconds": ttl,
        "fetched_at_ts": now,
        "expires_at_ts": now + ttl,
        "server_time": policy.get("server_time"),
        "policy_fingerprint": policy.get("policy_fingerprint"),
    }

    write_json(POLICY_FILE, cache)


# ============================================================
# 2) Cargar cache (con compatibilidad)
# ============================================================

def load_policy_cache() -> Dict[str, Any]:
    """
    Retorna dict cache:
      {
        "policy": {...},
        "ttl_seconds": int,
        "fetched_at_ts": float,
        "expires_at_ts": float,
        ...
      }

    Compat:
    - Si el archivo viejo guardaba la policy directo (sin wrapper),
      la envuelve en el formato nuevo.
    """
    data = read_json(POLICY_FILE)
    if not isinstance(data, dict) or not data:
        return {}

    # Formato nuevo
    if "policy" in data and isinstance(data.get("policy"), dict):
        return data

    # Compat: formato antiguo guardaba policy directa
    # Detectores típicos
    if "policy_version" in data or "actions" in data or "config" in data or "sehcontrol_config" in data:
        ttl = int(data.get("ttl_seconds") or 300)
        now = time.time()
        return {
            "policy": data,
            "ttl_seconds": ttl,
            "fetched_at_ts": now,
            "expires_at_ts": now + ttl,
            "server_time": data.get("server_time"),
            "policy_fingerprint": data.get("policy_fingerprint"),
        }

    return {}


# ============================================================
# 3) Validación TTL
# ============================================================

def cache_is_valid(cache: Dict[str, Any]) -> bool:
    """
    Cache válido SOLO si:
    - expires_at_ts existe y no ha expirado.
    """
    try:
        exp = float(cache.get("expires_at_ts") or 0.0)
        if exp <= 0:
            return False
        return time.time() <= exp
    except Exception:
        return False
