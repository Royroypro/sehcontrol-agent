from __future__ import annotations

# ============================================================
# ui_events.py
# Responsabilidad:
# 1) Definir colas IPC separadas:
#    - UI queue:   ProgramData\Sehcontrol\ipc\ui_events   (consume ui_helper)
#    - Agent queue: ProgramData\Sehcontrol\ipc\agent_events (consume agent)
# 2) Emitir eventos de forma ATÓMICA (.tmp -> .json)
# 3) Listar/leer/consumir eventos (renombrar a .done)
# 4) Mantener compatibilidad: list_events() -> UI queue
# ============================================================

import json
import os
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from logger import log


# ============================================================
# 0) Paths base
# ============================================================
def _programdata_dir() -> Path:
    base = os.environ.get("PROGRAMDATA") or r"C:\ProgramData"
    return Path(base)


def _ipc_root() -> Path:
    return _programdata_dir() / "Sehcontrol" / "ipc"


# ============================================================
# 1) Directorios IPC (2 colas separadas)
# ============================================================
def ui_events_dir() -> Path:
    """
    Cola IPC para UI Helper (modales / notificaciones).
    """
    d = _ipc_root() / "ui_events"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        log(f"ui_events_mkdir_error dir={d} err={e!r}")
        raise
    return d


def agent_events_dir() -> Path:
    """
    Cola IPC para el AGENTE (triggers / window open / etc).
    Esta carpeta NO debe ser consumida por ui_helper.
    """
    d = _ipc_root() / "agent_events"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        log(f"agent_events_mkdir_error dir={d} err={e!r}")
        raise
    return d


# ============================================================
# 2) Utilidades
# ============================================================
def _cleanup_tmp_files(d: Path, *, older_than_s: int = 120) -> None:
    """
    Limpia .tmp viejos (si el proceso murió a medio write).
    """
    try:
        now = time.time()
        for p in d.glob("*.tmp"):
            try:
                if (now - p.stat().st_mtime) > older_than_s:
                    p.unlink(missing_ok=True)
            except Exception:
                pass
    except Exception:
        pass


def _make_event_id() -> str:
    # id ordenable y único
    return f"evt_{int(time.time() * 1000)}_{uuid.uuid4().hex[:8]}"


def _safe_json_dumps(payload: dict[str, Any]) -> str:
    # JSON legible y estable (no dependemos del orden, solo del contenido)
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _atomic_write_json(final: Path, payload: dict[str, Any]) -> None:
    """
    Escritura atómica:
      - escribe a .tmp
      - os.replace(tmp, final)  (atómico en Windows y Linux)
    """
    tmp = final.with_suffix(final.suffix + ".tmp")
    tmp.write_text(_safe_json_dumps(payload), encoding="utf-8")
    os.replace(str(tmp), str(final))


# ============================================================
# 3) Emisión de eventos (base)
# ============================================================
def _emit_event_to_dir(d: Path, payload: dict[str, Any]) -> Optional[str]:
    """
    Escribe evento JSON atómico.
    El nombre es ordenable por timestamp para consumo FIFO-ish:
      <ts_ms>_<id>.json
    """
    try:
        d.mkdir(parents=True, exist_ok=True)
        _cleanup_tmp_files(d)

        # Garantizar id + ts
        eid = str(payload.get("id") or _make_event_id())
        payload["id"] = eid
        payload.setdefault("ts", time.time())

        ts = payload.get("ts")
        try:
            ts_f = float(ts)  # por si viene como string
        except Exception:
            ts_f = time.time()
            payload["ts"] = ts_f

        ts_ms = int(ts_f * 1000)

        final = d / f"{ts_ms}_{eid}.json"
        # Si por alguna razón existe, cambiamos el id (evita colisión rara)
        if final.exists():
            eid2 = _make_event_id()
            payload["id"] = eid2
            final = d / f"{ts_ms}_{eid2}.json"

        _atomic_write_json(final, payload)

        log(f"emit_event_ok dir={d.name} file={final.name} type={payload.get('type')!r}")
        return str(final)

    except Exception as e:
        log(f"emit_event_error dir={d} err={e!r} payload_type={payload.get('type')!r}")
        return None


