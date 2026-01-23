from __future__ import annotations

# ============================================================
# ui_pair.py
# Responsabilidad:
# 1) Guardar token en ProgramData (token.json)
# 2) PAIR contra backend (SPEC v2) usando HMAC via api_client.post_pair
# 3) Abrir Sehcontrol luego del PAIR
# 4) UI CTK para ingresar PAIR + abrir panel
# ============================================================

import json
import os
import socket
import subprocess
import threading
import time
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from logger import log
from api_client import post_pair, ApiError
from device import get_or_create_device_uid
from state import TOKEN_FILE, DEVICE_FILE, read_json  # DEVICE_FILE para uuid_machine

try:
    import customtkinter as ctk
except Exception as e:
    ctk = None
    log(f"ui_pair_ctk_import_error={e!r}")


# ============================================================
# 1) Token helpers
# ============================================================

def _token_path() -> Path:
    # TOKEN_FILE ya es ruta completa (ProgramData\Sehcontrol\token.json)
    try:
        return Path(TOKEN_FILE)
    except Exception:
        base = os.environ.get("PROGRAMDATA") or r"C:\ProgramData"
        return Path(base) / "Sehcontrol" / "token.json"


def save_token(token: str) -> None:
    p = _token_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    data = {"token": token, "ts": time.time()}
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"ui_pair_token_saved path={str(p)!r}")


def _read_uuid_machine() -> str:
    """
    Lee uuid_machine desde device.json si existe.
    Tu device.py ya lo crea si no existe.
    """
    try:
        data = read_json(DEVICE_FILE)
        v = data.get("uuid_machine")
        if isinstance(v, str) and v.strip():
            return v.strip()
    except Exception:
        pass
    return ""


# ============================================================
# 2) PAIR backend (SPEC)
# ============================================================

def pair_with_backend(*, pair_code: str, base_url: str, hmac_secret: str) -> str:
    """
    SPEC – POST /client/pair
    Request:
      {
        "pair_code": "PAIR-XXXXXX",
        "device_uid": "...",
        "rustdesk_id": "123456789",
        "alias": "PC-Oficina",
        "platform": "windows",
        "version": "2.0.3",
        "uuid_machine": "GUID/ID-unico"
      }
    Response 200:
      { token: "..." }
    """
    code = (pair_code or "").strip().upper()
    if not code:
        raise ApiError(op="PAIR", status=0, reason="empty_pair", body_text="PAIR vacío")

    if not (hmac_secret or "").strip():
        raise ApiError(op="PAIR", status=0, reason="missing_hmac_secret", body_text="SEH_AGENT_SECRET vacío")

    device_uid = get_or_create_device_uid()
    uuid_machine = _read_uuid_machine()

    # Campos que típicamente tienes/puedes inferir
    hostname = socket.gethostname()
    alias = os.environ.get("SEH_DEVICE_ALIAS", hostname).strip() or hostname
    rustdesk_id = (os.environ.get("SEH_RUSTDESK_ID") or "").strip()
    version = (os.environ.get("SEH_VERSION") or "2.0.0").strip()

    payload = {
        "pair_code": code,
        "device_uid": device_uid,
        "rustdesk_id": rustdesk_id,   # puede ir vacío si aún no lo tienes, pero ideal enviarlo
        "alias": alias,
        "platform": "windows",
        "version": version,
        "uuid_machine": uuid_machine,
    }

    log(
        "ui_pair_payload "
        f"uid={device_uid[:12]}.. alias={alias!r} rustdesk_id={bool(rustdesk_id)} version={version!r} uuid_machine={bool(uuid_machine)}"
    )

    res = post_pair(base_url=base_url, payload=payload, hmac_secret=hmac_secret)

    if not isinstance(res, dict):
        raise ApiError(op="PAIR", status=200, reason="invalid_response", body_text=str(res))

    tok = res.get("token") or res.get("access_token") or res.get("jwt")
    if not isinstance(tok, str) or not tok.strip():
        raise ApiError(op="PAIR", status=200, reason="no_token_in_response", body_text=str(res), body_json=res)

    return tok.strip()


# ============================================================
# 3) Launch Sehcontrol (robusto Windows)
# ============================================================

