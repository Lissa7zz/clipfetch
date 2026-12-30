from __future__ import annotations

import copy
import json
import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .runtime import data_dir

LOCK = threading.RLock()
_CACHE: dict[str, Any] | None = None
_CACHE_PATH: Path | None = None


def state_path() -> Path:
    return data_dir() / "state.json"


def _empty_state() -> dict[str, Any]:
    return {"settings": {}, "jobs": {}, "meta": {}}


def _load_locked() -> dict[str, Any]:
    global _CACHE, _CACHE_PATH
    path = state_path()
    if _CACHE is not None and path == _CACHE_PATH:
        return _CACHE
    state = _empty_state()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            state["settings"] = raw.get("settings") if isinstance(raw.get("settings"), dict) else {}
            state["jobs"] = raw.get("jobs") if isinstance(raw.get("jobs"), dict) else {}
            state["meta"] = raw.get("meta") if isinstance(raw.get("meta"), dict) else {}
    except (OSError, ValueError, TypeError):
        pass
    _CACHE = state
    _CACHE_PATH = path
    return state


def _write_locked(state: dict[str, Any]) -> None:
    path = state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def get_state_copy() -> dict[str, Any]:
    with LOCK:
        return copy.deepcopy(_load_locked())


def update_state(mutator: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    with LOCK:
        state = _load_locked()
        mutator(state)
        _write_locked(state)
        return copy.deepcopy(state)


def get_setting(key: str, default: Any = None) -> Any:
    with LOCK:
        return copy.deepcopy(_load_locked()["settings"].get(key, default))


def set_setting(key: str, value: Any) -> None:
    def mutate(state: dict[str, Any]) -> None:
        state["settings"][key] = value

    update_state(mutate)


def persisted_jobs() -> dict[str, dict[str, Any]]:
    with LOCK:
        jobs = _load_locked()["jobs"]
        return copy.deepcopy(jobs) if isinstance(jobs, dict) else {}


def save_persisted_jobs(jobs: dict[str, dict[str, Any]]) -> None:
    def mutate(state: dict[str, Any]) -> None:
        state["jobs"] = copy.deepcopy(jobs)

    update_state(mutate)


def reset_cache() -> None:
    global _CACHE, _CACHE_PATH
    with LOCK:
        _CACHE = None
        _CACHE_PATH = None
