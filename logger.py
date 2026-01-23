from __future__ import annotations

import os
import sys
import threading
from pathlib import Path
from datetime import datetime, timezone

_LOCK = threading.Lock()

MAX_LOG_BYTES = 5 * 1024 * 1024  # 5 MB
BACKUP_COUNT = 3                 # seh-agent.log.1 .. .3


def _has_console() -> bool:
    """
    True si hay consola real (dev).
    False en EXE --noconsole / servicio / SYSTEM.
    """
    try:
        return sys.stdout is not None and hasattr(sys.stdout, "isatty") and sys.stdout.isatty()
    except Exception:
        return False


def _programdata_dir() -> Path:
    return Path(
        os.environ.get("ProgramData")
        or os.environ.get("PROGRAMDATA")
        or r"C:\ProgramData"
    )


def _log_dir() -> Path:
    """
    Directorio principal de logs en ProgramData.
    Si falla por permisos, cae a %TEMP%\Sehcontrol\logs.
    """
    try:
        d = _programdata_dir() / "Sehcontrol" / "logs"
        d.mkdir(parents=True, exist_ok=True)
        return d
    except Exception:
        # fallback seguro
        tmp = Path(os.environ.get("TEMP") or os.environ.get("TMP") or r"C:\Windows\Temp")
        d = tmp / "Sehcontrol" / "logs"
        try:
            d.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        return d


def _log_file() -> Path:
    return _log_dir() / "seh-agent.log"


def _rotate_if_needed(p: Path) -> None:
    """
    Rotación simple: si el log supera MAX_LOG_BYTES,
    renombra a .1, .2, .3 y crea nuevo.
    """
    try:
        if not p.exists():
            return
        if p.stat().st_size < MAX_LOG_BYTES:
            return

        # borrar el último backup
        last = p.with_suffix(p.suffix + f".{BACKUP_COUNT}")
        if last.exists():
            last.unlink(missing_ok=True)

        # correr backups hacia arriba
        for i in range(BACKUP_COUNT - 1, 0, -1):
            src = p.with_suffix(p.suffix + f".{i}")
            dst = p.with_suffix(p.suffix + f".{i+1}")
            if src.exists():
                src.replace(dst)

        # mover log actual a .1
        p.replace(p.with_suffix(p.suffix + ".1"))

    except Exception:
        # logging nunca debe romper el agente
        pass


def log(msg: str) -> None:
    # timestamp local (con offset)
    now = datetime.now(timezone.utc).astimezone()
    try:
        ts = now.isoformat(timespec="seconds")
    except Exception:
        ts = now.isoformat()

    line = f"[{ts}] {msg}"

    # ---- PRODUCCIÓN: archivo (siempre) ----
    try:
        with _LOCK:
            p = _log_file()
            _rotate_if_needed(p)
            with open(p, "a", encoding="utf-8", errors="ignore") as f:
                f.write(line + "\n")
    except Exception:
        pass

    # ---- DESARROLLO: consola solo si existe ----
    if _has_console():
        try:
            print(line, flush=True)
        except Exception:
            pass
