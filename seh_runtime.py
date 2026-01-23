from __future__ import annotations

# ============================================================
# seh_runtime.py
# Responsabilidad:
# 1) Detectar procesos (tasklist CSV) — robusto ES/EN
# 2) Matar procesos (taskkill) con verificación
# 3) Listar / detener servicios relacionados (PowerShell CIM)
# 4) Cierre “en bloque” (servicios + procesos + títulos opcional)
# 5) Arrancar Sehcontrol (start sin bloquear)
# ============================================================

import json
import os
import subprocess
import time
from typing import Any, Dict, List

from logger import log

# ============================================================
# 0) Constantes Windows (evitar ventanas)
# ============================================================
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# ============================================================
# 1) PowerShell helpers
# ============================================================

def run_ps_text(ps_script: str) -> subprocess.CompletedProcess:
    """
    Ejecuta PowerShell y retorna CompletedProcess.
    """
    cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script]
    return subprocess.run(cmd, capture_output=True, text=True, creationflags=CREATE_NO_WINDOW)


def run_ps_json(ps_script: str) -> Any:
    """
    Ejecuta PowerShell y parsea JSON. Si falla, retorna dict con _raw/_stderr/_code.
    """
    r = run_ps_text(ps_script)
    out = (r.stdout or "").strip()
    if not out:
        return None
    try:
        return json.loads(out)
    except Exception:
        return {"_raw": out, "_stderr": (r.stderr or "").strip(), "_code": r.returncode}


def _ps_quote(s: str) -> str:
    """
    Quote simple para PowerShell (string entre '...') escapando comillas simples.
    """
    return "'" + (s or "").replace("'", "''") + "'"


# ============================================================
# 2) Servicios relacionados
# ============================================================

def list_related_services(service_match_terms: List[str]) -> List[Dict[str, Any]]:
    """
    Busca servicios cuyo Name/DisplayName/PathName matchee los términos.
    """
    if not service_match_terms:
        return []

    # regex a|b|c (escapado básico)
    terms = "|".join([t for t in service_match_terms if (t or "").strip()])
    if not terms:
        return []

    ps = f"""
$terms = {_ps_quote(terms)}
$svcs = Get-CimInstance Win32_Service | Where-Object {{
    $_.Name -match $terms -or $_.DisplayName -match $terms -or $_.PathName -match $terms
}} | Select-Object Name, DisplayName, State, StartMode, PathName

$svcs | ConvertTo-Json -Depth 6
"""
    data = run_ps_json(ps)
    if data is None:
        return []
    if isinstance(data, dict) and data.get("Name"):
        return [data]
    if isinstance(data, list):
        return data
    return []


def stop_service(name: str, timeout_s: int = 10) -> str:
    """
    Detiene un servicio por nombre. Devuelve "OK" o "ERR: ...".
    """
    if not name:
        return "ERR: empty_service_name"

    ps = f"""
$Name = {_ps_quote(name)}
try {{
  Stop-Service -Name $Name -Force -ErrorAction Stop
  $sw = [Diagnostics.Stopwatch]::StartNew()
  while ($sw.Elapsed.TotalSeconds -lt {timeout_s}) {{
    $s = Get-Service -Name $Name -ErrorAction SilentlyContinue
    if ($null -eq $s -or $s.Status -ne 'Running') {{ break }}
    Start-Sleep -Milliseconds 200
  }}
  "OK"
}} catch {{
  "ERR: " + $_.Exception.Message
}}
"""
    r = run_ps_text(ps)
    out = ((r.stdout or "").strip() or (r.stderr or "").strip())
    return out or f"ERR: powershell_rc={r.returncode}"


# ============================================================
# 3) Procesos (tasklist/taskkill) — robusto ES/EN
# ============================================================

