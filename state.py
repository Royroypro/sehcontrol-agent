# ============================================================
# state.py
# Responsabilidad:
# - Paths estándar en ProgramData
# - IO JSON seguro (read/write atómico)
# - Helpers base para el agente (token/device/policy/etc.)
# ============================================================

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict


# ============================================================
# 1) Base directory (ProgramData\Sehcontrol)
# ============================================================

def _programdata() -> Path:
    # Windows puede exponer PROGRAMDATA o ProgramData
    base = os.environ.get("PROGRAMDATA") or os.environ.get("ProgramData") or r"C:\ProgramData"
    return Path(base)


APP_DIR: Path = _programdata() / "Sehcontrol"

# Files used by the agent
DEVICE_FILE: str = str(APP_DIR / "device.json")
POLICY_FILE: str = str(APP_DIR / "policy.json")
HEARTBEAT_FILE: str = str(APP_DIR / "heartbeat.json")
TOKEN_FILE: str = str(APP_DIR / "token.json")


# ============================================================
# 2) Ensure dirs
# ============================================================

def ensure_dirs() -> None:
    """
    Ensure base directory exists.
    """
    try:
        APP_DIR.mkdir(parents=True, exist_ok=True)
    except Exception:
        # nunca debe romper al agente
        pass


# ============================================================
# 3) JSON helpers (safe)
# ============================================================

def read_json(path: str) -> Dict[str, Any]:
    """
    Read JSON file safely.
    Returns {} if file does not exist or is invalid.
    - utf-8-sig: tolera BOM típico de Windows.
    """
    p = Path(path)
    try:
        if not p.exists():
            return {}
        txt = p.read_text(encoding="utf-8-sig", errors="replace").strip()
        if not txt:
            return {}
        obj = json.loads(txt)
        return obj if isinstance(obj, dict) else {}
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError:
        return {}
    except OSError:
        return {}
    except Exception:
        return {}


def write_json(path: str, data: Dict[str, Any]) -> None:
    """
    Write JSON atomically.
    - Crea el directorio padre del archivo.
    - Escribe .tmp y reemplaza.
    """
    try:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)

        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_text(
            json.dumps(data or {}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp.replace(p)
    except Exception:
        # nunca debe romper al agente
        pass


def delete_json(path: str) -> None:
    """
    Delete a JSON file safely (opcional).
    """
    try:
        Path(path).unlink(missing_ok=True)
    except Exception:
        pass
