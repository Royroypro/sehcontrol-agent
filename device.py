from __future__ import annotations

import hashlib
import os
import platform
import socket
import uuid
import base64
from typing import Any, Optional, Tuple

# Importaciones de tu proyecto
from state import DEVICE_FILE, ensure_dirs, read_json, write_json
from logger import log

# Intentamos importar nacl para el cifrado de RustDesk
try:
    import nacl.secret
    import nacl.utils
    HAS_NACL = True
except ImportError:
    HAS_NACL = False
    log("device_pynacl_not_found: RustDesk encryption will be unavailable localy")

# ============================================================
# 1) EXTRACCIÓN DE HARDWARE (EL CORAZÓN)
# ============================================================

def get_raw_machine_guid() -> str:
    """
    Extrae el MachineGuid real de Windows. 
    Es la llave maestra que usa RustDesk para el cifrado simétrico.
    """
    if os.name != "nt":
        return ""

    try:
        import winreg  # type: ignore
        key_path = r"SOFTWARE\Microsoft\Cryptography"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path) as k:
            val, _ = winreg.QueryValueEx(k, "MachineGuid")
            return str(val).strip()
    except Exception as e:
        log(f"device_win_machineguid_error={e!r}")
        return ""

# ============================================================
# 2) LÓGICA DE RUSTDESK (NACL)
# ============================================================

def encrypt_rustdesk_pin(pin_plano: str) -> Optional[str]:
    """
    Cifra un PIN usando la misma lógica que RustDesk (XSalsa20-Poly1305).
    Retorna el hash en formato '00xxxxxx' para el .toml
    """
    if not HAS_NACL:
        log("encrypt_rustdesk_pin_error=pynacl_missing")
        return None
    
    guid = get_raw_machine_guid()
    if not guid:
        return None

    try:
        # 1. Preparar la llave (32 bytes) rellenando con ceros (resize en Rust)
        key_bytes = guid.encode('utf-8').ljust(32, b'\x00')[:32]
        
        # 2. Nonce de 24 ceros (según el código Rust de RustDesk)
        nonce = b'\x00' * 24
        
        # 3. Cifrar
        box = nacl.secret.SecretBox(key_bytes)
        encrypted = box.encrypt(pin_plano.encode('utf-8'), nonce)
        
        # 4. Formatear como RustDesk (v00 + Base64 del ciphertext)
        # Usamos .ciphertext porque PyNaCl incluye el nonce por defecto al inicio
        encoded = base64.b64encode(encrypted.ciphertext).decode('utf-8')
        return f"00{encoded}"
    except Exception as e:
        log(f"encrypt_rustdesk_pin_error={e!r}")
        return None

# ============================================================
# 3) FINGERPRINT PARA EL AGENTE
# ============================================================

def _fingerprint_machine() -> Tuple[str, dict[str, Any]]:
    """Genera la huella digital del equipo combinando el ID de Windows con el hardware."""
    sysname = platform.system()
    release = platform.release()
    machine = platform.machine()
    hostname = socket.gethostname()

    meta: dict[str, Any] = {
        "platform_system": sysname,
        "platform_release": release,
        "platform_machine": machine,
        "hostname": hostname,
    }

    mg = get_raw_machine_guid()
    if mg:
        meta["machine_guid"] = mg
        # Combinamos el GUID puro con datos del SO para el hash del agente
        fp = f"win_machineguid|{mg}|{sysname}|{release}|{machine}"
        return fp, meta

    # Fallback si no es Windows o falla el registro
    node = uuid.getnode()
    meta["node"] = node
    fp = f"node|{node}|{sysname}|{release}|{machine}|{hostname}"
    return fp, meta

# ============================================================
# 4) API PÚBLICA (PERSISTENCIA)
# ============================================================

def get_or_create_device_uid() -> str:
    """Retorna el device_uid (SHA256) y asegura que uuid_machine sea el GUID real."""
    ensure_dirs()
    data = read_json(DEVICE_FILE)
    if not isinstance(data, dict):
        data = {}

    # Extraemos el GUID real para sincronizar
    mg = get_raw_machine_guid()

    # Si ya existe el device_uid (hash largo), lo mantenemos
    uid = data.get("device_uid")
    if isinstance(uid, str) and len(uid.strip()) >= 16:
        # Si estamos en Windows, nos aseguramos de que uuid_machine sea el GUID real
        if mg and data.get("uuid_machine") != mg:
            data["uuid_machine"] = mg
            write_json(DEVICE_FILE, data)
        return uid.strip()

    # Si es primera vez, creamos todo
    fp_str, meta = _fingerprint_machine()
    device_uid = hashlib.sha256(fp_str.encode("utf-8", errors="ignore")).hexdigest()

    data["device_uid"] = device_uid
    # Para el servidor, enviamos el GUID real como uuid_machine
    data["uuid_machine"] = mg if mg else str(uuid.uuid4())
    data["fingerprint_meta"] = meta

    write_json(DEVICE_FILE, data)
    log(f"device_uid_created sha12={device_uid[:12]} has_mg={bool(mg)}")

    return device_uid

def get_uuid_machine() -> str:
    """Retorna el ID puro que viajará al servidor (MachineGuid)."""
    ensure_dirs()
    data = read_json(DEVICE_FILE)
    if not isinstance(data, dict):
        data = {}

    v = data.get("uuid_machine")
    if isinstance(v, str) and v.strip():
        return v.strip()

    # Si no existe, lo genera/extrae
    get_or_create_device_uid()
    return read_json(DEVICE_FILE).get("uuid_machine", "")