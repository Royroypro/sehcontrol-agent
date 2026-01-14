# ============================================================
# sehcontrol_config.py
# Responsabilidad: aplicar config → Sehcontrol2.toml
# ============================================================

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional, Dict, Any

# ============================================================
# 1) Localización del archivo TOML
# ============================================================
def find_sehcontrol_toml() -> Optional[str]:
    """
    Busca el TOML de Sehcontrol en ubicaciones típicas de Windows.
    Devuelve un path (aunque no exista) para poder crearlo.
    """
    candidates = []

    # 1.1 Usuario actual
    home = os.path.expanduser("~")
    candidates.append(
        os.path.join(home, r"AppData\Roaming\Sehcontrol\config\Sehcontrol2.toml")
    )

    # 1.2 ProgramData (instalación global)
    programdata = os.environ.get("ProgramData", r"C:\ProgramData")
    candidates.append(
        os.path.join(programdata, r"Sehcontrol\config\Sehcontrol2.toml")
    )

    # 1.3 systemprofile (cuando corre como servicio)
    candidates.append(
        os.path.join(
            programdata,
            r"Windows\System32\config\systemprofile\AppData\Roaming\Sehcontrol\config\Sehcontrol2.toml",
        )
    )

    # 1.4 Devolver el primero existente
    for p in candidates:
        if os.path.exists(p):
            return p

    # 1.5 Fallback: crear destino por defecto (usuario)
    dest = candidates[0]
    Path(os.path.dirname(dest)).mkdir(parents=True, exist_ok=True)
    return dest


# ============================================================
# 2) IO seguro (Windows friendly)
# ============================================================
def _read_text(path: str) -> str:
    """
    Lee texto eliminando BOM (utf-8-sig),
    muy común en archivos creados en Windows.
    """
    return Path(path).read_text(encoding="utf-8-sig", errors="replace")


def _write_text_atomic(path: str, content: str) -> None:
    """
    Escritura atómica para evitar archivos corruptos.
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(content, encoding="utf-8", newline="\n")
    tmp.replace(p)


# ============================================================
# 3) Helpers de parsing TOML por líneas
#    (no parser completo, a propósito)
# ============================================================
def _normalize_section_header(line: str) -> str:
    s = line.strip()
    if s.startswith("[") and s.endswith("]"):
        return s[1:-1].strip().lower()
    return ""


def _set_kv_line(lines, idx, key, value) -> None:
    lines[idx] = f"{key} = '{value}'"


# ============================================================
# 4) Aplicación de config → TOML
#    (CONTRATO SPEC: usar config / legacy sehcontrol_config)
# ============================================================
def apply_sehcontrol_policy_to_toml(
    toml_path: str,
    cfg: Dict[str, Any]
) -> bool:
    """
    Aplica la configuración al TOML de Sehcontrol.

    - Opera por líneas (robusto ante formatos raros)
    - Evita duplicados
    - Garantiza que ciertas keys estén:
        * top-level
        * dentro de [options]
    - Devuelve True si el archivo cambió
    """

    # ========================================================
    # 4.1 Campos esperados desde el backend (SPEC)
    # ========================================================
    crs = (cfg.get("custom-rendezvous-server") or "").strip()
    relay = (cfg.get("relay-server") or "").strip()
    key_val = (cfg.get("key") or "").strip()
    unlock_pin = (cfg.get("unlock_pin") or "").strip()

    current = _read_text(toml_path) if os.path.exists(toml_path) else ""
    lines = current.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    changed = False

    # ========================================================
    # 4.2 Helpers de búsqueda por líneas
    # ========================================================
    def find_top_level_key(k: str) -> Optional[int]:
        in_section = False
        for i, line in enumerate(lines):
            s = line.strip()
            if not s:
                continue
            if s.startswith("[") and s.endswith("]"):
                in_section = True
                continue
            if in_section:
                continue
            if s.startswith((f"{k} ", f"{k}=", f"{k}\t")):
                return i
        return None

    def find_section_bounds(section_name: str):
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

    def find_key_in_section(sec_start: int, sec_end: int, k: str) -> Optional[int]:
        for i in range(sec_start + 1, sec_end):
            s = lines[i].strip()
            if not s or s.startswith(("#", ";")):
                continue
            if s.startswith((f"{k}=", f"{k} ", f"{k}\t")):
                return i
        return None

    # ========================================================
    # 4.3 Top-level keys
    # ========================================================
    if crs:
        idx = find_top_level_key("rendezvous_server")
        new_line = f"rendezvous_server = '{crs}'"
        if idx is None:
            lines.insert(0, new_line)
            changed = True
        elif lines[idx].strip() != new_line:
            lines[idx] = new_line
            changed = True

    if unlock_pin:
        idx = find_top_level_key("unlock_pin")
        new_line = f"unlock_pin = '{unlock_pin}'"
        if idx is None:
            insert_at = 1 if lines and lines[0].startswith("rendezvous_server") else 0
            lines.insert(insert_at, new_line)
            changed = True
        elif lines[idx].strip() != new_line:
            lines[idx] = new_line
            changed = True

    # ========================================================
    # 4.4 Asegurar sección [options]
    # ========================================================
    opt_start, opt_end = find_section_bounds("options")
    if opt_start is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append("[options]")
        changed = True

    opt_start, opt_end = find_section_bounds("options")

    def set_in_options(k: str, v: str):
        nonlocal changed
        if not v:
            return
        opt_start, opt_end = find_section_bounds("options")
        idx = find_key_in_section(opt_start, opt_end, k)
        new_line = f"{k} = '{v}'"
        if idx is None:
            lines.insert(opt_start + 1, new_line)
            changed = True
        elif lines[idx].strip() != new_line:
            lines[idx] = new_line
            changed = True

    # ========================================================
    # 4.5 Mapping API → TOML
    # ========================================================
    if key_val:
        set_in_options("key", key_val)

    if relay:
        set_in_options("relay-server", relay)

    if crs:
        host = crs.split(":", 1)[0].strip()
        if host:
            set_in_options("custom-rendezvous-server", host)

    # ========================================================
    # 4.6 Escritura final
    # ========================================================
    if changed:
        while len(lines) > 1 and lines[-1] == "" and lines[-2] == "":
            lines.pop()
        _write_text_atomic(toml_path, "\n".join(lines) + "\n")
        return True

    return False

