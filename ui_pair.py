from __future__ import annotations

import os
import webbrowser

try:
    import tkinter as tk
except Exception:
    tk = None


def can_show_ui() -> bool:
    """Evita intentar UI si está corriendo como servicio/sesión no interactiva."""
    if os.name != "nt":
        return False
    if tk is None:
        return False
    sess = (os.environ.get("SESSIONNAME") or "").lower()
    if "service" in sess or sess == "services":
        return False
    return True


def prompt_pair_code_dialog(panel_url: str) -> str:
    """
    Muestra un diálogo para pedir el PAIR CODE.
    Retorna el código (string) o "" si el usuario cancela.
    """
    if not can_show_ui():
        return ""

    pair_value = {"val": ""}

    root = tk.Tk()
    root.title("Activar Sehcontrol")
    root.resizable(False, False)

    try:
        root.attributes("-topmost", True)
    except Exception:
        pass

    frame = tk.Frame(root, padx=14, pady=12)
    frame.pack(fill="both", expand=True)

    title = tk.Label(frame, text="Activar este equipo", font=("Segoe UI", 12, "bold"))
    title.pack(anchor="w", pady=(0, 8))

    msg = (
        "Para usar Sehcontrol, este equipo debe estar asociado a su cuenta.\n\n"
        "Ingrese el CÓDIGO DE EMPAREJAMIENTO (formato: PAIR-XXXXXX)\n"
        "que encontrará en su panel de cliente:"
    )
    lbl = tk.Label(frame, text=msg, justify="left")
    lbl.pack(anchor="w")

    link = tk.Label(frame, text=panel_url, fg="blue", cursor="hand2")
    link.pack(anchor="w", pady=(2, 10))
    link.bind("<Button-1>", lambda e: webbrowser.open(panel_url))

    tk.Label(frame, text="Código de emparejamiento:").pack(anchor="w")
    entry = tk.Entry(frame, width=34, font=("Consolas", 11))
    entry.pack(anchor="w", pady=(4, 10))
    entry.focus_set()

    status = tk.Label(frame, text="", fg="red")
    status.pack(anchor="w", pady=(0, 8))

    btns = tk.Frame(frame)
    btns.pack(fill="x")

    def on_open_panel():
        webbrowser.open(panel_url)

    def on_cancel():
        pair_value["val"] = ""
        root.destroy()

    def on_activate():
        code = entry.get().strip().upper()
        if not code:
            status.config(text="Ingrese un código.")
            return
        if not code.startswith("PAIR-") or len(code) < 8:
            status.config(text="Formato inválido. Ej: PAIR-ABC123")
            return
        pair_value["val"] = code
        root.destroy()

    tk.Button(btns, text="Abrir panel", command=on_open_panel).pack(side="left")
    tk.Button(btns, text="Cancelar", command=on_cancel).pack(side="right")
    tk.Button(btns, text="Activar equipo", command=on_activate).pack(side="right", padx=(0, 8))

    root.bind("<Return>", lambda e: on_activate())
    root.bind("<Escape>", lambda e: on_cancel())

    root.update_idletasks()
    w = root.winfo_width()
    h = root.winfo_height()
    x = (root.winfo_screenwidth() // 2) - (w // 2)
    y = (root.winfo_screenheight() // 2) - (h // 2)
    root.geometry(f"+{x}+{y}")

    root.mainloop()
    return pair_value["val"] or ""
