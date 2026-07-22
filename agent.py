# ============================================================
# agent.py
# Servicio/daemon (Session 0 / SYSTEM) para Sehcontrol
#
# Diseño:
# - NO polling de ventana: reacciona a IPC del ui_helper (agent_events)
# - Poll normal: policy / heartbeat / drift cada poll_s
# - Sin WMI
# - Dedupe por PID (una vez por apertura real)
# - UI Register: si no hay token emite modal SOLO cuando el usuario abre Sehcontrol
# - NO mostrar UI por poll
# - ✅ Ignorar eventos IPC viejos (TTL)
# - ✅ Debounce cuando pid=None (eventos “raros”)
# - ✅ Blindaje NO-UI en poll (aunque actions_engine se equivoque)
# ============================================================

from __future__ import annotations

import ctypes
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional, Any

from logger import log
from config import load_settings
from api_client import ApiError, get_policy, post_heartbeat

from agent_state import load_state, save_state_merge
from actions_engine import enforce_actions
from commands_engine import process_commands

from device import get_or_create_device_uid
from policy_cache import save_policy_cache, load_policy_cache, cache_is_valid

from sehcontrol_config import apply_sehcontrol_policy_to_toml
from sehcontrol_config import find_sehcontrol_toml

from toml_drift import expected_from_policy, drift_confirmed, config_fingerprint
from state import TOKEN_FILE, ensure_dirs, read_json

from ui_events import (
    emit_register_modal,
    list_agent_events,
    read_event,
    consume_event,
    agent_events_dir,
)

# ============================================================
# 0) Debug helper
# ============================================================

def dbg(msg: str) -> None:
    # Activa si quieres:
    # if (os.environ.get("SEHCONTROL_DEBUG") or "").strip() != "1":
    #     return
    log(f"DEBUG {msg}")


# ============================================================
# ✅ Constantes anti-spam / TTL
# ============================================================

SEH_OPEN_DEDUPE_S = 600          # 10 min (mismo PID)
SEH_OPEN_NO_PID_DEBOUNCE_S = 10  # 10 s (cuando viene pid=None)
IPC_EVENT_TTL_S = 30             # 30 s (eventos viejos se descartan)


# ============================================================
# 1) Contexto Windows
# ============================================================

def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def running_as_service_like() -> bool:
    """
    True si parece Session 0 o usuario SYSTEM.
    """
    try:
        user = (os.environ.get("USERNAME") or "").lower()
        if user == "system":
            return True

        sid = ctypes.c_uint()
        ok = ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(sid))
        return bool(ok) and sid.value == 0
    except Exception:
        return False


def relaunch_as_admin() -> None:
    params = " ".join([f'"{a}"' for a in sys.argv])
    ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, params, None, 1)


def log_agent_context() -> None:
    try:
        sid = ctypes.c_uint()
        ok = ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(sid))
        log(
            f"agent_context user={os.environ.get('USERNAME')} "
            f"session={(sid.value if ok else 'unknown')} "
            f"admin={is_admin()} service_like={running_as_service_like()}"
        )
    except Exception as e:
        log(f"agent_context_error={e!r}")


# ============================================================
# 2) Token
# ============================================================

def load_token() -> Optional[str]:
    """
    Lee token desde TOKEN_FILE.
    """
    try:
        try:
            dbg(f"TOKEN_FILE={TOKEN_FILE} exists={Path(TOKEN_FILE).exists()}")
        except Exception:
            pass

        data = read_json(TOKEN_FILE)
        tok = None
        if isinstance(data, dict):
            tok = data.get("token") or data.get("access_token") or data.get("jwt")
        return tok.strip() if isinstance(tok, str) and tok.strip() else None
    except Exception as e:
        dbg(f"load_token_error={e!r}")
        return None


# ============================================================
# 3) Normalización y helpers de POLICY
# ============================================================

