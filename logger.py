from __future__ import annotations
from datetime import datetime, timezone

def log(msg: str) -> None:
    now = datetime.now(timezone.utc).astimezone()
    print(f"[{now.isoformat(timespec='seconds')}] {msg}", flush=True)
