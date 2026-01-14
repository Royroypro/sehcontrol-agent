# actions_engine.py — Seh Actions Engine (NO MOLESTAR)
# Regla: SOLO mostrar UI cuando el usuario abre Sehcontrol (instant/wmi),
# o cuando el agente mata Sehcontrol por política (force_close / lock / deny).
# NUNCA mostrar por poll, NUNCA usar fallback sin PID (para evitar bucles).

from __future__ import annotations

import time
import hashlib
from typing import Any, Callable

from logger import log
from seh_runtime import is_process_running, kill_process
from ui_pair import can_show_ui

try:
    from ui_modal_ctk import show_modal as _ctk_show_modal
except Exception:
    _ctk_show_modal = None


# ============================================================
# Helpers
# ============================================================
def _msg_hash(title: str, body: str, level: str, reason: str) -> str:
    return hashlib.sha256(f"{title}|{body}|{level}|{reason}".encode("utf-8")).hexdigest()


def _int_or_none(v: Any) -> int | None:
    try:
        return int(v) if v is not None else None
    except Exception:
        return None


def _show_message_modal(title: str, body: str, level: str, actions: dict) -> None:
    if not can_show_ui() or _ctk_show_modal is None:
        return
    try:
        _ctk_show_modal(title=title, body=body, level=level, actions=actions)
    except Exception as e:
        log(f"ui_error={e!r}")


# ============================================================
# Main
# ============================================================
def enforce_actions(
    *,
    actions: dict,
    seh_proc: str,
    state: dict[str, Any],
    save_state: Callable[[dict], None],
    trigger_type: str = "poll",  # "poll" | "instant" | "wmi"
) -> None:
    now = time.time()

    # ------------------------------------------------------------
    # 1) Política
    # ------------------------------------------------------------
    allow_run = bool(actions.get("allow_run", True))
    force_close = bool(actions.get("force_close", False))
    lock_startup = bool(actions.get("lock_startup", False))
    reason = str(actions.get("reason") or "status_check").lower()

    # ------------------------------------------------------------
    # 2) Estado proceso
    # ------------------------------------------------------------
    seh_running = is_process_running(seh_proc)

    # ------------------------------------------------------------
    # 3) Evento "opened_now" (SOLO con PID válido y SOLO en instant/wmi)
    #
    # El agente debe setear:
    #   state["last_open_event_pid"]
    #   state["last_open_event_ts"]
    #
    # Dedupe:
    #   state["last_notified_open_pid"]
    #   state["last_notified_open_ts"]
    #
    # Importante: SIN FALLBACK si no hay PID (evita bucles por WMI ruidoso)
    # ------------------------------------------------------------
    open_pid = _int_or_none(state.get("last_open_event_pid"))
    open_ts = float(state.get("last_open_event_ts") or 0.0)

    last_notified_open_pid = _int_or_none(state.get("last_notified_open_pid"))
    last_notified_open_ts = float(state.get("last_notified_open_ts") or 0.0)

    opened_now = False
    if trigger_type in ("instant", "wmi"):
        if open_pid and open_ts and (now - open_ts) < 5.0:
            if open_pid != last_notified_open_pid or (open_ts - last_notified_open_ts) > 1.0:
                opened_now = True

    # ------------------------------------------------------------
    # 4) Aplicar cierre si la política lo requiere
    # ------------------------------------------------------------
    must_close = seh_running and (not allow_run or force_close or lock_startup)
    was_killed = False

    if must_close:
        log(f"kill_enforce proc={seh_proc} reason={reason}")
        if kill_process(seh_proc):
            was_killed = True
            seh_running = False

        # ------------------------------------------------------------
    # 5) UI (NO MOLESTAR)
    # - SOLO si el usuario abrió (opened_now) Y el backend permite (show_message=true)
    # - o si matamos el proceso (was_killed)  -> siempre avisar bloqueo
    # - NUNCA por poll
    # ------------------------------------------------------------
    show_message = bool(actions.get("show_message", False))
    should_popup = bool(was_killed or (opened_now and show_message))

    if should_popup:
        title = str(actions.get("message_title") or "Sehcontrol")
        body = str(actions.get("message_body") or "El servicio requiere su atención.")
        level = str(actions.get("message_level") or "info")

        log(
            f"ui_display reason={reason} trigger={trigger_type} "
            f"opened_now={opened_now} show_message={show_message} killed={was_killed} pid={open_pid}"
        )

        _show_message_modal(title, body, level, actions)

        # Registrar UI mostrada
        save_state({
            "last_message_hash": _msg_hash(title, body, level, reason),
            "last_message_ts": now,
            "last_ui_any_ts": now,
        })

        # Consumir evento de apertura (para no repetir por el mismo PID)
        if opened_now and open_pid and open_ts:
            save_state({
                "last_notified_open_pid": open_pid,
                "last_notified_open_ts": open_ts,
            })

    # ------------------------------------------------------------
    # 6) Guardar estado mínimo
    # ------------------------------------------------------------
    save_state({
        "last_seen_seh_running": seh_running,
        "last_reason_seen": reason,
    })