def extract_actions(policy: Any) -> dict:
    """
    Según SPEC: actions está en policy["actions"].
    Dejamos fallback por compatibilidad.
    """
    if not isinstance(policy, dict):
        return {}

    v = policy.get("actions")
    if isinstance(v, dict) and v:
        return v

    for k in ("scheduled_actions", "tasks", "jobs", "programadas", "actions_scheduled"):
        v = policy.get(k)
        if isinstance(v, dict) and v:
            return v

    v = (policy.get("policy") or {}).get("actions")
    if isinstance(v, dict) and v:
        return v

    return {}


def extract_commands(policy: Any) -> list[dict]:
    """
    SPEC: policy["commands"] es siempre un array (vacío si no hay nada).
    """
    if not isinstance(policy, dict):
        return []

    v = policy.get("commands")
    return v if isinstance(v, list) else []


def pick_config_from_policy(policy: dict) -> dict:
    """
    SPEC:
      - aplicar solo "config"
      - si no existe, usar "sehcontrol_config" (legacy)
    """
    if not isinstance(policy, dict):
        return {}
    return policy.get("config") or policy.get("sehcontrol_config") or {}


def policy_fingerprint_from(policy: dict) -> str:
    """
    SPEC: policy["policy_fingerprint"] es el identificador principal.
    """
    if not isinstance(policy, dict):
        return ""
    fp = policy.get("policy_fingerprint")
    return str(fp).strip() if fp else ""


def fetch_policy(settings, token: str, device_uid: str) -> Optional[dict]:
    try:
        return get_policy(base_url=settings.base_url, token=token, device_uid=device_uid)
    except ApiError as e:
        # ✅ Tratamos 403 y 404 como respuestas "válidas" si traen JSON
        if e.status in (403, 404) and isinstance(e.body_json, dict):
            return e.body_json
        log(f"policy_fetch_error status={e.status} reason={e.reason!r}")
        return None
    except Exception as e:
        log(f"policy_fetch_error={e!r}")
        return None


# ============================================================
# 4) UI Register (sin token) — SOLO en seh_open (NO por poll)
# ============================================================

def _register_body(panel_url: str) -> str:
    panel_url = (panel_url or "").strip()
    base = (
        "Este equipo aún no está registrado (no hay token).\n\n"
        "Ingresa tu código PAIR para vincular el dispositivo.\n"
    )
    if panel_url:
        base += "\nSi no tienes uno, entra a tu panel y genera el código."
    return base


def request_register_modal(state_file: str, reason: str, panel_url: str) -> None:
    """
    Emite un modal de registro cuando falta token.
    Regla: SOLO cuando el usuario abre Sehcontrol (seh_open_*).
    """
    if not reason.startswith("seh_open"):
        dbg(f"register_modal_skip reason={reason} (ui_not_allowed_on_poll)")
        return

    dbg(f"NO_TOKEN -> requesting register modal reason={reason}")
    out = emit_register_modal(body=_register_body(panel_url))
    dbg(f"register_modal_emit out={out!r} reason={reason}")

    save_state_merge(
        state_file,
        {
            "last_register_modal_ts": time.time(),
            "last_register_modal_reason": reason,
            "last_register_modal_out": out,
        },
    )


# ============================================================
# 5) Procesos – sehcontrol.exe SOLO sesión usuario (heartbeat)
# ============================================================

def get_sehcontrol_user_processes(exe_name: str) -> list[dict]:
    """
    Retorna instancias de sehcontrol.exe SOLO en sesión usuario (Session > 0)
    """
    try:
        out = subprocess.check_output(
            ["tasklist", "/FI", f"IMAGENAME eq {exe_name}", "/FO", "CSV", "/NH"],
            creationflags=subprocess.CREATE_NO_WINDOW,
        ).decode("latin-1", errors="ignore")

        procs: list[dict] = []
        for line in out.splitlines():
            parts = [p.strip().strip('"') for p in line.split(",")]
            if len(parts) >= 4:
                session = int(parts[3])
                if session > 0:
                    procs.append({"pid": int(parts[1]), "session": session})
        return procs
    except Exception:
        return []


