# ============================================================
# ui_helper.py
# Responsabilidad:
# 1) Consumir eventos UI (ProgramData\Sehcontrol\ipc\ui_events)
# 2) Mostrar modales (ui_modal_ctk.show_modal)
# 3) Abrir PAIR (ui_pair.show_pair_window) cuando el backend lo pide
# 4) Detectar apertura real de Sehcontrol (WinEventHook) y avisar al AGENTE
#    -> Escribe eventos en ProgramData\Sehcontrol\ipc\agent_events
#
# Reglas (NO MOLESTAR):
# - El UI Helper solo muestra UI cuando recibe un evento UI o cuando abre el formulario PAIR.
# - El polling del agente NO debe abrir UI.
# ============================================================

from __future__ import annotations

# ============================================================
# 0) Imports
# ============================================================
import os
import json
import time
import uuid
import threading
import ctypes
from ctypes import wintypes
from pathlib import Path
from typing import Any, Optional
import webbrowser

from logger import log
from ui_events import list_events, read_event, consume_event
from ui_pair import show_pair_window

# ============================================================
# 0.1) Modal backend UI
# ============================================================
try:
    from ui_modal_ctk import show_modal
except Exception as e:
    show_modal = None
    log(f"ui_modal_import_error={e!r}")

# ============================================================
# 0.2) Emisor IPC oficial hacia el agente (si existe)
# ============================================================
try:
    from ui_events import emit_agent_event as _emit_agent_event  # type: ignore
except Exception:
    _emit_agent_event = None
    log("ui_helper: emit_agent_event not available, using fallback")

# ============================================================
# 0.3) Settings + PairUIConfig
# ============================================================
try:
    from config import load_settings  # type: ignore
except Exception as e:
    load_settings = None
    log(f"ui_helper_load_settings_import_error={e!r}")

try:
    from ui_pair import PairUIConfig  # type: ignore
except Exception:
    PairUIConfig = None  # type: ignore
    log("ui_helper: PairUIConfig not available")


# ============================================================
# 1) IPC emit fallback (si ui_events no tiene emit_agent_event)
# ============================================================
def _agent_ipc_dir() -> Path:
    pd = os.environ.get("PROGRAMDATA") or r"C:\ProgramData"
    return Path(pd) / "Sehcontrol" / "ipc" / "agent_events"


def _emit_event_fallback(event_type: str, payload: dict) -> str:
    ipc_dir = _agent_ipc_dir()
    ipc_dir.mkdir(parents=True, exist_ok=True)

    data = {
        "id": str(uuid.uuid4()),
        "type": event_type,
        "payload": payload,
        "ts": time.time(),
    }

    fname = f"{int(time.time() * 1000)}_{data['id']}.json"
    p = ipc_dir / fname
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return str(p)


def emit_ipc_event(event_type: str, payload: dict) -> None:
    """
    Envía evento al AGENTE:
    - Usa emisor oficial si existe
    - Si falla, escribe archivo JSON fallback
    """
    try:
        if callable(_emit_agent_event):
            out = _emit_agent_event(event_type, payload)
            log(f"ui_helper_emit_event type={event_type!r} out={out!r}")
            return
    except Exception as e:
        log(f"ui_helper_emit_event_error type={event_type!r} err={e!r}")

    try:
        out = _emit_event_fallback(event_type, payload)
        log(f"ui_helper_emit_event_fallback type={event_type!r} out={out!r}")
    except Exception as e:
        log(f"ui_helper_emit_event_fallback_error type={event_type!r} err={e!r}")


# ============================================================
# 2) Settings helper
# ============================================================
def _safe_load_settings() -> tuple[Optional[Any], Optional[str], Optional[str]]:
    """
    Retorna (settings, hmac_secret, source)
    load_settings() -> (Settings, hmac_secret, source)
    """
    if not callable(load_settings):
        return None, None, None
    try:
        settings, hmac_secret, source = load_settings()
        if hmac_secret:
            log(f"ui_helper_settings base_url={getattr(settings,'base_url',None)!r} secret_len={len(hmac_secret)} source={source!r}")
        else:
            log(f"ui_helper_settings base_url={getattr(settings,'base_url',None)!r} secret=None source={source!r}")
        return settings, hmac_secret, source
    except Exception as e:
        log(f"ui_helper_load_settings_error={e!r}")
        return None, None, None


def _panel_url_from_settings() -> str:
    try:
        if callable(load_settings):
            settings, _, _ = load_settings()
            url = (getattr(settings, "panel_url", "") or "").strip()
            if url:
                return url
    except Exception:
        pass
    return "https://sehcontrol.sehuacho.com/panel_cliente"


