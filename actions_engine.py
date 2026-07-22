# actions_engine.py — Seh Actions Engine (NO MOLESTAR)
# Regla:
# - UI SOLO cuando el usuario abre Sehcontrol (instant/wmi)
# - o cuando el agente CIERRA Sehcontrol por política
# - NUNCA mostrar UI por poll

from __future__ import annotations

import time
import hashlib
from typing import Any, Callable

from logger import log
from seh_runtime import is_process_running, kill_process, start_sehcontrol_only
from ui_events import emit_ui_event


# ============================================================
# Helpers
# ============================================================
def _msg_hash(title: str, body: str, level: str, reason: str) -> str:
    raw = f"{title}|{body}|{level}|{reason}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _int_or_none(v: Any) -> int | None:
    try:
        return int(v) if v is not None else None
    except Exception:
        return None


def _notify_user(*, title: str, body: str, level: str, actions: dict, meta: dict) -> None:
    payload = {
        "type": "modal",
        "title": title,
        "body": body,
        "level": level,
        "actions": actions or {},
        "meta": meta or {},
    }

    path = emit_ui_event(payload)
    log(f"ui_event_emitted ok={bool(path)} path={path or 'none'}")


# ============================================================
# Main
# ============================================================
def enforce_actions(
    *,
    actions: dict,
    seh_proc: str,
    seh_exe: str,
    state: dict[str, Any],
    save_state: Callable[[dict], None],
    trigger_type: str = "poll",  # poll | instant | wmi
) -> None:
    now = time.time()

    # --------------------------------------------------------
    # 1) Política
    # --------------------------------------------------------
    allow_run = bool(actions.get("allow_run", True))
    force_close = bool(actions.get("force_close", False))
    lock_startup = bool(actions.get("lock_startup", False))
    close_app = bool(actions.get("close_app", False))  # NUEVO alias explícito
    show_message = bool(actions.get("show_message", False))

    reason = str(actions.get("reason") or "status_check").lower()

    # --------------------------------------------------------
    # 2) Estado del proceso
    # --------------------------------------------------------
    seh_running = is_process_running(seh_proc)

    # --------------------------------------------------------
    # 3) Evento de apertura (solo instant / wmi)
    # --------------------------------------------------------
    open_pid = _int_or_none(state.get("last_open_event_pid"))
    open_ts = float(state.get("last_open_event_ts") or 0.0)

    last_notified_open_pid = _int_or_none(state.get("last_notified_open_pid"))
    last_notified_open_ts = float(state.get("last_notified_open_ts") or 0.0)

    opened_now = False

    if trigger_type in ("instant", "wmi"):
        # Solo consideramos apertura "reciente"
        if open_pid and open_ts and (now - open_ts) <= 5.0:
            # Dedupe por PID+timestamp (una vez por apertura)
            if open_pid != last_notified_open_pid or (open_ts - last_notified_open_ts) > 1.0:
                opened_now = True

    # --------------------------------------------------------
    # 4) Enforzar cierre si la política lo requiere
    # --------------------------------------------------------
    must_close = seh_running and (not allow_run or force_close or lock_startup or close_app)
    was_killed = False

    if must_close:
        log(f"kill_enforce proc={seh_proc} reason={reason}")

        # Política explícita: matar TODAS las instancias de sehcontrol.exe
        if kill_process(seh_proc):
            was_killed = True
            seh_running = False

    # --------------------------------------------------------
    # 4b) Auto-arranque (ensure_running)
    # --------------------------------------------------------
    ensure_running = bool(actions.get("ensure_running", False))

    if ensure_running and not must_close and not seh_running:
        log(f"ensure_running_start proc={seh_proc} exe={seh_exe!r}")
        try:
            start_sehcontrol_only(seh_exe)
        except Exception as e:
            log(f"ensure_running_start_error err={e!r}")

    # --------------------------------------------------------
    # 5) UI — NO MOLESTAR
    # --------------------------------------------------------
    # UI solo si:
    # - Matamos el proceso (por política)
    # - Usuario abrió Sehcontrol (instant/wmi) y backend pidió show_message
    should_notify = was_killed or (opened_now and show_message)

    if should_notify:
        title = str(actions.get("message_title") or "Sehcontrol")
        body = str(actions.get("message_body") or "El servicio requiere su atención.")
        level = str(actions.get("message_level") or "info")

        log(
            "ui_notify "
            f"reason={reason} trigger={trigger_type} "
            f"opened_now={opened_now} show_message={show_message} "
            f"killed={was_killed} pid={open_pid}"
        )

        _notify_user(
            title=title,
            body=body,
            level=level,
            actions={**actions, "reason": reason},
            meta={
                "reason": reason,
                "trigger": trigger_type,
                "opened_now": opened_now,
                "killed": was_killed,
                "pid": open_pid,
                "open_ts": open_ts,
            },
        )

        # Registrar UI emitida
        save_state(
            {
                "last_message_hash": _msg_hash(title, body, level, reason),
                "last_message_ts": now,
                "last_ui_any_ts": now,
            }
        )

        # Consumir evento de apertura (evitar repetir por mismo PID)
        if opened_now and open_pid and open_ts:
            save_state(
                {
                    "last_notified_open_pid": open_pid,
                    "last_notified_open_ts": open_ts,
                }
            )

    # --------------------------------------------------------
    # 6) Guardar estado mínimo
    # --------------------------------------------------------
    save_state(
        {
            "last_seen_seh_running": seh_running,
            "last_reason_seen": reason,
        }
    )
