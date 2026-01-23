from __future__ import annotations

# ============================================================
# ui_modal_ctk.py
# Responsabilidad:
# 1) Decidir si se puede mostrar UI (Windows + sesión interactiva + CTK)
# 2) Hilo UI único + cola (Queue) para modales
# 3) Modal moderno con CTAs:
#    - Prioridad: actions del backend (si vienen)
#    - Fallback: CTAs locales por reason
# 4) Anti-duplicados robusto (hash de title+body+level+reason)
# ============================================================

import os
import queue
import threading
import webbrowser
import ctypes
import hashlib
from dataclasses import dataclass
from typing import Optional, Dict, Any

from logger import log

try:
    import customtkinter as ctk
except Exception as e:
    ctk = None
    log(f"ctk_import_error={e!r}")


# ============================================================
# 1) CONFIGURACIÓN Y ENLACES (fallback)
# ============================================================
RENEW_URL = "https://sehcontrol.sehuacho.com/renew"
INFO_URL = "https://sehcontrol.sehuacho.com/help/membresia"
STATUS_URL = "https://sehcontrol.sehuacho.com/status"
SUPPORT_URL = "https://wa.me/51999999999?text=Necesito%20ayuda%20con%20Sehcontrol"


@dataclass
class ModalMsg:
    title: str
    body: str
    level: str = "info"
    actions: Optional[Dict[str, Any]] = None


_UI_Q: "queue.Queue[ModalMsg]" = queue.Queue()
_UI_THREAD_STARTED = False
_UI_THREAD_LOCK = threading.Lock()

# Anti-duplicados por HASH del contenido (no solo body)
_LAST_MSG_HASH: Optional[str] = None


def _msg_hash(msg: ModalMsg) -> str:
    actions = msg.actions or {}
    reason = str(actions.get("reason", "")).strip().lower()
    raw = f"{msg.title}|{msg.body}|{msg.level}|{reason}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# ============================================================
# 2) UTILIDADES DE SISTEMA / SESIÓN INTERACTIVA
# ============================================================
def _win_session_id() -> Optional[int]:
    if os.name != "nt":
        return None
    try:
        sid = ctypes.c_uint()
        ok = ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(sid))
        return int(sid.value) if ok else None
    except Exception:
        return None


def _is_interactive_session_windows() -> bool:
    """
    True si NO es Session 0 (servicios).
    """
    if os.name != "nt":
        return False
    sid = _win_session_id()
    if sid is not None:
        return sid != 0

    # fallback por SESSIONNAME
    sess = (os.environ.get("SESSIONNAME") or "").lower()
    if "service" in sess or sess == "services":
        return False
    return True


def _win_interactive_desktop_info() -> str:
    """
    Diagnóstico: input desktop disponible (útil para debug).
    """
    try:
        user32 = ctypes.windll.user32
        hdesk = user32.OpenInputDesktop(0, False, 0x0100)
        if hdesk:
            user32.CloseDesktop(hdesk)
            return "input_desktop=yes"
        return "input_desktop=no"
    except Exception as e:
        return f"input_desktop=unknown err={e!r}"


def can_show_ui() -> bool:
    """
    Decide si es posible mostrar UI:
    - Windows
    - Sesión interactiva (sid != 0)
    - CustomTkinter disponible
    """
    if os.name != "nt":
        log("ui_can_show=no reason=os_not_nt")
        return False

    sid = _win_session_id()
    if not _is_interactive_session_windows():
        log(
            "ui_can_show=no reason=non_interactive "
            f"sid={sid} sess={os.environ.get('SESSIONNAME')!r} desktop={_win_interactive_desktop_info()}"
        )
        return False

    if ctk is None:
        log(f"ui_can_show=no reason=ctk_missing sid={sid}")
        return False

    return True


# ============================================================
# 3) Arranque del hilo UI + API pública
# ============================================================
def _ensure_ui_thread() -> None:
    global _UI_THREAD_STARTED
    if _UI_THREAD_STARTED:
        return
    with _UI_THREAD_LOCK:
        if _UI_THREAD_STARTED:
            return
        t = threading.Thread(target=_ui_loop, name="seh-ui-thread", daemon=True)
        t.start()
        _UI_THREAD_STARTED = True
        log("ui_thread=started")


def show_modal(title: str, body: str, level: str = "info", actions: Optional[Dict[str, Any]] = None) -> None:
    """
    Encola el modal para ser mostrado por el hilo UI.
    """
    if not can_show_ui():
        log("ui_skipped=not_possible")
        return

    _ensure_ui_thread()

    msg = ModalMsg(
        title=title or "Sehcontrol",
        body=body or "",
        level=level or "info",
        actions=actions or {},
    )
    _UI_Q.put(msg)
    log("ui_enqueued=1")