# ============================================================
# 3) Abrir PAIR
# ============================================================
def _open_pair_form(title: str, body: str) -> bool:
    """
    Abre el formulario PAIR. Retorna True si se intentó abrir, False si no existe.
    """
    if show_pair_window is None:
        return False

    try:
        settings, hmac_secret, _ = _safe_load_settings()

        # Si no hay secret, avisar (para evitar bad_signature)
        sec = (hmac_secret or "").strip()
        if not sec:
            if show_modal is not None:
                show_modal(
                    title="Sehcontrol - Configuración incompleta",
                    body=(
                        "Falta configurar el SEH_AGENT_SECRET.\n\n"
                        "Configúralo y vuelve a intentar la vinculación."
                    ),
                    level="danger",
                    actions={},
                )
            return True

        # Si tenemos PairUIConfig + settings, mejor
        if PairUIConfig is not None and settings is not None:
            cfg = PairUIConfig(
                base_url=getattr(settings, "base_url", "").strip(),
                hmac_secret=sec,
                seh_exe=getattr(settings, "seh_exe", None),
                panel_url=getattr(settings, "panel_url", _panel_url_from_settings()),
            )
            log("ui_pair_open=1")
            show_pair_window(cfg=cfg, title=title, body=body)
            return True

        # Fallback simple
        log("ui_pair_open=fallback_no_cfg")
        try:
            show_pair_window(title=title, body=body)  # type: ignore
        except TypeError:
            show_pair_window()  # type: ignore
        return True

    except Exception as e:
        log(f"ui_pair_open_error err={e!r}")
        if show_modal is not None:
            show_modal(
                title="Sehcontrol - Error",
                body=f"No se pudo abrir el formulario de vinculación.\n\nDetalle: {e!r}",
                level="danger",
                actions={},
            )
        return False


# ============================================================
# 4) WinEventHook (detectar ventana real de sehcontrol.exe)
# ============================================================
IS_WINDOWS = os.name == "nt"

if IS_WINDOWS:
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    psapi = ctypes.windll.psapi

    WINEVENT_OUTOFCONTEXT = 0x0000

    EVENT_OBJECT_CREATE = 0x8000
    EVENT_OBJECT_SHOW = 0x8002
    EVENT_SYSTEM_FOREGROUND = 0x0003

    OBJID_WINDOW = 0
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

    GetWindowThreadProcessId = user32.GetWindowThreadProcessId
    GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    GetWindowThreadProcessId.restype = wintypes.DWORD

    OpenProcess = kernel32.OpenProcess
    OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    OpenProcess.restype = wintypes.HANDLE

    CloseHandle = kernel32.CloseHandle
    CloseHandle.argtypes = [wintypes.HANDLE]
    CloseHandle.restype = wintypes.BOOL

    GetProcessImageFileNameW = psapi.GetProcessImageFileNameW
    GetProcessImageFileNameW.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD]
    GetProcessImageFileNameW.restype = wintypes.DWORD

    SetWinEventHook = user32.SetWinEventHook
    SetWinEventHook.restype = wintypes.HANDLE

    UnhookWinEvent = user32.UnhookWinEvent
    UnhookWinEvent.argtypes = [wintypes.HANDLE]
    UnhookWinEvent.restype = wintypes.BOOL

    TranslateMessage = user32.TranslateMessage
    DispatchMessageW = user32.DispatchMessageW
    GetMessageW = user32.GetMessageW

    WinEventProcType = ctypes.WINFUNCTYPE(
        None,
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.HWND,
        wintypes.LONG,
        wintypes.LONG,
        wintypes.DWORD,
        wintypes.DWORD,
    )

    def _pid_to_exe_basename(pid: int) -> str:
        h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(4096)
            n = GetProcessImageFileNameW(h, buf, len(buf))
            if not n:
                return ""
            return os.path.basename(buf.value).lower()
        finally:
            CloseHandle(h)

    def window_hook_loop(seh_exe_name: str = "sehcontrol.exe") -> None:
        """
        Detecta creación/mostrar/foreground de ventanas de sehcontrol.exe
        y emite evento al agente: sehcontrol_window_open {pid, hwnd, win_event, ts}
        """
        seh_exe_name = (seh_exe_name or "sehcontrol.exe").lower()
        log(f"ui_helper_windowhook=started seh_exe={seh_exe_name!r}")

        last_emit_ts = 0.0
        last_emit_pid: Optional[int] = None
        cooldown_s = 1.8

        @WinEventProcType
        def cb(hook, event, hwnd, idObject, idChild, dwEventThread, dwmsEventTime):
            nonlocal last_emit_ts, last_emit_pid
            try:
                if idObject != OBJID_WINDOW or not hwnd:
                    return

                pid = wintypes.DWORD(0)
                GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if not pid.value:
                    return

                exe = _pid_to_exe_basename(int(pid.value))
                if exe != seh_exe_name:
                    return

                now = time.time()
                # dedupe por PID + cooldown
                if last_emit_pid == int(pid.value) and (now - last_emit_ts) < cooldown_s:
                    return

                last_emit_ts = now
                last_emit_pid = int(pid.value)

                payload = {"pid": int(pid.value), "hwnd": int(hwnd), "win_event": int(event), "ts": now}
                log(f"ui_helper_windowhook_detected {payload}")
                emit_ipc_event("sehcontrol_window_open", payload)

            except Exception as e:
                log(f"ui_helper_windowhook_cb_error err={e!r}")

        hook1 = SetWinEventHook(EVENT_OBJECT_CREATE, EVENT_OBJECT_SHOW, 0, cb, 0, 0, WINEVENT_OUTOFCONTEXT)
        if not hook1:
            log("ui_helper_windowhook_error hook1_failed")
            return

        hook2 = SetWinEventHook(EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND, 0, cb, 0, 0, WINEVENT_OUTOFCONTEXT)
        if not hook2:
            UnhookWinEvent(hook1)
            log("ui_helper_windowhook_error hook2_failed")
            return

        msg = wintypes.MSG()
        try:
            while GetMessageW(ctypes.byref(msg), 0, 0, 0) != 0:
                TranslateMessage(ctypes.byref(msg))
                DispatchMessageW(ctypes.byref(msg))
        except Exception as e:
            log(f"ui_helper_windowhook_loop_error err={e!r}")
        finally:
            try:
                UnhookWinEvent(hook2)
                UnhookWinEvent(hook1)
            except Exception:
                pass
            log("ui_helper_windowhook=stopped")