def _default_seh_exe_candidates() -> list[str]:
    """
    Candidatos típicos.
    Priorizamos Program Files (x86) porque tu instalas ahí.
    """
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    pfx86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")

    return [
        os.path.join(pfx86, "Sehcontrol", "sehcontrol.exe"),
        os.path.join(pf, "Sehcontrol", "sehcontrol.exe"),
        "sehcontrol.exe",  # fallback PATH
    ]


def _pick_existing_exe(path: Optional[str]) -> Optional[str]:
    if not path:
        return None
    p = str(path).strip().strip('"')
    if not p:
        return None
    if os.path.isabs(p) and not os.path.isfile(p):
        return None
    return p


def _resolve_seh_exe(cfg_exe: Optional[str] = None) -> str:
    """
    1) cfg_exe si existe
    2) candidatos típicos si existe
    3) fallback sehcontrol.exe (PATH)
    """
    chosen = _pick_existing_exe(cfg_exe)
    if chosen:
        return chosen

    for c in _default_seh_exe_candidates():
        if os.path.isabs(c) and os.path.isfile(c):
            return c

    return "sehcontrol.exe"


def launch_sehcontrol(exe_path: Optional[str] = None) -> bool:
    """
    Usa 'cmd /c start "" exe' => evita que el proceso quede “amarrado”
    y suele ser más estable si el caller es servicio/SYSTEM.
    """
    exe = _resolve_seh_exe(exe_path)

    try:
        exe_clean = str(exe).strip().strip('"')
        log(f"ui_pair_launch_try exe={exe_clean!r}")

        if os.name == "nt":
            CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.Popen(
                ["cmd", "/c", "start", "", exe_clean],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
            )
        else:
            subprocess.Popen([exe_clean], close_fds=True)

        log("ui_pair_launch_ok")
        return True

    except Exception as e:
        log(f"ui_pair_launch_error exe={exe!r} err={e!r}")
        return False


# ============================================================
# 4) UI (CTK)
# ============================================================

@dataclass
class PairUIConfig:
    base_url: str
    hmac_secret: str
    seh_exe: Optional[str] = None
    panel_url: str = "https://sehcontrol.sehuacho.com/panel_cliente"


def _friendly_error(e: ApiError) -> str:
    reason = (e.reason or "").lower()
    txt = (e.body_text or "").lower()

    # Errores SPEC
    if e.status == 422 and ("invalid_pair_code" in reason or "invalid" in txt):
        return "Código PAIR inválido. Revisa el formato (PAIR-XXXXXX) y vuelve a intentar."
    if e.status == 409 and ("pair_code_used" in reason or "used" in txt):
        return "Ese código PAIR ya fue usado. Genera uno nuevo en el panel."
    if e.status == 410 and ("pair_code_expired" in reason or "expired" in txt):
        return "Ese código PAIR expiró. Genera uno nuevo en el panel."
    if e.status == 403 and ("subscription_not_allowed" in reason or "not_allowed" in txt):
        return "Tu suscripción no permite vincular. Revisa tu estado en el panel."
    if e.status == 409 and ("device_limit_reached" in reason or "limit" in txt):
        return "Límite de dispositivos alcanzado. Libera un equipo o mejora tu plan."

    if e.status == 0 and reason == "empty_pair":
        return "Ingrese un código PAIR."

    # fallback
    return f"No se pudo vincular ({e.status}). {e.reason or ''}".strip()


