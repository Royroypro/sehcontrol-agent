# device.py
import hashlib
import os
import platform
import uuid
from typing import Optional

from state import DEVICE_FILE, ensure_dirs, read_json, write_json

def _fingerprint_machine() -> str:
    """
    Fingerprint razonablemente estable (sin depender de internet).
    No es perfecto, pero suficiente para identificar instalación.
    """
    node = uuid.getnode()  # MAC (o pseudo-MAC)
    base = f"{platform.system()}|{platform.release()}|{platform.machine()}|{node}"
    return base

def get_or_create_device_uid() -> str:
    ensure_dirs()
    data = read_json(DEVICE_FILE)

    uid: Optional[str] = data.get("device_uid")
    if uid and isinstance(uid, str) and len(uid) >= 16:
        return uid

    fp = _fingerprint_machine().encode("utf-8")
    device_uid = hashlib.sha256(fp).hexdigest()  # 64 hex

    data["device_uid"] = device_uid
    # opcional: guardar también uuid_machine si lo usas luego
    if "uuid_machine" not in data:
        data["uuid_machine"] = str(uuid.uuid4())

    write_json(DEVICE_FILE, data)
    return device_uid