else:
    def window_hook_loop(seh_exe_name: str = "sehcontrol.exe") -> None:
        log("ui_helper_windowhook=skipped (not windows)")


# ============================================================
# 5) Main loop (consume UI events)
# ============================================================
def main() -> None:
    log("ui_helper=started")

    if show_modal is None:
        log("ui_helper_fatal=no_ui_backend")
        return

    # Hook para detectar apertura real de sehcontrol.exe (hacia el agente)
    threading.Thread(
        target=window_hook_loop,
        kwargs={"seh_exe_name": "sehcontrol.exe"},
        daemon=True,
        name="sehcontrol-windowhook",
    ).start()

    while True:
        try:
            events = list_events()

            for p in events:
                try:
                    evt = read_event(p) or {}
                    etype = str(evt.get("type") or "").strip()

                    # Consumir una sola vez SIEMPRE al final (finally)
                    title = str(evt.get("title") or "Sehcontrol")
                    body = str(evt.get("body") or "")
                    level = str(evt.get("level") or "info")
                    actions = evt.get("actions") if isinstance(evt.get("actions"), dict) else {}
                    intent = str(evt.get("intent") or "").strip().lower()

                    # --------------------------------------------
                    # 5.1) intent=pair -> abrir formulario PAIR
                    # --------------------------------------------
                    if etype == "modal" and intent == "pair":
                        opened = _open_pair_form(title, body)
                        if not opened:
                            show_modal(title=title, body=body, level=level, actions=actions)
                        continue

                    # --------------------------------------------
                    # 5.2) actions.primary.action == open_register
                    # --------------------------------------------
                    if etype == "modal":
                        primary = actions.get("primary") if isinstance(actions.get("primary"), dict) else {}
                        if str(primary.get("action") or "").strip() == "open_register":
                            opened = _open_pair_form(title, body)
                            if not opened:
                                show_modal(title=title, body=body, level=level, actions=actions)
                            continue

                    # --------------------------------------------
                    # 5.3) actions.secondary.action == open_panel
                    # --------------------------------------------
                    if etype == "modal":
                        secondary = actions.get("secondary") if isinstance(actions.get("secondary"), dict) else {}
                        if str(secondary.get("action") or "").strip() == "open_panel":
                            url = (secondary.get("url") or "").strip() if isinstance(secondary.get("url"), str) else ""
                            if not url:
                                url = _panel_url_from_settings()
                            try:
                                webbrowser.open(url)
                                log(f"ui_helper_open_panel_ok url={url!r}")
                            except Exception as e:
                                log(f"ui_helper_open_panel_error err={e!r}")
                            # opcional: también mostrar modal
                            # show_modal(title=title, body=body, level=level, actions=actions)
                            continue

                    # --------------------------------------------
                    # 5.4) Modal normal
                    # --------------------------------------------
                    if etype == "modal":
                        show_modal(title=title, body=body, level=level, actions=actions)
                    else:
                        log(f"ui_helper_skip type={etype!r} file={getattr(p,'name',p)!r}")

                except Exception as e:
                    log(f"ui_helper_event_error file={getattr(p,'name',p)!r} err={e!r}")
                finally:
                    # ✅ SIEMPRE consumir aquí, exactamente una vez
                    try:
                        consume_event(p)
                    except Exception:
                        pass

        except Exception as e:
            log(f"ui_helper_loop_error={e!r}")

        time.sleep(0.7)


if __name__ == "__main__":
    main()
