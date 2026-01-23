# ============================================================
# api.py
# Responsabilidad: HTTP cliente (PAIR / POLICY / HEARTBEAT)
# - JSON canónico (exacto para HMAC)
# - HMAC para PAIR (obligatorio)
# - Bearer para POLICY/HEARTBEAT (obligatorio)
# - HMAC opcional para POLICY/HEARTBEAT SOLO si backend lo exige
# - Errores estructurados (ApiError)
# ============================================================

from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass
from typing import Any, Dict, Optional

import requests


# ============================================================
# 1) Error estructurado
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
        return (
            body.get("reason")
            or body.get("code")
            or body.get("error")
            or body.get("message")
        )
    # fallback: intenta detectar palabras típicas
    lower = (txt or "").lower()
    if "bad_signature" in lower:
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
# 2) JSON canónico + HMAC
# ============================================================

def stable_json_bytes(payload: Dict[str, Any]) -> bytes:
    """
    JSON canónico para firmar:
    - separadores compactos
    - ensure_ascii=False (unicode real)
    Importante: usamos data=raw al enviar, para que el backend reciba EXACTAMENTE lo firmado.
    """
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def hmac_sha256_hex(secret: str, body_bytes: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), body_bytes, hashlib.sha256).hexdigest()


# ============================================================
# 3) Headers
# ============================================================

DEFAULT_UA = "seh-agent/1.0"

def make_headers(
    *,
    token: Optional[str],
    hmac_secret: Optional[str],
    body_raw: Optional[bytes],
    json_content: bool,
    user_agent: str = DEFAULT_UA,
    hmac_header_name: str = "X-SEH-SIGN",
) -> Dict[str, str]:
    headers: Dict[str, str] = {
        "Accept": "application/json",
        "User-Agent": user_agent,
    }

    if json_content:
        headers["Content-Type"] = "application/json"

    # HMAC: SOLO si se solicita explícitamente (PAIR siempre lo usa)
    if hmac_secret:
        headers[hmac_header_name] = hmac_sha256_hex(hmac_secret, body_raw or b"")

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
    timeout: int = 25,
    # "firma si aplica": por defecto False porque el SPEC no define estrategia para GET
    sign: bool = False,
    hmac_secret: Optional[str] = None,
    user_agent: str = DEFAULT_UA,
) -> Dict[str, Any]:
    """
    GET /client/policy?device_uid=...
    - Authorization: Bearer <token>
    - HMAC opcional SOLO si backend lo requiere (sign=True + hmac_secret)
    """
    url = f"{base_url.rstrip('/')}/client/policy"

    # Para GET, si algún día el backend exige firma, tiene que definir estrategia.
    # Aquí, por defecto NO firmamos GET porque firmar b"" rara vez coincide con backend.
    headers = make_headers(
        token=token,
        hmac_secret=(hmac_secret if sign else None),
        body_raw=None,
        json_content=False,
        user_agent=user_agent,
    )

    try:
        r = requests.get(url, headers=headers, params={"device_uid": device_uid}, timeout=timeout)
    except Exception as e:
        _raise_net_error("POLICY", e)

    if r.status_code >= 400:
        _raise_api_error("POLICY", r)

    try:
        obj = r.json()
        if not isinstance(obj, dict):
            raise ApiError("POLICY", r.status_code, reason="invalid_json", body_text=r.text or "")
        return obj
    except ApiError:
        raise
    except Exception:
        raise ApiError("POLICY", r.status_code, reason="invalid_json", body_text=r.text or "")


def post_pair(
    base_url: str,
    payload: Dict[str, Any],
    *,
    hmac_secret: str,
    timeout: int = 25,
    user_agent: str = DEFAULT_UA,
    hmac_header_name: str = "X-SEH-SIGN",
) -> Dict[str, Any]:
    """
    POST /client/pair
    - HMAC obligatorio (según SPEC)
    - NO Bearer
    """
    if not (hmac_secret or "").strip():
        raise ApiError("PAIR", 0, reason="missing_hmac_secret", body_text="hmac_secret vacío")

    url = f"{base_url.rstrip('/')}/client/pair"

    body_raw = stable_json_bytes(payload)

    headers = make_headers(
        token=None,
        hmac_secret=hmac_secret,
        body_raw=body_raw,
        json_content=True,
        user_agent=user_agent,
        hmac_header_name=hmac_header_name,
    )

    try:
        r = requests.post(url, headers=headers, data=body_raw, timeout=timeout)
    except Exception as e:
        _raise_net_error("PAIR", e)

    if r.status_code >= 400:
        _raise_api_error("PAIR", r)

    try:
        obj = r.json()
        if not isinstance(obj, dict):
            raise ApiError("PAIR", r.status_code, reason="invalid_json", body_text=r.text or "")
        return obj
    except ApiError:
        raise
    except Exception:
        raise ApiError("PAIR", r.status_code, reason="invalid_json", body_text=r.text or "")


def post_heartbeat(
    base_url: str,
    payload: Dict[str, Any],
    *,
    token: str,
    timeout: int = 25,
    # "firma si aplica": por defecto False
    sign: bool = False,
    hmac_secret: Optional[str] = None,
    user_agent: str = DEFAULT_UA,
    hmac_header_name: str = "X-SEH-SIGN",
) -> Dict[str, Any]:
    """
    POST /client/heartbeat
    - Authorization: Bearer <token>
    - HMAC opcional si backend lo requiere (sign=True + hmac_secret)
    """
    url = f"{base_url.rstrip('/')}/client/heartbeat"

    body_raw = stable_json_bytes(payload)

    headers = make_headers(
        token=token,
        hmac_secret=(hmac_secret if sign else None),
        body_raw=(body_raw if sign else None),
        json_content=True,
        user_agent=user_agent,
        hmac_header_name=hmac_header_name,
    )

    try:
        r = requests.post(url, headers=headers, data=body_raw, timeout=timeout)
    except Exception as e:
        _raise_net_error("HEARTBEAT", e)

    if r.status_code >= 400:
        _raise_api_error("HEARTBEAT", r)

    # heartbeat puede responder vacío
    try:
        obj = r.json()
        return obj if isinstance(obj, dict) else {"_status": r.status_code, "_raw": r.text}
    except Exception:
        return {"_status": r.status_code, "_raw": r.text}
