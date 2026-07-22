# commands_engine.py — Canal de comandos bajo demanda (panel -> agente)
#
# Contrato (GET /client/policy -> "commands"):
#   [{ "id": 42, "command": "start_sehcontrol", "args": null }, ...]
#
# - Whitelist: start_sehcontrol, restart_sehcontrol
# - Ignora cualquier "command" desconocido (sin ack, sin registro de done)
# - Dedupe por "id": una vez ejecutado, no se repite el efecto físico;
#   solo se reconfirma el resultado guardado hasta que el backend deje de reenviarlo

from __future__ import annotations

from typing import Any

from logger import log
from seh_runtime import is_process_running, kill_process, start_sehcontrol_only

WHITELIST = {"start_sehcontrol", "restart_sehcontrol"}
MAX_DETAIL_LEN = 500


def _run_command(command: str, seh_proc: str, seh_exe: str) -> dict[str, Any]:
    try:
        if command == "start_sehcontrol":
            if not is_process_running(seh_proc):
                start_sehcontrol_only(seh_exe)
        elif command == "restart_sehcontrol":
            kill_process(seh_proc)
            start_sehcontrol_only(seh_exe)
        return {"status": "done"}
    except Exception as e:
        return {"status": "failed", "detail": str(e)[:MAX_DETAIL_LEN]}


def process_commands(
    commands: list[dict] | None,
    seh_proc: str,
    seh_exe: str,
    done_map: dict[str, Any],
) -> tuple[dict[str, Any], list[dict]]:
    """
    done_map: {str(id): {"status": ..., "detail": ...}} ya ejecutados (persistido en state).
    Retorna (done_map_actualizado, acks).
    """
    acks: list[dict] = []

    for cmd in commands or []:
        cid = cmd.get("id")
        if cid is None:
            continue

        key = str(cid)

        if key in done_map:
            acks.append({"id": cid, **done_map[key]})
            continue

        name = cmd.get("command")
        if name not in WHITELIST:
            log(f"command_ignored_unknown id={cid} command={name!r}")
            continue

        log(f"command_exec id={cid} command={name!r}")
        result = _run_command(name, seh_proc, seh_exe)
        done_map[key] = result
        acks.append({"id": cid, **result})

    return done_map, acks
