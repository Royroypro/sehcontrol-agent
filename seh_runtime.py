from __future__ import annotations

# ============================================================
# seh_runtime.py
# Responsabilidad:
# - Detectar procesos (tasklist)
# - Matar procesos (taskkill)
# - Detener servicios relacionados (PowerShell)
# - Cierre “en bloque” para evitar duplicados
# ============================================================

import json
import subprocess
import time
from typing import Any

from logger import log

# ============================================================
# 0) Constantes Windows (evitar ventanas)
# ============================================================
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# ============================================================
# 1) PowerShell helpers
# ============================================================
def run_ps_text(ps_script: str) -> subprocess.CompletedProcess:
    cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script]
    return subprocess.run(cmd, capture_output=True, text=True, creationflags=CREATE_NO_WINDOW)


def run_ps_json(ps_script: str) -> Any:
    r = run_ps_text(ps_script)
    out = (r.stdout or "").strip()
    if not out:
        return None
    try:
        return json.loads(out)
    except Exception:
        return {"_raw": out, "_stderr": (r.stderr or "").strip(), "_code": r.returncode}


# ============================================================
# 2) Servicios relacionados
# ============================================================
def list_related_services(service_match_terms: list[str]) -> list[dict]:
    if not service_match_terms:
        return []

    # Nota: usamos regex "a|b|c"
    terms = "|".join(service_match_terms)

    ps = r"""
$terms = "__TERMS__"
$svcs = Get-CimInstance Win32_Service | Where-Object {
    $_.Name -match $terms -or $_.DisplayName -match $terms -or $_.PathName -match $terms
} | Select-Object Name, DisplayName, State, StartMode, PathName
$svcs | ConvertTo-Json -Depth 4
""".replace("__TERMS__", terms)

    data = run_ps_json(ps)
    if data is None:
        return []
    if isinstance(data, dict) and "Name" in data:
        return [data]
    if isinstance(data, list):
        return data
    return []


def stop_service(name: str) -> str:
    ps = r"""
param([string]$Name)
try { Stop-Service -Name $Name -Force -ErrorAction Stop; "OK" }
catch { "ERR: " + $_.Exception.Message }
"""
    r = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps, "-Name", name],
        capture_output=True,
        text=True,
        creationflags=CREATE_NO_WINDOW,
    )
    return (r.stdout or "").strip() or (r.stderr or "").strip()


# ============================================================
# 3) Procesos (tasklist/taskkill) — robusto en Windows ES
# ============================================================
def is_process_running(proc_name: str) -> bool:
    if not proc_name:
        return False

    r = subprocess.run(
        ["tasklist", "/FI", f"IMAGENAME eq {proc_name}"],
        capture_output=True,
        text=False,  # << controlamos decode
        creationflags=CREATE_NO_WINDOW,
    )
    out = (r.stdout or b"").decode("latin-1", errors="ignore").lower()
    return proc_name.lower() in out


def kill_process(proc_name: str, wait_s: float = 1.2) -> bool:
    """
    Mata por imagen /T /F, y re-verifica.
    Retorna True si terminó muerto (o no existía).
    """
    if not proc_name:
        return True

    # si no está, ya “ok”
    if not is_process_running(proc_name):
        return True

    r = subprocess.run(
        ["taskkill", "/IM", proc_name, "/T", "/F"],
        capture_output=True,
        text=False,
        creationflags=CREATE_NO_WINDOW,
    )

    # pequeña espera para que Windows “asiente”
    t0 = time.time()
    while time.time() - t0 < wait_s:
        if not is_process_running(proc_name):
            return True
        time.sleep(0.15)

    # si sigue vivo, log útil
    stderr = (r.stderr or b"").decode("latin-1", errors="ignore").strip()
    stdout = (r.stdout or b"").decode("latin-1", errors="ignore").strip()
    log(f"taskkill_failed_or_still_alive proc={proc_name} rc={r.returncode} out={stdout[:200]!r} err={stderr[:200]!r}")
    return not is_process_running(proc_name)


# ============================================================
# 4) Cierre total (servicios + procesos + títulos)
# ============================================================
def stop_all_related(
    related_process_names: list[str],
    service_match_terms: list[str],
) -> dict:
    stopped_services = []
    kill_attempts = []
    killed_titles_all = []
    still_alive: list[str] = []

    for attempt in (1, 2):
        log(f"force_close_pass={attempt}/2")

        # refrescar lista de servicios cada pass
        services = list_related_services(service_match_terms)

        for s in services:
            name = s.get("Name")
            state = (s.get("State") or "").lower()
            if name and state == "running":
                log(f"stopping_service: {name}")
                res = stop_service(name)
                stopped_services.append({"pass": attempt, "name": name, "result": res})

        for pname in related_process_names:
            ok = kill_process(pname)
            kill_attempts.append({"pass": attempt, "name": pname, "taskkill_ok": ok})

        # opcional: kill by window title
        try:
            from win_titles import kill_windows_by_title  # type: ignore

            killed_titles = kill_windows_by_title("Sehcontrol Remote Desktop")
            if killed_titles:
                killed_titles_all.append({"pass": attempt, "items": killed_titles})
        except Exception:
            pass

        # esperar a que realmente mueran
        t0 = time.time()
        while time.time() - t0 < 4.0:
            still_alive = [p for p in related_process_names if is_process_running(p)]
            if not still_alive:
                break
            time.sleep(0.35)

        still_alive = [p for p in related_process_names if is_process_running(p)]
        if not still_alive:
            break

    still_alive = [p for p in related_process_names if is_process_running(p)]

    return {
        "services_stopped": stopped_services,
        "kill_attempts": kill_attempts,
        "killed_titles": killed_titles_all,
        "still_alive": still_alive,
    }


# ============================================================
# 5) Start Sehcontrol
# ============================================================
def start_sehcontrol_only(seh_exe: str) -> None:
    import os

    if not os.path.exists(seh_exe):
        raise FileNotFoundError(f"No existe SEH_EXE: {seh_exe}")
    subprocess.Popen(
        ["cmd", "/c", "start", "", seh_exe],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=CREATE_NO_WINDOW,
    )