def sehcontrol_running_user(exe_name: str) -> bool:
    return len(get_sehcontrol_user_processes(exe_name)) > 0


def kill_pid(pid: int) -> bool:
    """
    Mata un proceso por PID (Windows) de forma inmediata.
    """
    try:
        res = subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        ok = (res.returncode == 0)
        log(
            f"taskkill_pid pid={pid} ok={ok} rc={res.returncode} "
            f"out={res.stdout.strip()!r} err={res.stderr.strip()!r}"
        )
        return ok
    except Exception as e:
        log(f"taskkill_pid_error pid={pid} err={e!r}")
        return False


# ============================================================
# 6) Config TOML (apply + drift)
# ============================================================

def find_toml_path() -> str:
    p = find_sehcontrol_toml()
    if p:
        return p
    dest = Path(os.environ.get("APPDATA", "")) / "Sehcontrol" / "config" / "Sehcontrol2.toml"
    dest.parent.mkdir(parents=True, exist_ok=True)
    return str(dest)


def apply_config(cfg: dict, reason: str) -> None:
    if not cfg:
        return
    toml_path = find_toml_path()
    apply_sehcontrol_policy_to_toml(toml_path, cfg)
    log(f"toml_applied reason={reason} toml={toml_path!r}")


# ============================================================
# 7) Trigger seh_open (por IPC) — SOLO 1 vez por PID
# ============================================================

