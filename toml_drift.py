# ============================================================
# toml_drift.py
# Responsabilidad:
# - Detectar drift (TOML ≠ config esperada)
# - Calcular fingerprint de config efectiva (para aplicar cuando cambia)
# - Seleccionar config según SPEC (config / legacy sehcontrol_config)
# ============================================================

from __future__ import annotations

import json
import hashlib
import time
from pathlib import Path
from typing import Any, Dict


# ============================================================
# 1) Utilidades (json estable + hash)
# ============================================================

def stable_json(obj: Any) -> str:
    """
    JSON determinista para fingerprints.
    - sort_keys=True
    - separators compactos
    - ensure_ascii=False para conservar unicode
    """
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_text(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


# ============================================================
# 2) Selección de config según SPEC (nuevo + legacy)
# ============================================================

def pick_config_from_policy(policy: dict) -> Dict[str, Any]:
    """
    SPEC:
      - Preferir policy.config
      - Si no existe, usar policy.sehcontrol_config (legacy)
    """
    if not isinstance(policy, dict):
        return {}

    cfg = policy.get("config")
    if isinstance(cfg, dict) and cfg:
        return cfg

    legacy = policy.get("sehcontrol_config")
    if isinstance(legacy, dict) and legacy:
        return legacy

    return {}


# ============================================================
# 3) Fingerprint de policy/config (para aplicar solo si cambia)
# ============================================================

def config_fingerprint(policy: dict) -> str:
    """
    Fingerprint estable para decidir si re-aplicar.
    Preferencia:
      1) policy_fingerprint (viene del backend)
      2) sha256(stable_json(config efectiva))
    """
    if isinstance(policy, dict):
        fp = policy.get("policy_fingerprint")
        if isinstance(fp, str) and fp.strip():
            return fp.strip()

    cfg = pick_config_from_policy(policy if isinstance(policy, dict) else {})
    return sha256_text(stable_json(cfg))


# ============================================================
# 4) Parser mínimo de TOML (solo top-level y [options])
# ============================================================

def _strip_inline_comment(s: str) -> str:
    """
    Quita comentarios inline (# o ;) sin romper strings simples.
    NO es parser TOML completo; suficiente para comparación simple.
    """
    out: list[str] = []
    in_quote: str | None = None
    i = 0
    while i < len(s):
        ch = s[i]

        if ch in ("'", '"'):
            if in_quote is None:
                in_quote = ch
            elif in_quote == ch:
                in_quote = None
            out.append(ch)
            i += 1
            continue

        if in_quote is None and ch in ("#", ";"):
            break  # comentario inline real
        out.append(ch)
        i += 1

    return "".join(out).strip()


def _unquote(v: str) -> str:
    v = v.strip()
    if len(v) >= 2 and ((v[0] == v[-1] == '"') or (v[0] == v[-1] == "'")):
        return v[1:-1]
    return v


def parse_toml_minimal(path: str) -> dict:
    """
    Parseo mínimo (no TOML completo):
    - top-level: k = v antes de cualquier sección
    - options: dentro de [options]
    Ignora otras secciones.
    """
    result: dict[str, dict[str, str]] = {"top": {}, "options": {}}

    if not path:
        return result

    p = Path(path)
    if not p.exists():
        return result

    try:
        text = p.read_text(encoding="utf-8-sig", errors="replace")
    except Exception:
        return result

    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")

    section = "top"
    for raw in lines:
        s = raw.strip()
        if not s or s.startswith("#") or s.startswith(";"):
            continue

        # Sección
        if s.startswith("[") and s.endswith("]"):
            sec = s[1:-1].strip().lower()
            section = "options" if sec == "options" else "other"
            continue

        if section not in ("top", "options"):
            continue

        s2 = _strip_inline_comment(s)
        if "=" not in s2:
            continue

        k, v = s2.split("=", 1)
        k = k.strip()
        v = _unquote(v.strip())

        if k:
            result[section][k] = v

    return result


# ============================================================
# 5) Construir "expected" desde cfg (API → TOML)
# ============================================================

def expected_from_policy(cfg: dict) -> dict:
    """
    Traduce cfg (API) a pares esperados en TOML.

    top:
      - rendezvous_server (desde custom-rendezvous-server completo dominio:puerto)
      - unlock_pin

    options:
      - custom-rendezvous-server (solo host, sin puerto)
      - relay-server
      - key
    """
    if not isinstance(cfg, dict):
        return {"top": {}, "options": {}}

    crs = str(cfg.get("custom-rendezvous-server") or "").strip()
    relay = str(cfg.get("relay-server") or "").strip()
    key_val = str(cfg.get("key") or "").strip()
    unlock_pin = str(cfg.get("unlock_pin") or "").strip()

    exp: dict[str, dict[str, str]] = {"top": {}, "options": {}}

    if crs:
        exp["top"]["rendezvous_server"] = crs
        host = crs.split(":", 1)[0].strip()
        if host:
            exp["options"]["custom-rendezvous-server"] = host

    if unlock_pin:
        exp["top"]["unlock_pin"] = unlock_pin

    if key_val:
        exp["options"]["key"] = key_val

    if relay:
        exp["options"]["relay-server"] = relay

    return exp


# ============================================================
# 6) Comparación TOML vs expected
# ============================================================

def toml_matches_policy(toml_dict: dict, expected: dict) -> bool:
    """
    Retorna True si TODOS los valores esperados están presentes e iguales.
    (No valida keys extra del TOML.)
    """
    for scope in ("top", "options"):
        exp_scope = expected.get(scope) or {}
        cur_scope = toml_dict.get(scope) or {}

        if not isinstance(exp_scope, dict) or not isinstance(cur_scope, dict):
            return False

        for k, v in exp_scope.items():
            cur = cur_scope.get(k, "")
            if str(cur).strip() != str(v).strip():
                return False

    return True


# ============================================================
# 7) Drift confirmado (anti falsos positivos)
# ============================================================

def drift_confirmed(toml_path: str, expected: dict, confirm_delay_s: float = 1.0) -> bool:
    """
    Confirmamos drift con 2 lecturas para evitar falsos positivos
    cuando Sehcontrol reescribe TOML mientras lo leemos.
    """
    a = parse_toml_minimal(toml_path)
    if toml_matches_policy(a, expected):
        return False

    time.sleep(confirm_delay_s)

    b = parse_toml_minimal(toml_path)
    return not toml_matches_policy(b, expected)
