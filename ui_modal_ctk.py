from __future__ import annotations

import queue
import threading
import webbrowser
import ctypes
from dataclasses import dataclass
from typing import Optional, Dict, Any

from logger import log
from ui_pair import can_show_ui

try:
    import customtkinter as ctk
except Exception:
    ctk = None

# ============================================================
# 1) CONFIGURACIÓN Y ENLACES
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

# Guardia anti-duplicados: Evita que se abran dos ventanas con el mismo texto
_LAST_BODY_SHOWN = None

# ============================================================
# 2) UTILIDADES DE SISTEMA
# ============================================================
def _win_interactive_desktop_info() -> str:
    try:
        user32 = ctypes.windll.user32
        hdesk = user32.OpenInputDesktop(0, False, 0x0100)
        if hdesk:
            user32.CloseDesktop(hdesk)
            return "input_desktop=yes"
        return "input_desktop=no"
    except Exception as e:
        return f"input_desktop=unknown err={e!r}"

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
    if not can_show_ui() or ctk is None:
        log("ui_skipped=not_possible")
        return

    _ensure_ui_thread()
    _UI_Q.put(
        ModalMsg(
            title=title or "Sehcontrol",
            body=body or "",
            level=level or "info",
            actions=actions or {},
        )
    )

# ============================================================
# 3) LÓGICA VISUAL Y PALETA
# ============================================================
def _level_palette(level: str) -> dict:
    lvl = (level or "info").lower()
    if lvl in ("danger", "error", "critical"):
        return {
            "badge": "✕", 
            "headline": "Acceso Restringido", 
            "accent": "#E11D48", 
            "bg_badge": ("#FEE2E2", "#450A0A")
        }
    if lvl == "warning":
        return {
            "badge": "!", 
            "headline": "Atención Requerida", 
            "accent": "#D97706", 
            "bg_badge": ("#FEF3C7", "#451A03")
        }
    return {
        "badge": "i", 
        "headline": "Información", 
        "accent": "#2563EB", 
        "bg_badge": ("#DBEAFE", "#172554")
    }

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

# ============================================================
# 4) INTERNALS UI (Hilo y Loop de Cola)
# ============================================================
def _ui_loop() -> None:
    global _LAST_BODY_SHOWN
    try:
        ctk.set_appearance_mode("System")
        ctk.set_default_color_theme("blue")
        root = ctk.CTk()
        root.withdraw() # Raíz oculta

        def poll_queue():
            global _LAST_BODY_SHOWN
            try:
                while True:
                    msg = _UI_Q.get_nowait()
                    
                    # FILTRO: Evita procesar si el mensaje es idéntico al que está en pantalla
                    if msg.body == _LAST_BODY_SHOWN:
                        log("ui_loop=skip_duplicate_msg")
                        continue
                    
                    _LAST_BODY_SHOWN = msg.body
                    _show_modal_blocking(root, msg)
                    
                    # Al cerrar la ventana, liberamos la guardia
                    _LAST_BODY_SHOWN = None 
                    
            except queue.Empty: 
                pass
            root.after(200, poll_queue)

        root.after(200, poll_queue)
        root.mainloop()
    except Exception as e:
        log(f"ui_thread_fatal={e!r}")

# ============================================================
# 5) CONSTRUCCIÓN DE VENTANA MODAL
# ============================================================
def _show_modal_blocking(root, msg: ModalMsg) -> None:
    pal = _level_palette(msg.level)
    reason = str(msg.actions.get("reason", "")).strip()
    ctas = _local_ctas_for_reason(reason)

    win = ctk.CTkToplevel(root)
    win.title(msg.title)
    win.resizable(False, False)
    
    # Geometría centrada
    W, H = 640, 440
    sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
    win.geometry(f"{W}x{H}+{int((sw-W)/2)}+{int((sh-H)/2)}")
    win.attributes("-topmost", True)
    
    container = ctk.CTkFrame(win, corner_radius=20, fg_color="transparent")
    container.pack(fill="both", expand=True, padx=24, pady=24)

    # --- HEADER ---
    header = ctk.CTkFrame(container, fg_color="transparent")
    header.pack(fill="x", pady=(0, 20))

    badge = ctk.CTkLabel(
        header, text=pal["badge"], font=ctk.CTkFont(size=22, weight="bold"),
        width=52, height=52, corner_radius=26,
        fg_color=pal["bg_badge"], text_color=pal["accent"]
    )
    badge.pack(side="left", padx=(0, 16))

    titles_frame = ctk.CTkFrame(header, fg_color="transparent")
    titles_frame.pack(side="left", fill="x", expand=True)

    ctk.CTkLabel(
        titles_frame, text=msg.title, font=ctk.CTkFont(size=20, weight="bold"),
        anchor="w"
    ).pack(fill="x")

    subtitle = f"{pal['headline']} • {reason}" if reason else pal["headline"]
    ctk.CTkLabel(
        titles_frame, text=subtitle, font=ctk.CTkFont(size=13),
        text_color=("gray60", "gray50"), anchor="w"
    ).pack(fill="x")

    # --- BODY ---
    body_bg = ctk.CTkFrame(container, corner_radius=12, fg_color=("#F1F5F9", "#1E293B"))
    body_bg.pack(fill="both", expand=True, pady=(0, 20))

    txt = ctk.CTkTextbox(
        body_bg, wrap="word", font=ctk.CTkFont(size=14),
        fg_color="transparent", border_width=0
    )
    txt.pack(fill="both", expand=True, padx=15, pady=15)
    txt.insert("1.0", msg.body)
    txt.configure(state="disabled")

    # --- FOOTER / BOTONES ---
    footer = ctk.CTkFrame(container, fg_color="transparent")
    footer.pack(fill="x")

    # Botones Izquierda
    left_side = ctk.CTkFrame(footer, fg_color="transparent")
    left_side.pack(side="left")

    if ctas["secondary_label"]:
        ctk.CTkButton(
            left_side, text=ctas["secondary_label"], height=38,
            fg_color="transparent", border_width=1,
            command=lambda: webbrowser.open(ctas["secondary_url"])
        ).pack(side="left", padx=(0, 8))

    ctk.CTkButton(
        left_side, text="📋 Copiar", width=80, height=38,
        fg_color="transparent", text_color="gray",
        command=lambda: (root.clipboard_clear(), root.clipboard_append(msg.body))
    ).pack(side="left")

    # Botones Derecha
    right_side = ctk.CTkFrame(footer, fg_color="transparent")
    right_side.pack(side="right")

    ctk.CTkButton(
        right_side, text="Cerrar", height=38, width=90,
        fg_color=("#E2E8F0", "#334155"), text_color=("black", "white"),
        hover_color=("#CBD5E1", "#475569"), command=win.destroy
    ).pack(side="right", padx=(8, 0))

    if ctas["primary_label"]:
        ctk.CTkButton(
            right_side, text=ctas["primary_label"], height=38,
            fg_color=pal["accent"], hover_color=pal["accent"],
            font=ctk.CTkFont(weight="bold"),
            command=lambda: webbrowser.open(ctas["primary_url"])
        ).pack(side="right", padx=(8, 0))

    # Eventos de cierre y foco
    win.bind("<Escape>", lambda e: win.destroy())
    win.grab_set() # Bloquea interacción con otras ventanas
    win.focus_force()
    root.wait_window(win)