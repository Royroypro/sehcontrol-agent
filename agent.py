from __future__ import annotations

import os
import sys
import time
import socket
import ctypes
import threading
import subprocess
from pathlib import Path
from typing import Optional

# Imports del proyecto
from logger import log
from config import load_settings
from api_client import ApiError, get_policy, post_heartbeat
from agent_state import load_state, save_state_merge
from actions_engine import enforce_actions
from device import get_or_create_device_uid
from sehcontrol_config import apply_sehcontrol_policy_to_toml, find_sehcontrol_toml
from toml_drift import expected_from_policy, drift_confirmed, config_fingerprint
from policy_cache import save_policy_cache, load_policy_cache, cache_is_valid

from state import (
    TOKEN_FILE,
    ensure_dirs,
    read_json,
)

# ============================================================
# 1) UAC / Admin
# ============================================================
def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch_as_admin() -> None:
    params = " ".join([f'"{a}"' for a in sys.argv])
    ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, params, None, 1)


# ============================================================
# 2) Helpers: Token + Process Utils (native)
# ============================================================
def load_token() -> Optional[str]:
    try:
        data = read_json(TOKEN_FILE)
        tok = data.get("token") or data.get("access_token")
        return tok.strip() if isinstance(tok, str) and tok.strip() else None
    except Exception:
        return None


def get_process_pids_native(process_name: str) -> list[int]:
    try:
        out = subprocess.check_output(
            ["tasklist", "/FI", f"IMAGENAME eq {process_name}", "/FO", "CSV", "/NH"],
            creationflags=subprocess.CREATE_NO_WINDOW,
        ).decode("latin-1", errors="ignore").strip()

        if not out or "No tasks are running" in out:
            return []

        pids: list[int] = []
        for line in out.splitlines():
            parts = [p.strip().strip('"') for p in line.split(",")]
            if len(parts) >= 2:
                img, pid_s = parts[0], parts[1]
                if img.lower() == process_name.lower():
                    try:
                        pids.append(int(pid_s))
                    except ValueError:
                        continue
        return pids
    except Exception:
        return []


def check_process_running_native(process_name: str) -> bool:
    return len(get_process_pids_native(process_name)) > 0


