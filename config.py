from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass


# ============================================================
# 1) SETTINGS (contrato interno del agente)
# ============================================================

@dataclass(frozen=True)
class Settings:
    base_url: str
    panel_url: str
    seh_exe: str
    seh_proc: str
    poll_s: int
    heartbeat_s: int
    enforce_s: int

    # runtime
    related_process_names: list[str]
    service_match_terms: list[str]

    # secrets/state (compatibilidad / info)
    secret_file: str
    programdata_dir: str


# ============================================================
# 2) Helpers
# ============================================================

def _programdata() -> str:
    # Windows real: ProgramData / PROGRAMDATA
    return (
        os.environ.get("ProgramData")
        or os.environ.get("PROGRAMDATA")
        or r"C:\ProgramData"
    )


def _clean_url(u: str) -> str:
    u = (u or "").strip()
    return u.rstrip("/") if u else u


def _int_env(name: str, default: int) -> int:
    try:
        v = str(os.environ.get(name, str(default))).strip()
        return int(v)
    except Exception:
        return default


def _default_seh_exe() -> str:
    """
    Prioriza Program Files (x86) si existe, porque tú a veces instalas ahí.
    Igual, SEH_EXE tiene prioridad.
    """
    pf = os.environ.get("ProgramFiles") or r"C:\Program Files"
    pfx86 = os.environ.get("ProgramFiles(x86)") or r"C:\Program Files (x86)"

    cand_x86 = str(Path(pfx86) / "Sehcontrol" / "sehcontrol.exe")
    cand_pf = str(Path(pf) / "Sehcontrol" / "sehcontrol.exe")

    if Path(cand_x86).is_file():
        return cand_x86
    if Path(cand_pf).is_file():
        return cand_pf

    # fallback por si aún no está instalado
    return cand_x86


def secret_file_path() -> str:
    # solo informativo/compat
    return str(Path(_programdata()) / "Sehcontrol" / "agent_secret.txt")


def load_agent_secret_file(secret_file: str) -> str | None:
    """
    (Compatibilidad) Lee secret desde archivo.
    OJO: por tu requerimiento, NO se usa en load_settings().
    """
    try:
        v = Path(secret_file).read_text(encoding="utf-8").strip().strip('"').strip("'")
        return v or None
    except FileNotFoundError:
        return None
    except Exception:
        return None


# ============================================================
# 3) load_settings (SOLO ENV)
# ============================================================

def load_settings() -> tuple[Settings, str | None, str | None]:
    """
    Retorna: (settings, hmac_secret, secret_source)

    ✅ CONFIGURADO PARA NO USAR ARCHIVO.
    secret_source: "env" | "fallback" | None
    """

    pd = _programdata()

    base_url = _clean_url(os.environ.get("SEH_BASE_URL", "https://sehcontrol.sehuacho.com/api/v2"))
    panel_url = _clean_url(os.environ.get("SEH_PANEL_URL", "https://sehcontrol.sehuacho.com/panel_cliente"))

    seh_exe = (os.environ.get("SEH_EXE") or "").strip() or _default_seh_exe()
    seh_proc = (os.environ.get("SEH_PROC") or "sehcontrol.exe").strip() or "sehcontrol.exe"

    poll_s = _int_env("SEH_POLL_SECONDS", 60)
    hb_s = _int_env("SEH_HEARTBEAT_SECONDS", 60)
    enforce_s = _int_env("SEH_ENFORCE_SECONDS", 60)  # 0 disables

    related_process_names = [
        "sehcontrol.exe",
        "sehcontrol-remote-desktop.exe",
        "sehcontrol_remote_desktop.exe",
        "sehcontrolrd.exe",
        "sehcontrol-ui.exe",
        "sehcontrol-service.exe",
        "sehcontrol_service.exe",
        "sehcontrol_server.exe",
    ]
    service_match_terms = ["sehcontrol"]

    # solo informativo/compatibilidad
    sfile = secret_file_path()

    # ========================================================
    # SECRET: SOLO ENV
    # ========================================================
    env_secret = (os.environ.get("SEH_AGENT_SECRET") or "").strip().strip('"').strip("'") or None

    # Por seguridad, deja el fallback hardcode controlable:
    # SEH_SECRET_FALLBACK=0 => deshabilita fallback
    allow_fallback = (os.environ.get("SEH_SECRET_FALLBACK", "1").strip() != "0")

    fallback_secret = "9f3c7a2d8b9e4f1a6c0d4b2e7a9c1f5d8e2a6c9b0f7d4e1a3b8c6d9e2f4a1"
    fallback_secret = fallback_secret.strip()

    if env_secret:
        hmac_secret = env_secret
        source = "env"
    elif allow_fallback and fallback_secret:
        hmac_secret = fallback_secret
        source = "fallback"
    else:
        hmac_secret = None
        source = None

    settings = Settings(
        base_url=base_url,
        panel_url=panel_url,
        seh_exe=seh_exe,
        seh_proc=seh_proc,
        poll_s=poll_s,
        heartbeat_s=hb_s,
        enforce_s=enforce_s,
        related_process_names=related_process_names,
        service_match_terms=service_match_terms,
        secret_file=sfile,
        programdata_dir=pd,
    )
    return settings, hmac_secret, source
