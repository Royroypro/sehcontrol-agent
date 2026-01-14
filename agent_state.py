from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def load_state(state_file: str) -> dict[str, Any]:
    try:
        p = Path(state_file)
        if p.exists():
            data = json.loads(p.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
    except Exception:
        pass
    return {}


def save_state_merge(state_file: str, patch: dict[str, Any]) -> None:
    try:
        p = Path(state_file)
        cur: dict[str, Any] = {}
        if p.exists():
            try:
                cur0 = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(cur0, dict):
                    cur = cur0
            except Exception:
                cur = {}

        cur.update(patch or {})
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass
