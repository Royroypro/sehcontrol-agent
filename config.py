from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass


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

    # secrets/state
    secret_file: str
    programdata_dir: str


def _programdata() -> str:
    return os.environ.get("ProgramData", r"C:\ProgramData")


def secret_file_path() -> str:
    pd = _programdata()
    return str(Path(pd) / "Sehcontrol" / "agent_secret.txt")


def load_agent_secret_file(secret_file: str) -> str | None:
    """
    Lee secret desde:
      C:\\ProgramData\\Sehcontrol\\agent_secret.txt
    Devuelve None si no existe o está vacío.
    """
    try:
        v = Path(secret_file).read_text(encoding="utf-8").strip().strip('"').strip("'")
        return v or None
    except FileNotFoundError:
        return None
    except Exception:
        return None


def load_settings() -> tuple[Settings, str | None, str | None]:
    """
    Retorna: (settings, hmac_secret, secret_source)
    secret_source: "file" | "env" | None
    """
    pd = _programdata()

    base_url = os.environ.get("SEH_BASE_URL", "https://sehcontrol.sehuacho.com/api/v2").strip()
    panel_url = os.environ.get("SEH_PANEL_URL", "https://sehcontrol.sehuacho.com/panel_cliente").strip()

    seh_exe = os.environ.get("SEH_EXE", r"C:\Program Files\Sehcontrol\sehcontrol.exe")
    seh_proc = "sehcontrol.exe"

    poll_s = int(os.environ.get("SEH_POLL_SECONDS", "60"))
    hb_s = int(os.environ.get("SEH_HEARTBEAT_SECONDS", "60"))
    enforce_s = int(os.environ.get("SEH_ENFORCE_SECONDS", "60"))  # 0 disables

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

    sfile = secret_file_path()
    file_secret = load_agent_secret_file(sfile)
    env_secret = os.environ.get("SEH_AGENT_SECRET", "").strip() or None

    if file_secret:
        hmac_secret = file_secret
        source = "file"
    elif env_secret:
        hmac_secret = env_secret
        source = "env"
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
