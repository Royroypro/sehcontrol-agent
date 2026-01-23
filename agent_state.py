from __future__ import annotations

import json
import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any


# ============================================================
# 1) Lock best-effort (archivo .lock)
# ============================================================

@contextmanager
def _file_lock(lock_path: Path, *, timeout_s: float = 2.0, poll_s: float = 0.05):
    """
    Lock simple por creación de archivo exclusivo.
    - No es perfecto, pero suficiente para evitar carreras comunes.
    - Si se queda un lock colgado, expira por mtime (stale).
    """
    start = time.time()
    lock_path.parent.mkdir(parents=True, exist_ok=True)

    while True:
        try:
            # modo exclusivo: falla si existe
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_RDWR)
            os.write(fd, str(os.getpid()).encode("ascii", errors="ignore"))
            os.close(fd)
            break
        except FileExistsError:
            # lock viejo -> liberar
            try:
                age = time.time() - lock_path.stat().st_mtime
                if age > 30:
                    lock_path.unlink(missing_ok=True)
                    continue
            except Exception:
                pass

            if (time.time() - start) >= timeout_s:
                # no bloqueamos para siempre; seguimos sin lock (best-effort)
                yield
                return

            time.sleep(poll_s)
        except Exception:
            yield
            return

    try:
        yield
    finally:
        try:
            lock_path.unlink(missing_ok=True)
        except Exception:
            pass


# ============================================================
# 2) JSON helpers
# ============================================================

def _safe_read_json(p: Path) -> dict[str, Any]:
    """
    Lee JSON dict. Si está corrupto, lo renombra a .bad y retorna {}.
    """
    try:
        if not p.exists():
            return {}

        txt = p.read_text(encoding="utf-8", errors="strict")
        obj = json.loads(txt)
        return obj if isinstance(obj, dict) else {}
    except Exception:
        # backup del archivo corrupto (para debug)
        try:
            bad = p.with_suffix(p.suffix + ".bad")
            p.replace(bad)
        except Exception:
            pass
        return {}


def _atomic_write_json(p: Path, data: dict[str, Any]) -> None:
    """
    Escritura atómica: .tmp -> replace
    """
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


# ============================================================
# 3) API pública
# ============================================================

def load_state(state_file: str) -> dict[str, Any]:
    """
    Carga el estado del agente desde JSON.
    """
    p = Path(state_file)
    lock = p.with_suffix(p.suffix + ".lock")

    with _file_lock(lock):
        return _safe_read_json(p)


def save_state_merge(state_file: str, patch: dict[str, Any]) -> None:
    """
    Merge del estado:
    - Lee estado actual
    - Aplica patch (cur.update)
    - Si patch trae valores None, elimina esas llaves (opcional útil)
    - Escribe atómicamente
    """
    p = Path(state_file)
    lock = p.with_suffix(p.suffix + ".lock")

    patch = patch or {}

    with _file_lock(lock):
        cur = _safe_read_json(p)

        # aplicar patch
        for k, v in patch.items():
            if v is None:
                cur.pop(k, None)
            else:
                cur[k] = v

        _atomic_write_json(p, cur)