def kill_process_native(exe_name: str) -> bool:
    """
    Cierra el proceso por IMAGENAME. Usa /T para matar hijos.
    """
    try:
        subprocess.run(
            ["taskkill", "/F", "/T", "/IM", exe_name],
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        return True
    except Exception:
        return False


def wait_process_exit(exe_name: str, timeout_s: float = 10.0) -> bool:
    """
    Espera hasta que desaparezca el proceso (best effort).
    """
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if not check_process_running_native(exe_name):
            return True
        time.sleep(0.25)
    return not check_process_running_native(exe_name)


def get_executable_path_native(exe_name: str) -> Optional[str]:
    """
    Intenta obtener ExecutablePath del proceso en ejecución (Win32_Process).
    Sirve como fallback si settings.seh_exe_path no está configurado.
    """
    try:
        ps = (
            f"$p = Get-CimInstance Win32_Process -Filter \"Name='{exe_name}'\" | "
            f"Select-Object -First 1 -ExpandProperty ExecutablePath; "
            f"if ($p) {{ Write-Output $p }}"
        )
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        out = (r.stdout or "").strip()
        return out if out else None
    except Exception:
        return None


def start_process_native(exe_path: str) -> bool:
    """
    Arranque más robusto: valida ruta, setea cwd y flags.
    """
    try:
        p = Path(exe_path)
        if not p.exists():
            log(f"start_process_missing exe_path={exe_path}")
            return False

        creation = subprocess.CREATE_NO_WINDOW
        try:
            creation |= subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        except Exception:
            pass

        subprocess.Popen(
            [str(p)],
            cwd=str(p.parent),
            creationflags=creation,
        )
        return True
    except Exception as e:
        log(f"start_process_error={e!r}")
        return False


# ============================================================
# 3) TOML + Policy helpers
# ============================================================
def find_toml_path() -> str:
    p = find_sehcontrol_toml()
    if p:
        return p
    dest = Path(os.environ.get("APPDATA", "")) / "Sehcontrol" / "config" / "Sehcontrol2.toml"
    dest.parent.mkdir(parents=True, exist_ok=True)
    return str(dest)


def pick_config_from_policy(policy: dict) -> dict:
    cfg = policy.get("config")
    if isinstance(cfg, dict) and cfg:
        return cfg
    return policy.get("sehcontrol_config") or {}


def fetch_policy_robust(base_url: str, token: str, device_uid: str) -> Optional[dict]:
    try:
        return get_policy(base_url=base_url, token=token, device_uid=device_uid)
    except ApiError as e:
        if e.status == 403 and isinstance(e.body_json, dict):
            return e.body_json
        log(f"policy_fetch_error status={e.status}")
        return None
    except Exception as e:
        log(f"policy_fetch_error={e!r}")
        return None


def apply_config_with_restart_if_needed(settings, toml_path: str, cfg: dict, reason: str) -> None:
    """
    Si sehcontrol.exe estaba abierto:
      - captura ruta real (fallback)
      - cierra
      - aplica TOML
      - reabre
    Si NO estaba abierto:
      - solo aplica TOML
    """
    if not cfg:
        return

    was_running = check_process_running_native(settings.seh_proc)

    real_exe_path = None
    if was_running:
        real_exe_path = get_executable_path_native(settings.seh_proc)

        log(f"seh_restart_flow=closing reason={reason}")
        kill_process_native(settings.seh_proc)
        exited = wait_process_exit(settings.seh_proc, timeout_s=10.0)
        log(f"seh_restart_flow=closed ok={exited} reason={reason}")
        time.sleep(0.4)

    apply_sehcontrol_policy_to_toml(toml_path, cfg)
    log(f"toml_applied reason={reason}")

    if was_running:
        exe_path = getattr(settings, "seh_exe_path", None)

        if not exe_path and real_exe_path:
            exe_path = real_exe_path
            log(f"seh_restart_flow=exe_path_fallback path={exe_path}")

        if exe_path:
            started = start_process_native(exe_path)
            log(f"seh_restart_flow=started ok={started} reason={reason}")
        else:
            log("seh_restart_flow=skip_start reason=no_exe_path")


# ============================================================
# 4) Monitors (Instant & WMI)
# ============================================================
def start_instant_monitor(settings, state_file: str, device_uid: str) -> None:
    """
    Dispara SOLO una vez por apertura:
    - Si PID nuevo aparece => 1 evento
    - Mientras siga el mismo PID => no repite
    - Cuando se cierra (pid None) => resetea y permitirá nuevo evento
    Anti-duplicado con WMI (usa last_open_event_pid/ts)
    """
    log("instant_monitor=started")

    last_pid_seen: Optional[int] = None

    while True:
        try:
            pids = get_process_pids_native(settings.seh_proc)
            pid_now = pids[0] if pids else None

            # cerrado -> reset
            if pid_now is None:
                last_pid_seen = None
                time.sleep(0.4)
                continue

            # mismo PID -> no repetir
            if last_pid_seen == pid_now:
                time.sleep(0.4)
                continue

            # PID nuevo -> evento
            last_pid_seen = pid_now
            now = time.time()

            st = load_state(state_file)
            last_pid = st.get("last_open_event_pid")
            last_ts = float(st.get("last_open_event_ts") or 0.0)

            # si WMI ya lo registró hace nada, no duplicar
            if last_pid == pid_now and (now - last_ts) < 2.0:
                log(f"instant_open_skip duplicate_of_wmi pid={pid_now}")
                time.sleep(0.4)
                continue

            save_state_merge(state_file, {"last_open_event_pid": pid_now, "last_open_event_ts": now})

            token = load_token()
            if token:
                policy = fetch_policy_robust(settings.base_url, token, device_uid)
                if policy:
                    st_to_send = load_state(state_file)
                    st_to_send["seh_pid_hint"] = pid_now
                    enforce_actions(
                        actions=policy.get("actions") or {},
                        seh_proc=settings.seh_proc,
                        state=st_to_send,
                        save_state=lambda p: save_state_merge(state_file, p),
                        trigger_type="instant",
                    )

            time.sleep(0.4)

        except Exception as e:
            log(f"instant_monitor_error={e!r}")
            time.sleep(2.0)


def start_seh_open_watcher(settings, state_file: str, device_uid: str) -> None:
    ps_cmd = (
        f"Register-WmiEvent -Class Win32_ProcessStartTrace -SourceIdentifier sehstart; "
        f"while ($true) {{ $e = Wait-Event -SourceIdentifier sehstart; "
        f"$p = $e.SourceEventArgs.NewEvent; "
        f"if ($p.ProcessName -ieq '{settings.seh_proc}') {{ Write-Output \"SEH_START $($p.ProcessID)\" }}; "
        f"Remove-Event -EventIdentifier $e.EventIdentifier }}"
    )

    def _run():
        last_fire = 0.0
        while True:
            try:
                proc = subprocess.Popen(
                    ["powershell", "-NoProfile", "-Command", ps_cmd],
                    stdout=subprocess.PIPE,
                    text=True,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                for line in iter(proc.stdout.readline, ""):
                    if "SEH_START" in line:
                        now = time.time()
                        if (now - last_fire) < 1.0:
                            continue
                        last_fire = now

                        try:
                            pid = int(line.strip().split()[-1])
                        except Exception:
                            pid = None

                        save_state_merge(state_file, {"seh_open_attempt_ts": now})
                        if pid:
                            # dedupe global (instant lo respeta)
                            save_state_merge(state_file, {"last_open_event_pid": pid, "last_open_event_ts": now})

                        token = load_token()
                        if token:
                            policy = fetch_policy_robust(settings.base_url, token, device_uid)
                            if policy:
                                enforce_actions(
                                    actions=policy.get("actions") or {},
                                    seh_proc=settings.seh_proc,
                                    state=load_state(state_file),
                                    save_state=lambda p: save_state_merge(state_file, p),
                                    trigger_type="wmi",
                                )
                proc.wait()
            except Exception as e:
                log(f"wmi_watcher_error={e!r}")
                time.sleep(5)

    threading.Thread(target=_run, daemon=True, name="wmi-watcher").start()

# ============================================================
# 5) Main Daemon Loop
# ============================================================
def run_daemon() -> None:
    ensure_dirs()
    settings, _, _ = load_settings()
    state_file = str(Path(settings.programdata_dir) / "Sehcontrol" / "agent_state.json")
    device_uid = get_or_create_device_uid()

    if not load_state(state_file).get("boot_ts"):
        save_state_merge(state_file, {"boot_ts": time.time()})

    # Monitores
    threading.Thread(
        target=start_instant_monitor,
        args=(settings, state_file, device_uid),
        daemon=True,
        name="instant-monitor",
    ).start()
    start_seh_open_watcher(settings, state_file, device_uid)

    # ---- Estado de loop
    last_fp = ""
    last_hb_ts = 0.0
    last_check = 0.0
    last_fix = 0.0

    # Evita re-aplicar por drift muy seguido
    MIN_ENFORCE_GAP = 30

    while True:
        now = time.time()  # <- define 'now' al inicio de cada iteración (evita bugs)

        try:
            token = load_token()
            policy = None

            # ------------------------------------------------------------
            # Policy online vs cache
            # ------------------------------------------------------------
            if token:
                policy = fetch_policy_robust(settings.base_url, token, device_uid)
                if policy:
                    save_policy_cache(policy)

            if not policy:
                cache = load_policy_cache()
                if cache_is_valid(cache):
                    policy = cache.get("policy")
                    log("policy_source=cache")

            if not policy:
                time.sleep(settings.poll_s)
                continue

            # ------------------------------------------------------------
            # Enforce Actions (poll) - NUNCA debe mostrar UI por poll
            # (tu actions_engine ya lo controla)
            # ------------------------------------------------------------
            actions = policy.get("actions") or {}
            enforce_actions(
                actions=actions,
                seh_proc=settings.seh_proc,
                state=load_state(state_file),
                save_state=lambda p: save_state_merge(state_file, p),
                trigger_type="poll",
            )

            # ------------------------------------------------------------
            # Apply config cuando cambia fingerprint
            # (con cierre + reabrir si estaba abierto)
            # ------------------------------------------------------------
            cfg = pick_config_from_policy(policy)
            fp_server = str(policy.get("policy_fingerprint") or config_fingerprint(policy))

            if fp_server and fp_server != last_fp:
                toml_path = find_toml_path()
                apply_config_with_restart_if_needed(
                    settings=settings,
                    toml_path=toml_path,
                    cfg=cfg,
                    reason="policy_fp_change",
                )
                last_fp = fp_server
                save_state_merge(state_file, {
                    "last_policy_fp": last_fp,
                    "last_apply_ts": now,
                })
                log(f"policy_applied fp={last_fp}")

            # ------------------------------------------------------------
            # Drift check (con el mismo helper para consistencia)
            # ------------------------------------------------------------
            if settings.enforce_s > 0 and cfg and (now - last_check) >= settings.enforce_s:
                last_check = now
                toml_path = find_toml_path()

                if drift_confirmed(toml_path, expected_from_policy(cfg)):
                    if (now - last_fix) > MIN_ENFORCE_GAP:
                        apply_config_with_restart_if_needed(
                            settings=settings,
                            toml_path=toml_path,
                            cfg=cfg,
                            reason="drift_fix",
                        )
                        last_fix = now
                        save_state_merge(state_file, {"last_drift_fix_ts": now})
                        log("drift_fixed")

            # ------------------------------------------------------------
            # Heartbeat
            # - incluye heartbeat_interval_s para que backend calcule ONLINE/OFFLINE
            # - registra OK/FAIL en el state para salud real
            # ------------------------------------------------------------
            if token and (now - last_hb_ts) >= settings.heartbeat_s:
                st_local = load_state(state_file)

                hb_payload = {
                    "device_uid": device_uid,
                    "platform": "windows",
                    "version": st_local.get("agent_version", "0.7"),
                    "agent_status": "running",
                    "sehcontrol_running": check_process_running_native(settings.seh_proc),
                    "policy_fingerprint_applied": last_fp,
                    "heartbeat_interval_s": settings.heartbeat_s,
                    "meta": {"hostname": socket.gethostname()},
                }

                try:
                    post_heartbeat(settings.base_url, token, hb_payload)
                    last_hb_ts = now
                    save_state_merge(state_file, {
                        "last_heartbeat_ok_ts": now,
                        "last_heartbeat_fail_ts": None,
                        "last_heartbeat_error": None,
                    })
                    log("heartbeat_sent")
                except Exception as e:
                    save_state_merge(state_file, {
                        "last_heartbeat_fail_ts": now,
                        "last_heartbeat_error": str(e)[:300],
                    })
                    log(f"heartbeat_error={e!r}")

        except Exception as e:
            log(f"loop_error={e!r}")
            save_state_merge(state_file, {"last_error": str(e), "error_ts": now})

        time.sleep(settings.poll_s)


if __name__ == "__main__":
    if os.name == "nt" and not is_admin():
        relaunch_as_admin()
        sys.exit(0)
    run_daemon()