# ============================================================
# 4) Paleta / CTAs (fallback local por reason)
# ============================================================
def _level_palette(level: str) -> dict:
    lvl = (level or "info").lower()
    if lvl in ("danger", "error", "critical"):
        return {"badge": "✕", "headline": "Acceso Restringido", "accent": "#E11D48", "bg_badge": ("#FEE2E2", "#450A0A")}
    if lvl == "warning":
        return {"badge": "!", "headline": "Atención Requerida", "accent": "#D97706", "bg_badge": ("#FEF3C7", "#451A03")}
    return {"badge": "i", "headline": "Información", "accent": "#2563EB", "bg_badge": ("#DBEAFE", "#172554")}


def _local_ctas_for_reason(reason: str) -> dict[str, str]:
    r = (reason or "").lower()
    res = {k: "" for k in ["primary_label", "primary_url", "secondary_label", "secondary_url", "support_label", "support_url"]}

    if r in ("expired", "no_subscription"):
        res.update({"primary_label": "Renovar ahora", "primary_url": RENEW_URL, "secondary_label": "Planes", "secondary_url": INFO_URL, "support_label": "Soporte", "support_url": SUPPORT_URL})
    elif r in ("suspended", "device_disabled", "banned"):
        res.update({"primary_label": "Soporte Técnico", "primary_url": SUPPORT_URL, "secondary_label": "Términos", "secondary_url": INFO_URL})
    elif r in ("maintenance",):
        res.update({"primary_label": "Ver Estado", "primary_url": STATUS_URL, "secondary_label": "Ayuda", "secondary_url": INFO_URL})
    else:
        res.update({"secondary_label": "Más info", "secondary_url": INFO_URL})
    return res


def _pick_ctas(actions: dict) -> dict[str, str]:
    """
    Prioridad:
      1) Backend: actions.primary/secondary/support con label/url
      2) Local fallback por reason
    """
    reason = str(actions.get("reason", "")).strip().lower()
    local = _local_ctas_for_reason(reason)

    def _read_btn(key: str) -> tuple[str, str]:
        v = actions.get(key)
        if isinstance(v, dict):
            label = str(v.get("label") or "").strip()
            url = str(v.get("url") or v.get("href") or "").strip()
            return label, url
        return "", ""

    p_label, p_url = _read_btn("primary")
    s_label, s_url = _read_btn("secondary")
    sup_label, sup_url = _read_btn("support")

    return {
        "primary_label": p_label or local["primary_label"],
        "primary_url": p_url or local["primary_url"],
        "secondary_label": s_label or local["secondary_label"],
        "secondary_url": s_url or local["secondary_url"],
        "support_label": sup_label or local["support_label"],
        "support_url": sup_url or local["support_url"],
        "reason": reason,
    }


# ============================================================
# 5) Hilo UI (loop) + anti-duplicados robusto
# ============================================================
def _ui_loop() -> None:
    global _LAST_MSG_HASH
    try:
        if ctk is None:
            log("ui_thread_fatal=ctk_missing")
            return

        ctk.set_appearance_mode("System")
        ctk.set_default_color_theme("blue")

        root = ctk.CTk()
        root.withdraw()  # raíz oculta

        def poll_queue() -> None:
            global _LAST_MSG_HASH
            try:
                while True:
                    msg = _UI_Q.get_nowait()
                    h = _msg_hash(msg)

                    if _LAST_MSG_HASH == h:
                        log("ui_loop=skip_duplicate_msg hash=1")
                        continue

                    _LAST_MSG_HASH = h
                    _show_modal_blocking(root, msg)
                    _LAST_MSG_HASH = None

            except queue.Empty:
                pass

            root.after(200, poll_queue)

        root.after(200, poll_queue)
        log("ui_loop=running")
        root.mainloop()

    except Exception as e:
        log(f"ui_thread_fatal={e!r}")