def handle_seh_open_trigger(
    settings,
    state_file: str,
    device_uid: str,
    meta: Optional[dict] = None,
) -> None:
    """
    Cada vez que el usuario abre Sehcontrol:
      - dedupe por PID
      - si flag needs_pair => abrir modal y salir
      - si no hay token => modal registro y salir
      - con token => policy/actions + enforce instant
      - SOLO cerrar sehcontrol.exe si policy/actions lo indican
    """
    meta = meta or {}
    now = time.time()

    # PID desde payload
    pid: Optional[int]
    try:
        pid = int(meta.get("pid")) if meta.get("pid") is not None else None
    except Exception:
        pid = None

    st = load_state(state_file)

    # ✅ Debounce si viene sin PID (eventos repetidos “raros”)
    last_any_ts = float(st.get("last_seh_open_any_ts") or 0.0)
    if pid is None and (now - last_any_ts) < SEH_OPEN_NO_PID_DEBOUNCE_S:
        dbg(f"seh_open_trigger_skip no_pid debounce age={(now-last_any_ts):.1f}s meta={meta}")
        return

    # Dedupe por PID (si hay PID)
    last_pid = st.get("last_seh_open_pid_processed")
    last_pid_ts = float(st.get("last_seh_open_pid_processed_ts") or 0.0)

    if pid is not None and last_pid == pid and (now - last_pid_ts) < SEH_OPEN_DEDUPE_S:
        dbg(f"seh_open_trigger_skip same_pid pid={pid} age={(now-last_pid_ts):.1f}s meta={meta}")
        return

    # Marcar procesado
    save_state_merge(
        state_file,
        {
            "last_seh_open_any_ts": now,  # ✅
            "last_seh_open_pid_processed": pid,
            "last_seh_open_pid_processed_ts": now,
            "last_seh_open_trigger_meta": meta,
            "last_seh_open_trigger_ts": now,
            "last_open_event_pid": pid,
            "last_open_event_ts": now,
        },
    )

    log(f"seh_open_trigger meta={meta}")

    # ------------------------------------------------------------------
    # 0) Si el poll marcó needs_pair => SOLO abrir modal PAIR y salir
    # ------------------------------------------------------------------
    try:
        st2 = load_state(state_file)
        if st2.get("needs_pair"):
            title2 = str(st2.get("needs_pair_title") or "Sehcontrol - Registro requerido")
            body2 = str(st2.get("needs_pair_body") or "Este equipo aún no está registrado.")

            out = emit_register_modal(title=title2, body=body2)
            log(f"seh_open_pair_from_flag=1 out={out!r}")

            save_state_merge(state_file, {
                "needs_pair": False,
                "needs_pair_reason": "",
                "needs_pair_title": "",
                "needs_pair_body": "",
            })
            return
    except Exception as e:
        log(f"seh_open_pair_from_flag_error err={e!r}")

    # ------------------------------------------------------------------
    # 1) Token: si no hay => modal registro y salir
    # ------------------------------------------------------------------
    token = load_token()
    dbg(f"seh_open token_present={bool(token)}")

    if not token:
        request_register_modal(state_file, reason="seh_open_no_token", panel_url=settings.panel_url)
        return

    # ------------------------------------------------------------------
    # 2) Con token: traer policy (fresh o cache)
    # ------------------------------------------------------------------
    policy = fetch_policy(settings, token, device_uid)
    dbg(f"seh_open policy_present={bool(policy)}")

    if policy:
        save_policy_cache(policy)

    if not policy:
        cache = load_policy_cache()
        if cache_is_valid(cache):
            policy = cache.get("policy")
            log("seh_open policy_source=cache")

    if not isinstance(policy, dict):
        dbg("seh_open no_policy -> return")
        return

    # ------------------------------------------------------------------
    # 3) Actions y decisión de cierre
    # ------------------------------------------------------------------
    actions = extract_actions(policy)
    if not isinstance(actions, dict):
        actions = {}

    dbg(f"seh_open actions_keys={list(actions.keys())}")

    force_close = bool(actions.get("force_close"))
    lock_startup = bool(actions.get("lock_startup"))

    allow_run = actions.get("allow_run")
    if allow_run is None:
        allow_run = True  # default seguro

    should_close = force_close or lock_startup or (allow_run is False)

    dbg(
        "seh_open decision "
        f"allow_run={allow_run} force_close={force_close} lock_startup={lock_startup} -> should_close={should_close}"
    )

    # ------------------------------------------------------------------
    # 4) Enforce instant
    # ------------------------------------------------------------------
    try:
        dbg("enforce ENTER trigger=instant")
        enforce_actions(
            actions=actions,
            seh_proc=settings.seh_proc,
            seh_exe=settings.seh_exe,
            state=load_state(state_file),
            save_state=lambda p: save_state_merge(state_file, p),
            trigger_type="instant",
        )
        dbg("enforce EXIT trigger=instant")
    except Exception as e:
        dbg(f"enforce ERROR trigger=instant err={e!r}")

    # ------------------------------------------------------------------
    # 5) SOLO si toca cerrar
    # ------------------------------------------------------------------
    if not should_close:
        log(f"seh_open_allow_run pid={pid} exe={settings.seh_proc!r}")
        return

    closed = False
    if pid is not None:
        closed = kill_pid(pid)

    if not closed:
        try:
            res = subprocess.run(
                ["taskkill", "/IM", settings.seh_proc, "/T", "/F"],
                capture_output=True,
                text=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            ok = (res.returncode == 0)
            log(
                f"taskkill_name exe={settings.seh_proc!r} ok={ok} rc={res.returncode} "
                f"out={res.stdout.strip()!r} err={res.stderr.strip()!r}"
            )
        except Exception as e:
            log(f"taskkill_name_error exe={settings.seh_proc!r} err={e!r}")


# ============================================================
# 8) IPC listener (agent_events)
# ============================================================

def _payload_ts(payload: dict) -> Optional[float]:
    """
    ✅ Lee timestamp de payload (si ui_helper lo manda).
    Acepta: ts | event_ts | created_ts
    """
    for k in ("ts", "event_ts", "created_ts"):
        if k in payload:
            try:
                return float(payload.get(k))
            except Exception:
                return None
    return None


def start_ipc_listener(settings, state_file: str, device_uid: str) -> None:
    r"""
    Escucha ProgramData\Sehcontrol\ipc\agent_events
    Eventos esperados:
      { "type": "sehcontrol_window_open", "payload": {...} }
    """
    log("ipc_listener=started")
    try:
        log(f"ipc_listener_agent_dir={agent_events_dir()}")
    except Exception:
        pass

    while True:
        try:
            events = list_agent_events()
            for p in events:
                try:
                    data = read_event(p)
                    if not isinstance(data, dict):
                        consume_event(p)
                        continue

                    etype = (data.get("type") or data.get("event") or "").strip()
                    payload = data.get("payload") if isinstance(data.get("payload"), dict) else {}

                    # ✅ Ignorar eventos viejos (cache en ProgramData)
                    now = time.time()
                    ts = _payload_ts(payload)
                    if ts is not None and (now - ts) > IPC_EVENT_TTL_S:
                        dbg(f"ipc_skip_old_event age={(now-ts):.1f}s file={getattr(p,'name',p)!r}")
                        consume_event(p)
                        continue

                    if etype == "sehcontrol_window_open":
                        handle_seh_open_trigger(settings, state_file, device_uid, meta=payload)

                    consume_event(p)

                except Exception as e:
                    log(f"ipc_event_error file={p} err={e!r}")
                    try:
                        consume_event(p)
                    except Exception:
                        pass

            time.sleep(0.3)

        except Exception as e:
            log(f"ipc_listener_error={e!r}")
            time.sleep(2)


# ============================================================
# 9) Main Loop (poll normal: policy/heartbeat/drift)
#     Regla NO MOLESTAR: NO mostrar UI por poll.
# ============================================================

def run_daemon() -> None:
    ensure_dirs()
    settings, _, _ = load_settings()

    state_file = str(Path(settings.programdata_dir) / "Sehcontrol" / "agent_state.json")
    device_uid = get_or_create_device_uid()

    log_agent_context()

    if not load_state(state_file).get("boot_ts"):
        save_state_merge(state_file, {"boot_ts": time.time()})

    # Listener IPC (seh_open viene por aquí)
    threading.Thread(
        target=start_ipc_listener,
        args=(settings, state_file, device_uid),
        daemon=True,
        name="sehcontrol-ipc-listener",
    ).start()

    last_hb_ts = 0.0
    last_check = 0.0
    last_fix = 0.0
    MIN_ENFORCE_GAP = 30

    while True:
        now = time.time()
        try:
            token = load_token()
            dbg(f"poll token_present={bool(token)}")

            # Sin token => NO UI aquí (NO MOLESTAR)
            if not token:
                time.sleep(settings.poll_s)
                continue

            policy = fetch_policy(settings, token, device_uid)
            dbg(f"poll policy_present={bool(policy)}")

            if policy:
                save_policy_cache(policy)

            if not policy:
                cache = load_policy_cache()
                if cache_is_valid(cache):
                    policy = cache.get("policy")
                    log("poll policy_source=cache")

            if not isinstance(policy, dict):
                dbg("poll no_policy -> sleep")
                time.sleep(settings.poll_s)
                continue

            # ========================================================
            # 0) Manejo "registro requerido" (SIN UI EN POLL)
            # ========================================================
            reason = str(policy.get("reason") or "").strip().lower()

            if reason in ("device_not_found", "unregistered", "no_device", "not_registered"):
                actions0 = extract_actions(policy) if isinstance(policy, dict) else {}
                title0 = str(actions0.get("message_title") or "Sehcontrol - Registro requerido")
                body0 = str(actions0.get("message_body") or (
                    "Este equipo aún no está registrado.\n\n"
                    "Genere un código PAIR en el panel para vincularlo."
                ))

                save_state_merge(state_file, {
                    "needs_pair": True,
                    "needs_pair_reason": reason,
                    "needs_pair_title": title0,
                    "needs_pair_body": body0,
                    "needs_pair_ts": now,
                })

                dbg(f"poll mark_needs_pair=1 reason={reason!r}")
                time.sleep(settings.poll_s)
                continue
            else:
                st_clear = load_state(state_file)
                if st_clear.get("needs_pair"):
                    save_state_merge(state_file, {
                        "needs_pair": False,
                        "needs_pair_reason": "",
                    })

            # 1) enforce actions (poll) — ✅ blindaje NO-UI aquí
            actions = extract_actions(policy)
            if not isinstance(actions, dict):
                actions = {}

            # ✅ Eliminar claves de UI en poll para evitar spam
            for k in (
                "show_message",
                "message_title",
                "message_body",
                "message_level",
                "notify_before_days",
                "days_left",
            ):
                actions.pop(k, None)

            try:
                dbg("enforce ENTER trigger=poll")
                enforce_actions(
                    actions=actions,
                    seh_proc=settings.seh_proc,
                    seh_exe=settings.seh_exe,
                    state=load_state(state_file),
                    save_state=lambda p: save_state_merge(state_file, p),
                    trigger_type="poll",
                )
                dbg("enforce EXIT trigger=poll")
            except Exception as e:
                dbg(f"enforce ERROR trigger=poll err={e!r}")

            # 1b) canal de comandos bajo demanda (panel -> agente)
            commands = extract_commands(policy)
            if commands:
                st_cmds = load_state(state_file)
                done_map = st_cmds.get("commands_done") or {}
                ack_queue = st_cmds.get("command_ack_queue") or {}

                done_map, new_acks = process_commands(
                    commands, settings.seh_proc, settings.seh_exe, done_map
                )

                for a in new_acks:
                    ack_queue[str(a["id"])] = a

                save_state_merge(
                    state_file,
                    {"commands_done": done_map, "command_ack_queue": ack_queue},
                )

            # 2) aplicar config SOLO si cambió fingerprint
            cfg = pick_config_from_policy(policy)

            fp = policy_fingerprint_from(policy)
            if not fp and cfg:
                fp = config_fingerprint(cfg)

            st = load_state(state_file)
            applied_fp = str(st.get("applied_policy_fp") or "")

            if fp and fp != applied_fp:
                apply_config(cfg, "policy_fp_change")
                save_state_merge(state_file, {"applied_policy_fp": fp, "last_apply_ts": now})

            # 3) drift enforcement
            if settings.enforce_s > 0 and cfg and (now - last_check) >= settings.enforce_s:
                last_check = now
                toml_path = find_toml_path()
                if drift_confirmed(toml_path, expected_from_policy(cfg)):
                    if (now - last_fix) > MIN_ENFORCE_GAP:
                        apply_config(cfg, "drift_fix")
                        last_fix = now

            # 4) heartbeat
            if (now - last_hb_ts) >= settings.heartbeat_s:
                st2 = load_state(state_file)
                applied_fp2 = str(st2.get("applied_policy_fp") or "")
                ack_queue = st2.get("command_ack_queue") or {}

                hb = {
                    "device_uid": device_uid,
                    "platform": "windows",
                    "agent_status": "running",
                    "sehcontrol_running": sehcontrol_running_user(settings.seh_proc),
                    "policy_fingerprint_applied": applied_fp2,
                    "meta": {"hostname": socket.gethostname()},
                }

                if ack_queue:
                    hb["command_results"] = [
                        {
                            "id": int(k),
                            "status": v.get("status"),
                            **({"detail": v["detail"]} if v.get("detail") else {}),
                        }
                        for k, v in ack_queue.items()
                    ]

                post_heartbeat(settings.base_url, token, hb)
                last_hb_ts = now
                log("heartbeat_sent")

                if ack_queue:
                    save_state_merge(state_file, {"command_ack_queue": {}})

        except Exception as e:
            log(f"loop_error={e!r}")

        time.sleep(settings.poll_s)


# ============================================================
# 10) Entry point
# ============================================================

if __name__ == "__main__":
    if os.name == "nt":
        # Si NO es servicio y NO es admin => relanza (modo consola)
        if not running_as_service_like() and not is_admin():
            relaunch_as_admin()
            sys.exit(0)

    run_daemon()