# ============================================================
# 4) Emisión - UI (consume ui_helper.py)
# ============================================================
def emit_ui_event(payload: dict[str, Any]) -> Optional[str]:
    """
    Escribe un evento .json en la cola UI.
    """
    return _emit_event_to_dir(ui_events_dir(), payload)


def emit_modal(
    *,
    title: str,
    body: str,
    level: str = "info",
    actions: Optional[dict[str, Any]] = None,
    intent: str = "",
) -> Optional[str]:
    """
    Modal genérico:
      - type="modal"
      - intent puede ser "pair" para abrir formulario PAIR en ui_helper
    """
    payload: dict[str, Any] = {
        "type": "modal",
        "title": title,
        "body": body,
        "level": level,
    }
    if intent:
        payload["intent"] = intent
    if actions:
        payload["actions"] = actions
    return emit_ui_event(payload)


def emit_register_modal(*, title: str | None = None, body: str | None = None) -> Optional[str]:
    """
    Modal estándar para registro: intent=pair (abre formulario PAIR).
    """
    payload: dict[str, Any] = {
        "type": "modal",
        "intent": "pair",
        "title": title or "Sehcontrol - Registro requerido",
        "body": body
        or (
            "Este equipo aún no está registrado.\n\n"
            "Puedes generar tu código PAIR desde el panel."
        ),
        "level": "warning",
        "actions": {
            "primary": {"label": "REGISTRAR", "action": "open_register"},
            "secondary": {"label": "ABRIR PANEL", "action": "open_panel"},
        },
    }
    return emit_ui_event(payload)


# ============================================================
# 5) Emisión - AGENT (consume agent.py)
# ============================================================
def emit_agent_event(event_type: str, payload: dict[str, Any]) -> Optional[str]:
    """
    Envía evento para el agente (cola AGENT).
    Formato:
      { "type": "<event_type>", "payload": {...}, "id": "...", "ts": ... }
    """
    data: dict[str, Any] = {"type": event_type, "payload": payload or {}}
    return _emit_event_to_dir(agent_events_dir(), data)


# ============================================================
# 6) Lectura/consumo - UI
# ============================================================
def list_ui_events() -> list[Path]:
    d = ui_events_dir()
    try:
        files = list(d.glob("*.json"))
        # orden por nombre (ts_ms_...) y fallback por mtime
        return sorted(files, key=lambda p: (p.name, p.stat().st_mtime))
    except Exception as e:
        log(f"list_ui_events_error dir={d} err={e!r}")
        return []


def read_event(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        log(f"read_event_error file={path} err={e!r}")
        return {}


def consume_event(path: Path) -> None:
    """
    Marca evento como consumido (renombra a .done).
    Si el .done existe, agrega sufijo.
    Si falla rename, intenta borrar.
    """
    try:
        if not path.exists():
            return

        done = path.with_suffix(".done")
        if done.exists():
            # evita colisión
            done = path.with_suffix(f".{uuid.uuid4().hex[:6]}.done")

        os.replace(str(path), str(done))
        log(f"consume_event_ok file={path.name} -> {done.name}")

    except Exception as e:
        log(f"consume_event_error file={path} err={e!r}")
        try:
            path.unlink(missing_ok=True)
        except Exception:
            pass


# Compatibilidad: ui_helper.py llama list_events()
def list_events() -> list[Path]:
    return list_ui_events()


# ============================================================
# 7) Lectura - AGENT
# ============================================================
def list_agent_events() -> list[Path]:
    d = agent_events_dir()
    try:
        files = list(d.glob("*.json"))
        return sorted(files, key=lambda p: (p.name, p.stat().st_mtime))
    except Exception as e:
        log(f"list_agent_events_error dir={d} err={e!r}")
        return []