# ============================================================
# 6) Construcción de ventana modal (blocking)
# ============================================================
def _show_modal_blocking(root, msg: ModalMsg) -> None:
    pal = _level_palette(msg.level)
    actions = msg.actions or {}
    ctas = _pick_ctas(actions)
    reason = ctas.get("reason", "")

    def _open(url: str) -> None:
        u = (url or "").strip()
        if not u:
            return
        try:
            webbrowser.open(u)
        except Exception as e:
            log(f"ui_open_url_error url={u!r} err={e!r}")

    win = ctk.CTkToplevel(root)
    win.title(msg.title)
    win.resizable(False, False)

    # Geometría centrada
    W, H = 640, 440
    win.update_idletasks()
    sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
    win.geometry(f"{W}x{H}+{int((sw - W) / 2)}+{int((sh - H) / 2)}")

    try:
        win.attributes("-topmost", True)
    except Exception:
        pass

    container = ctk.CTkFrame(win, corner_radius=20, fg_color="transparent")
    container.pack(fill="both", expand=True, padx=24, pady=24)

    # --- HEADER ---
    header = ctk.CTkFrame(container, fg_color="transparent")
    header.pack(fill="x", pady=(0, 20))

    badge = ctk.CTkLabel(
        header,
        text=pal["badge"],
        font=ctk.CTkFont(size=22, weight="bold"),
        width=52,
        height=52,
        corner_radius=26,
        fg_color=pal["bg_badge"],
        text_color=pal["accent"],
    )
    badge.pack(side="left", padx=(0, 16))

    titles_frame = ctk.CTkFrame(header, fg_color="transparent")
    titles_frame.pack(side="left", fill="x", expand=True)

    ctk.CTkLabel(
        titles_frame,
        text=msg.title,
        font=ctk.CTkFont(size=20, weight="bold"),
        anchor="w",
    ).pack(fill="x")

    subtitle = f"{pal['headline']} • {reason}" if reason else pal["headline"]
    ctk.CTkLabel(
        titles_frame,
        text=subtitle,
        font=ctk.CTkFont(size=13),
        text_color=("gray60", "gray50"),
        anchor="w",
    ).pack(fill="x")

    # --- BODY ---
    body_bg = ctk.CTkFrame(container, corner_radius=12, fg_color=("#F1F5F9", "#1E293B"))
    body_bg.pack(fill="both", expand=True, pady=(0, 20))

    txt = ctk.CTkTextbox(
        body_bg,
        wrap="word",
        font=ctk.CTkFont(size=14),
        fg_color="transparent",
        border_width=0,
    )
    txt.pack(fill="both", expand=True, padx=15, pady=15)
    txt.insert("1.0", msg.body)
    txt.configure(state="disabled")

    # --- FOOTER / BOTONES ---
    footer = ctk.CTkFrame(container, fg_color="transparent")
    footer.pack(fill="x")

    left_side = ctk.CTkFrame(footer, fg_color="transparent")
    left_side.pack(side="left")

    if ctas.get("secondary_label"):
        ctk.CTkButton(
            left_side,
            text=ctas["secondary_label"],
            height=38,
            fg_color="transparent",
            border_width=1,
            command=lambda: _open(ctas.get("secondary_url", "")),
        ).pack(side="left", padx=(0, 8))

    if ctas.get("support_label"):
        ctk.CTkButton(
            left_side,
            text=ctas["support_label"],
            height=38,
            fg_color="transparent",
            border_width=1,
            command=lambda: _open(ctas.get("support_url", "")),
        ).pack(side="left", padx=(0, 8))

    def _copy() -> None:
        try:
            root.clipboard_clear()
            root.clipboard_append(msg.body or "")
            root.update()  # mejora confiabilidad
            log("ui_clipboard_ok=1")
        except Exception as e:
            log(f"ui_clipboard_error err={e!r}")

    ctk.CTkButton(
        left_side,
        text="📋 Copiar",
        width=80,
        height=38,
        fg_color="transparent",
        text_color="gray",
        command=_copy,
    ).pack(side="left")

    right_side = ctk.CTkFrame(footer, fg_color="transparent")
    right_side.pack(side="right")

    ctk.CTkButton(
        right_side,
        text="Cerrar",
        height=38,
        width=90,
        fg_color=("#E2E8F0", "#334155"),
        text_color=("black", "white"),
        hover_color=("#CBD5E1", "#475569"),
        command=win.destroy,
    ).pack(side="right", padx=(8, 0))

    if ctas.get("primary_label"):
        ctk.CTkButton(
            right_side,
            text=ctas["primary_label"],
            height=38,
            fg_color=pal["accent"],
            hover_color=pal["accent"],
            font=ctk.CTkFont(weight="bold"),
            command=lambda: _open(ctas.get("primary_url", "")),
        ).pack(side="right", padx=(8, 0))

    win.bind("<Escape>", lambda e: win.destroy())
    win.grab_set()
    win.focus_force()

    log("ui_modal=shown")
    root.wait_window(win)
