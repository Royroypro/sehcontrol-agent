# ============================================================
# api.py
# Responsabilidad: HTTP cliente (PAIR / POLICY / HEARTBEAT)
# - JSON canónico
# - HMAC opcional
# - Bearer opcional
# - Errores estructurados (ApiError)
# ============================================================

from __future__ import annotations

# ============================================================
# 0) Imports
# ============================================================
import hashlib
import hmac
import json
from dataclasses import dataclass
from typing import Any, Dict, Optional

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
    raise ApiError(
        op=op,
        status=r.status_code,
        reason=reason,
        body_text=txt,
        body_json=body,
    )

# ============================================================
# 2) JSON canónico + HMAC
# ============================================================
def _stable_json_bytes(payload: Dict[str, Any]) -> bytes:
    return json.dumps(
        payload,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def _hmac_sha256_hex(secret: str, body_bytes: bytes) -> str:
    return hmac.new(
        secret.encode("utf-8"),
        body_bytes,
        hashlib.sha256,
    ).hexdigest()

# ============================================================
# 3) Headers
# ============================================================
def _make_headers(
    *,
    token: Optional[str],
    hmac_secret: Optional[str],
    body_raw: Optional[bytes],
    json_content: bool,
) -> Dict[str, str]:
    headers: Dict[str, str] = {
        "Accept": "application/json",
        "User-Agent": "seh-agent/0.7",
    }

    if json_content:
        headers["Content-Type"] = "application/json"

    if hmac_secret:
        headers["X-SEH-SIGN"] = _hmac_sha256_hex(hmac_secret, body_raw or b"")

    if token:
        headers["Authorization"] = f"Bearer {token}"

    return headers

# ============================================================
# 4) Endpoints
# ============================================================
def get_policy(
    base_url: str,
    *,
    token: str,
    device_uid: str,
    hmac_secret: Optional[str] = None,
    timeout: int = 15,
) -> Dict[str, Any]:
    """
    GET /client/policy?device_uid=...
    - Bearer token obligatorio
    - HMAC legacy opcional
    """
    url = f"{base_url.rstrip('/')}/client/policy"

    headers = _make_headers(
        token=token,
        hmac_secret=hmac_secret,
        body_raw=b"",
        json_content=False,
    )

    r = requests.get(url, headers=headers, params={"device_uid": device_uid}, timeout=timeout)

    if r.status_code >= 400:
        _raise_api_error("POLICY", r)

    try:
        return r.json()
    except Exception:
        raise ApiError("POLICY", r.status_code, reason="invalid_json", body_text=r.text)


def post_pair(
    base_url: str,
    payload: Dict[str, Any],
    *,
    hmac_secret: str,
    timeout: int = 15,
) -> Dict[str, Any]:
    """
    POST /client/pair
    - HMAC obligatorio
    - NO Bearer
    """
    url = f"{base_url.rstrip('/')}/client/pair"

    body_raw = _stable_json_bytes(payload)

    headers = _make_headers(
        token=None,
        hmac_secret=hmac_secret,
        body_raw=body_raw,
        json_content=True,
    )

    r = requests.post(url, headers=headers, data=body_raw, timeout=timeout)

    if r.status_code >= 400:
        _raise_api_error("PAIR", r)

    try:
        return r.json()
    except Exception:
        raise ApiError("PAIR", r.status_code, reason="invalid_json", body_text=r.text)


def post_heartbeat(
    base_url: str,
    payload: Dict[str, Any],
    *,
    token: str,
    hmac_secret: Optional[str] = None,
    timeout: int = 15,
) -> Dict[str, Any]:
    """
    POST /client/heartbeat
    - Bearer obligatorio
    - HMAC opcional
    """
    url = f"{base_url.rstrip('/')}/client/heartbeat"

    body_raw = _stable_json_bytes(payload)

    headers = _make_headers(
        token=token,
        hmac_secret=hmac_secret,
        body_raw=body_raw,
        json_content=True,
    )

    r = requests.post(url, headers=headers, data=body_raw, timeout=timeout)

    if r.status_code >= 400:
        _raise_api_error("HEARTBEAT", r)

    # heartbeat puede responder vacío
    try:
        return r.json()
    except Exception:
        return {"_status": r.status_code, "_raw": r.text}