def _tasklist_csv(proc_name: str) -> List[Dict[str, Any]]:
    """
    Retorna lista de procesos matching IMAGENAME usando CSV (estable).
    """
    if not proc_name:
        return []

    r = subprocess.run(
        ["tasklist", "/FI", f"IMAGENAME eq {proc_name}", "/FO", "CSV", "/NH"],
        capture_output=True,
        text=False,
        creationflags=CREATE_NO_WINDOW,
    )
    out = (r.stdout or b"").decode("latin-1", errors="ignore").strip()
    if not out:
        return []

    items: List[Dict[str, Any]] = []
    for line in out.splitlines():
        line = line.strip()
        if not line:
            continue
        # CSV simple: "imagen","pid","sessionname","session#","mem usage"
        parts = [p.strip().strip('"') for p in line.split('","')]
        parts = [p.strip('"') for p in parts]
        if len(parts) < 2:
            continue
        img = (parts[0] or "").strip()
        pid_s = (parts[1] or "").strip()
        try:
            pid = int(pid_s)
        except Exception:
            continue
        items.append({"image": img, "pid": pid, "raw": line})
    return items


def is_process_running(proc_name: str) -> bool:
    """
    True si existe al menos 1 proceso con IMAGENAME exacto.
    """
    return len(_tasklist_csv(proc_name)) > 0


def kill_process(proc_name: str, wait_s: float = 1.2) -> bool:
    """
    Mata por IMAGENAME /T /F, y re-verifica.
    Retorna True si terminó muerto (o no existía).
    """
    if not proc_name:
        return True

    if not is_process_running(proc_name):
        return True

    r = subprocess.run(
        ["taskkill", "/IM", proc_name, "/T", "/F"],
        capture_output=True,
        text=False,
        creationflags=CREATE_NO_WINDOW,
    )

    t0 = time.time()
    while time.time() - t0 < wait_s:
        if not is_process_running(proc_name):
            return True
        time.sleep(0.15)

    stderr = (r.stderr or b"").decode("latin-1", errors="ignore").strip()
    stdout = (r.stdout or b"").decode("latin-1", errors="ignore").strip()
    alive = is_process_running(proc_name)

    log(
        f"taskkill_verify proc={proc_name!r} alive={alive} rc={r.returncode} "
        f"out={stdout[:200]!r} err={stderr[:200]!r}"
    )
    return not alive


# ============================================================
# 4) Cierre total (servicios + procesos + títulos)
# ============================================================

def stop_all_related(
    related_process_names: List[str],
    service_match_terms: List[str],
) -> Dict[str, Any]:
    """
    Intenta 2 pasadas:
    - detener servicios relacionados
    - matar procesos relacionados
    - opcional: matar ventanas por título
    - verifica si quedan vivos
    """
    stopped_services: List[Dict[str, Any]] = []
    kill_attempts: List[Dict[str, Any]] = []
    killed_titles_all: List[Dict[str, Any]] = []
    still_alive: List[str] = []

    # dedupe de nombres
    related_process_names = [p for p in dict.fromkeys([x for x in related_process_names if x])]
    service_match_terms = [t for t in dict.fromkeys([x for x in service_match_terms if x])]

    for attempt in (1, 2):
        log(f"force_close_pass={attempt}/2")

        # Servicios (refresh cada pasada)
        services = list_related_services(service_match_terms)
        for s in services:
            name = s.get("Name")
            state = (s.get("State") or "").lower()
            if name and state == "running":
                log(f"stopping_service name={name!r}")
                res = stop_service(str(name))
                stopped_services.append({"pass": attempt, "name": name, "result": res})

        # Procesos
        for pname in related_process_names:
            ok = kill_process(pname)
            kill_attempts.append({"pass": attempt, "name": pname, "taskkill_ok": ok})

        # Opcional: kill por título de ventana
        try:
            from win_titles import kill_windows_by_title  # type: ignore

            killed_titles = kill_windows_by_title("Sehcontrol Remote Desktop")
            if killed_titles:
                killed_titles_all.append({"pass": attempt, "items": killed_titles})
        except Exception:
            pass

        # Espera “asentar” y verifica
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
    """
    Arranca Sehcontrol sin bloquear.
    Usa 'cmd /c start' para que no quede colgado al ser servicio.
    """
    seh_exe = seh_exe or ""
    if not os.path.exists(seh_exe):
        raise FileNotFoundError(f"No existe SEH_EXE: {seh_exe}")

    subprocess.Popen(
        ["cmd", "/c", "start", "", seh_exe],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=CREATE_NO_WINDOW,
    )
