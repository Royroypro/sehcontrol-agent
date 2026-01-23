# ============================================================
# sehcontrol_config.py
# Responsabilidad: aplicar config (SPEC) → Sehcontrol2.toml
#
# Reglas (alineado al SPEC):
# - Aplicar SOLO "config" (o legacy "sehcontrol_config" si falta)
# - Escribir principalmente dentro de [options]
# - Escritura atómica, tolerante a BOM
# - Sin parser TOML completo (operación por líneas)
# ============================================================

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional, Dict, Any, Tuple


# ============================================================
# 1) Localización del archivo TOML
# ============================================================

def find_sehcontrol_toml() -> Optional[str]:
    """
    Busca Sehcontrol2.toml en ubicaciones típicas.
    Devuelve el primero existente, o un destino por defecto (usuario).
    """
    candidates: list[str] = []

    # 1.1 Usuario actual
    home = os.path.expanduser("~")
    candidates.append(os.path.join(home, r"AppData\Roaming\Sehcontrol\config\Sehcontrol2.toml"))

    # 1.2 ProgramData (instalación global)
    programdata = os.environ.get("ProgramData", r"C:\ProgramData")
    candidates.append(os.path.join(programdata, r"Sehcontrol\config\Sehcontrol2.toml"))

    # 1.3 systemprofile (cuando corre como servicio)
    candidates.append(
        os.path.join(
            programdata,
            r"Windows\System32\config\systemprofile\AppData\Roaming\Sehcontrol\config\Sehcontrol2.toml",
        )
    )

    for p in candidates:
        if os.path.exists(p):
            return p

    # fallback: usuario
    dest = candidates[0]
    Path(dest).parent.mkdir(parents=True, exist_ok=True)
    return dest


# ============================================================
# 2) IO seguro (Windows friendly)
# ============================================================

def _read_text(path: str) -> str:
    """
    Lee texto eliminando BOM (utf-8-sig) común en Windows.
    """
    return Path(path).read_text(encoding="utf-8-sig", errors="replace")


