# ============================================================
# api_client.py  (simple, estable, Punto 6)
# Responsabilidad:
# - PAIR: HMAC
# - POLICY/HEARTBEAT: Bearer (+ query device_uid)
# - Errores estructurados (ApiError) para decisiones estables
# ============================================================

from __future__ import annotations

# ============================================================
# 0) Imports
# ============================================================
import hashlib
import hmac
import json
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urljoin

import requests

# ============================================================
# 1) Error estructurado (CLAVE para Punto 6)
# ============================================================
@dataclass
class ApiError(RuntimeError):
    op: str
    status: int
    reason: Optional[str] = None
    body_text: str = ""
    body_json: Optional[dict] = None

    def __str__(self) -> str:
        msg = f"{self.op} failed {self.status}"
        if self.reason:
            msg += f" reason={self.reason}"
        if self.body_text:
            msg += f": {self.body_text}"
        return msg


def _try_json(txt: str) -> Optional[dict]:
    try:
        obj = json.loads(txt)
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _raise_api_error(op: str, r: requests.Response) -> None:
    txt = r.text or ""
    body = _try_json(txt)
    reason = None
    if isinstance(body, dict):
        reason = body.get("reason") or body.get("error") or body.get("code")
    raise ApiError(op=op, status=r.status_code, reason=reason, body_text=txt, body_json=body)

# ============================================================
# 2) Helpers URL + HMAC + JSON canónico
# ============================================================
def _url(base_url: str, path: str) -> str:
    base = base_url.rstrip("/") + "/"
    return urljoin(base, path.lstrip("/"))


def hmac_sign_hex(raw: bytes, secret: str) -> str:
    return hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()


def _stable_json_bytes(payload: dict) -> bytes:
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

# ============================================================
# 3) Endpoints
# ============================================================
def post_pair(base_url: str, payload: dict, hmac_secret: str, timeout_s: int = 25) -> dict:
    """
    POST /client/pair
    - Requiere HMAC (porque aún no hay token)
    """
    raw = _stable_json_bytes(payload)
    sign = hmac_sign_hex(raw, hmac_secret)

    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "X-SEH-SIGN": sign,
    }
    r = requests.post(_url(base_url, "/client/pair"), data=raw, headers=headers, timeout=timeout_s)

    if r.status_code >= 400:
        _raise_api_error("PAIR", r)

    try:
        return r.json()
    except Exception:
        raise ApiError("PAIR", r.status_code, reason="invalid_json", body_text=r.text or "")


def get_policy(base_url: str, token: str, device_uid: str, timeout_s: int = 25) -> dict:
    """
    GET /client/policy?device_uid=...
    - Bearer token obligatorio
    """
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {token}",
    }
    r = requests.get(
        _url(base_url, "/client/policy"),
        params={"device_uid": device_uid},
        headers=headers,
        timeout=timeout_s,
    )

    if r.status_code >= 400:
        _raise_api_error("POLICY", r)

    try:
        return r.json()
    except Exception:
        raise ApiError("POLICY", r.status_code, reason="invalid_json", body_text=r.text or "")


def post_heartbeat(base_url: str, token: str, payload: dict, timeout_s: int = 25) -> dict:
    """
    POST /client/heartbeat
    - Bearer token obligatorio
    - Respuesta JSON o vacía (se acepta)
    """
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
    }
    r = requests.post(_url(base_url, "/client/heartbeat"), json=payload, headers=headers, timeout=timeout_s)

    if r.status_code >= 400:
        _raise_api_error("HEARTBEAT", r)

    try:
        return r.json()
    except Exception:
        return {"_status": r.status_code, "_raw": r.text}

