# state.py
import json
import os
from typing import Any, Dict

# Base directory for Sehcontrol agent data
APP_DIR = os.path.join(
    os.environ.get("ProgramData", r"C:\ProgramData"),
    "Sehcontrol"
)

# Files used by the agent
DEVICE_FILE = os.path.join(APP_DIR, "device.json")
POLICY_FILE = os.path.join(APP_DIR, "policy.json")
HEARTBEAT_FILE = os.path.join(APP_DIR, "heartbeat.json")
TOKEN_FILE = os.path.join(APP_DIR, "token.json")


def ensure_dirs() -> None:
    """
    Ensure base directory exists.
    """
    os.makedirs(APP_DIR, exist_ok=True)


def read_json(path: str) -> Dict[str, Any]:
    """
    Read JSON file safely.
    Returns {} if file does not exist or is invalid.
    """
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError:
        return {}
    except OSError:
        return {}


def write_json(path: str, data: Dict[str, Any]) -> None:
    """
    Write JSON atomically.
    """
    ensure_dirs()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
