# ============================================================
# api_client.py  (simple, estable, SPEC Sehuacho-v2 / API v2)
# Responsabilidad:
# - PAIR: HMAC obligatorio (firma sobre el BODY EXACTO enviado)
# - POLICY: Bearer obligatorio
# - HEARTBEAT: Bearer obligatorio (HMAC opcional si backend lo pide luego)
# - Errores estructurados (ApiError)
# ============================================================

from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass
from typing import Any, Optional
from urllib.parse import urljoin

import requests

from logger import log


# ============================================================
# Error estructurado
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


def _extract_reason(body: Optional[dict], txt: str) -> Optional[str]:
    if isinstance(body, dict):
        return body.get("reason") or body.get("code") or body.get("error") or body.get("message")
    low = (txt or "").lower()
    if "bad_signature" in low:
        return "bad_signature"
    return None


def _raise_api_error(op: str, r: requests.Response) -> None:
    txt = r.text or ""
    body = _try_json(txt)
    reason = _extract_reason(body, txt)
    raise ApiError(op=op, status=r.status_code, reason=reason, body_text=txt, body_json=body)


def _raise_net_error(op: str, e: Exception) -> None:
    raise ApiError(op=op, status=0, reason="network_error", body_text=repr(e), body_json=None)


# ============================================================
# Helpers URL + JSON canónico + HMAC
# ============================================================

def _url(base_url: str, path: str) -> str:
    base = (base_url or "").rstrip("/") + "/"
    return urljoin(base, path.lstrip("/"))


def _stable_json_u0_s0_bytes(payload: dict[str, Any]) -> bytes:
    """
    JSON canónico recomendado (json_u0_s0):
    - ensure_ascii=False (unicode real)
    - sort_keys=False
    - separators compactos sin espacios
    """
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False, sort_keys=False).encode("utf-8")


def _hmac_sha256_hex(secret: str, raw: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()


# ============================================================
# Endpoints
# ============================================================

def post_pair(base_url: str, payload: dict[str, Any], hmac_secret: str, timeout_s: int = 25) -> dict[str, Any]:
    """
    POST /client/pair
    - HMAC obligatorio (SPEC)
    - Header: X-SEH-SIGN (SPEC)
    - Firma sobre el BODY EXACTO (raw bytes) y se envía EXACTAMENTE ese raw con data=raw
    """
    sec = (hmac_secret or "").strip().strip('"').strip("'")
    if not sec:
        raise ApiError("PAIR", 0, reason="missing_hmac_secret", body_text="hmac_secret vacío")

    endpoint = _url(base_url, "/client/pair")
    raw = _stable_json_u0_s0_bytes(payload)
    sig = _hmac_sha256_hex(sec, raw)

    # debug seguro (no expone secret)
    sha12 = hashlib.sha256(raw).hexdigest()[:12]
    log(f"api_pair_prepare endpoint={endpoint!r} body_len={len(raw)} body_sha12={sha12} sig_len={len(sig)}")

    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json; charset=utf-8",
        "X-SEH-SIGN": sig,
    }

    try:
        r = requests.post(endpoint, data=raw, headers=headers, timeout=timeout_s)
    except Exception as e:
        _raise_net_error("PAIR", e)

    if r.status_code >= 400:
        _raise_api_error("PAIR", r)

    try:
        data = r.json()
    except Exception:
        raise ApiError("PAIR", r.status_code, reason="invalid_json", body_text=r.text or "")

    if not isinstance(data, dict):
        raise ApiError("PAIR", r.status_code, reason="invalid_response", body_text=r.text or "")

    return data


def get_policy(base_url: str, token: str, device_uid: str, timeout_s: int = 25) -> dict[str, Any]:
    """
    GET /client/policy?device_uid=...
    - Bearer obligatorio (SPEC)
    """
    endpoint = _url(base_url, "/client/policy")

    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {token}",
    }

    try:
        r = requests.get(endpoint, params={"device_uid": device_uid}, headers=headers, timeout=timeout_s)
    except Exception as e:
        _raise_net_error("POLICY", e)

    if r.status_code >= 400:
        _raise_api_error("POLICY", r)

    try:
        data = r.json()
    except Exception:
        raise ApiError("POLICY", r.status_code, reason="invalid_json", body_text=r.text or "")

    return data if isinstance(data, dict) else {}


def post_heartbeat(base_url: str, token: str, payload: dict[str, Any], timeout_s: int = 25) -> dict[str, Any]:
    """
    POST /client/heartbeat
    - Bearer obligatorio (SPEC)
    - HMAC: "si aplica" -> por ahora NO firmamos (cuando backend lo exija lo agregamos)
    """
    endpoint = _url(base_url, "/client/heartbeat")

    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json; charset=utf-8",
        "Authorization": f"Bearer {token}",
    }

    raw = _stable_json_u0_s0_bytes(payload)

    try:
        r = requests.post(endpoint, data=raw, headers=headers, timeout=timeout_s)
    except Exception as e:
        _raise_net_error("HEARTBEAT", e)

    if r.status_code >= 400:
        _raise_api_error("HEARTBEAT", r)

    # puede responder vacío
    try:
        data = r.json()
        return data if isinstance(data, dict) else {"_status": r.status_code, "_raw": r.text}
    except Exception:
        return {"_status": r.status_code, "_raw": r.text}