def show_pair_window(
    *,
    cfg: PairUIConfig,
    title: str = "Sehcontrol - Vincular dispositivo",
    body: str = "Ingrese su código PAIR para vincular este equipo.",
) -> None:
    if os.name != "nt" or ctk is None:
        log("ui_pair_cannot_show=1")
        return

    ctk.set_appearance_mode("System")
    ctk.set_default_color_theme("blue")

    root = ctk.CTk()
    root.title(title)
    root.resizable(False, False)

    W, H = 560, 420
    root.update_idletasks()
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    root.geometry(f"{W}x{H}+{int((sw - W)/2)}+{int((sh - H)/2)}")

    try:
        root.attributes("-topmost", True)
    except Exception:
        pass

    frame = ctk.CTkFrame(root, corner_radius=16)
    frame.pack(fill="both", expand=True, padx=16, pady=16)

    ctk.CTkLabel(frame, text=title, font=ctk.CTkFont(size=18, weight="bold")).pack(
        anchor="w", padx=14, pady=(14, 6)
    )
    ctk.CTkLabel(frame, text=body, justify="left").pack(anchor="w", padx=14, pady=(0, 12))

    ctk.CTkLabel(frame, text="Código PAIR:", font=ctk.CTkFont(weight="bold")).pack(anchor="w", padx=14)

    entry = ctk.CTkEntry(frame, width=340, placeholder_text="PAIR-XXXXXX")

    entry.pack(anchor="w", padx=14, pady=(6, 8))

    entry.focus_set()

    

    status = ctk.CTkLabel(frame, text="", text_color=("red", "tomato"))
    status.pack(anchor="w", padx=14, pady=(0, 6))

    spinner = ctk.CTkLabel(frame, text="", text_color=("gray50", "gray60"))
    spinner.pack(anchor="w", padx=14)

    btn_row = ctk.CTkFrame(frame, fg_color="transparent")
    btn_row.pack(fill="x", padx=14, pady=(18, 10))

    def set_busy(on: bool) -> None:
        spinner.configure(text="Vinculando... espere" if on else "")

    def open_panel() -> None:
        url = (getattr(cfg, "panel_url", "") or "").strip() or "https://sehcontrol.sehuacho.com/panel_cliente"
        try:
            webbrowser.open(url)
            log(f"ui_pair_open_panel_ok url={url!r}")
        except Exception as e:
            log(f"ui_pair_open_panel_error err={e!r}")

    def do_pair() -> None:
        code = (entry.get() or "").strip().upper()

        if not code:
            status.configure(text="Ingrese un código PAIR.", text_color=("red", "tomato"))
            return
        if not code.startswith("PAIR-") or len(code) < 8:
            status.configure(text="Formato inválido. Ej: PAIR-ABC123", text_color=("red", "tomato"))
            return

        if not (cfg.hmac_secret or "").strip():
            status.configure(
                text="Falta SEH_AGENT_SECRET (no se puede firmar la solicitud).",
                text_color=("red", "tomato"),
            )
            return

        status.configure(text="")
        set_busy(True)

        def worker() -> None:
            try:
                token = pair_with_backend(
                    pair_code=code,
                    base_url=cfg.base_url,
                    hmac_secret=cfg.hmac_secret,
                )

                save_token(token)

                ok_launch = launch_sehcontrol(cfg.seh_exe)

                def on_ok() -> None:
                    set_busy(False)
                    status.configure(
                        text="Vinculado OK. Abriendo Sehcontrol...",
                        text_color=("green", "lightgreen"),
                    )
                    root.after(600, root.destroy)

                root.after(0, on_ok)

                if not ok_launch:
                    def warn() -> None:
                        status.configure(
                            text="Vinculado OK, pero no pude abrir Sehcontrol. Revise la instalación.",
                            text_color=("orange", "yellow"),
                        )
                    root.after(0, warn)

            except ApiError as e:
                msg = _friendly_error(e)

                def on_fail() -> None:
                    set_busy(False)
                    status.configure(text=msg, text_color=("red", "tomato"))

                root.after(0, on_fail)
                log(
                    f"ui_pair_backend_apierror status={e.status} reason={e.reason!r} "
                    f"body={((e.body_text or '')[:200])!r}"
                )

            except Exception as e:
                def on_fail2() -> None:
                    set_busy(False)
                    status.configure(text="Error interno al vincular. Revise logs.", text_color=("red", "tomato"))
                root.after(0, on_fail2)
                log(f"ui_pair_backend_error err={e!r}")

        threading.Thread(target=worker, daemon=True, name="ui-pair-worker").start()

    def on_cancel() -> None:
        root.destroy()

    # Botones: Panel / Cancelar / Vincular
    ctk.CTkButton(btn_row, text="Abrir panel", width=120, command=open_panel).pack(side="left")
    ctk.CTkButton(btn_row, text="Cancelar", width=100, command=on_cancel).pack(side="right")
    ctk.CTkButton(btn_row, text="Vincular", width=120, command=do_pair).pack(side="right", padx=(0, 10))

    root.bind("<Return>", lambda e: do_pair())
    root.bind("<Escape>", lambda e: on_cancel())

    log("ui_pair_show=1")
    root.mainloop()