def _write_text_atomic(path: str, content: str) -> None:
    """
    Escritura atómica para evitar TOML corrupto.
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(content, encoding="utf-8", newline="\n")
    tmp.replace(p)


# ============================================================
# 3) Helpers de parsing TOML por líneas (no parser completo)
# ============================================================

def _normalize_section_header(line: str) -> str:
    s = line.strip()
    if s.startswith("[") and s.endswith("]"):
        return s[1:-1].strip().lower()
    return ""


def _first_section_index(lines: list[str]) -> int:
    """
    Retorna el índice del primer [section]. Si no hay, retorna len(lines).
    """
    for i, line in enumerate(lines):
        if _normalize_section_header(line):
            return i
    return len(lines)


def _find_section_bounds(lines: list[str], section_name: str) -> Tuple[Optional[int], Optional[int]]:
    """
    Retorna (start, end) del bloque [section_name].
    start es índice de la línea '[section]'. end es el índice donde empieza la siguiente sección.
    """
    sec = section_name.lower()
    start = None
    for i, line in enumerate(lines):
        if _normalize_section_header(line) == sec:
            start = i
            break
    if start is None:
        return None, None

    end = len(lines)
    for j in range(start + 1, len(lines)):
        if _normalize_section_header(lines[j]):
            end = j
            break
    return start, end


def _ensure_section(lines: list[str], section_name: str) -> Tuple[int, int, bool]:
    """
    Asegura que exista [section_name]. Retorna (start, end, changed).
    """
    changed = False
    start, end = _find_section_bounds(lines, section_name)
    if start is None:
        # agregar al final con un salto
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(f"[{section_name}]")
        changed = True
        start, end = _find_section_bounds(lines, section_name)
        assert start is not None and end is not None
    return start, end, changed


def _find_key_in_range(lines: list[str], start: int, end: int, key: str) -> Optional[int]:
    """
    Busca una key dentro de [start+1, end) ignorando comentarios/blank.
    Match simple: 'key=' o 'key ='
    """
    key = key.strip()
    for i in range(start + 1, end):
        s = lines[i].strip()
        if not s or s.startswith(("#", ";")):
            continue
        if s.startswith(f"{key}=") or s.startswith(f"{key} "):
            return i
    return None


def _set_key_in_section(lines: list[str], section: str, key: str, value: str) -> bool:
    """
    Setea key='value' dentro de [section]. Inserta al final del bloque si no existe.
    Retorna True si cambió algo.
    """
    if not value:
        return False

    start, end, changed = _ensure_section(lines, section)
    idx = _find_key_in_range(lines, start, end, key)
    new_line = f"{key} = '{value}'"

    if idx is None:
        # insertar antes del 'end' (al final de la sección, antes de la siguiente)
        lines.insert(end, new_line)
        return True

    if lines[idx].strip() != new_line:
        lines[idx] = new_line
        return True

    return changed


def _set_top_level(lines: list[str], key: str, value: str) -> bool:
    """
    Setea key='value' en el top-level (antes de la primera sección).
    """
    if not value:
        return False

    first_sec = _first_section_index(lines)
    new_line = f"{key} = '{value}'"

    # buscar en top-level
    for i in range(0, first_sec):
        s = lines[i].strip()
        if not s or s.startswith(("#", ";")):
            continue
        if s.startswith(f"{key}=") or s.startswith(f"{key} "):
            if s != new_line:
                lines[i] = new_line
                return True
            return False

    # no existía: insertar al inicio (o antes de la primera sección)
    insert_at = 0
    lines.insert(insert_at, new_line)
    return True


# ============================================================
# 4) Aplicación de config → TOML (SPEC)
# ============================================================

def apply_sehcontrol_policy_to_toml(toml_path: str, cfg: Dict[str, Any]) -> bool:
    """
    Aplica la configuración al TOML de Sehcontrol.

    SPEC:
      config:
        - custom-rendezvous-server: "dominio:puerto"
        - relay-server: "dominio:puerto"
        - key: "XXXXX"
        - unlock_pin: "123456"

    Reglas:
    - Preferimos escribir en [options] (lo más compatible)
    - Mantenemos compat: también escribimos unlock_pin top-level si ya lo usan
    - Devuelve True si cambió el archivo
    """
    # 4.1 Extraer campos (strings)
    crs = str(cfg.get("custom-rendezvous-server") or "").strip()
    relay = str(cfg.get("relay-server") or "").strip()
    key_val = str(cfg.get("key") or "").strip()
    unlock_pin = str(cfg.get("unlock_pin") or "").strip()

    # 4.2 Cargar TOML actual
    current = _read_text(toml_path) if os.path.exists(toml_path) else ""
    lines = current.replace("\r\n", "\n").replace("\r", "\n").split("\n")

    changed = False

    # 4.3 Set en [options] (principal)
    if key_val:
        changed = _set_key_in_section(lines, "options", "key", key_val) or changed

    if relay:
        changed = _set_key_in_section(lines, "options", "relay-server", relay) or changed

    if crs:
        # SPEC manda "dominio:puerto". En options guardamos igual (sin cortar host)
        changed = _set_key_in_section(lines, "options", "custom-rendezvous-server", crs) or changed

        # Compat adicional: muchos builds leen rendezvous_server (top-level o options)
        # Si quieres mantenerlo: lo ponemos también en [options] como rendezvous_server.
        changed = _set_key_in_section(lines, "options", "rendezvous_server", crs) or changed

    if unlock_pin:
        # lo más compatible: [options]
        changed = _set_key_in_section(lines, "options", "unlock_pin", unlock_pin) or changed
        # compat extra: top-level si algún build lo usa ahí
        changed = _set_top_level(lines, "unlock_pin", unlock_pin) or changed

    # 4.4 Escritura final
    if changed:
        # evitar múltiples líneas vacías al final
        while len(lines) > 1 and lines[-1] == "" and lines[-2] == "":
            lines.pop()
        _write_text_atomic(toml_path, "\n".join(lines).rstrip("\n") + "\n")
        return True

    return False
