"""
Tab registry — maps short IDs to URLs, persisted in .current_tab.json
"""

import fcntl
import json
import random
import string
from contextlib import contextmanager
from pathlib import Path

REGISTRY_FILE = Path(".current_tab.json")
_LOCK_FILE = Path(".current_tab.lock")


@contextmanager
def _locked():
    """File lock — prevents concurrent agents from corrupting the JSON registry."""
    lock = open(_LOCK_FILE, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(lock, fcntl.LOCK_UN)
        lock.close()


def _load() -> dict:
    if REGISTRY_FILE.exists():
        return json.loads(REGISTRY_FILE.read_text())
    return {"current": None, "tabs": {}}


def _save(data: dict):
    REGISTRY_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2))


def _new_id(existing: set) -> str:
    while True:
        chars = string.ascii_letters + string.digits
        id_ = "".join(random.choices(chars, k=5))
        if id_ not in existing:
            return id_


def register(url: str, title: str = "") -> str:
    """Register a URL, return its short ID (reuse if already exists)."""
    with _locked():
        data = _load()
        for id_, entry in data["tabs"].items():
            if entry["url"] == url:
                data["current"] = id_
                _save(data)
                return id_
        id_ = _new_id(set(data["tabs"].keys()))
        data["tabs"][id_] = {"url": url, "title": title}
        data["current"] = id_
        _save(data)
        return id_


def resolve(id_: str) -> str | None:
    """Get URL for a short ID."""
    return _load()["tabs"].get(id_, {}).get("url")


def set_current(id_: str):
    with _locked():
        data = _load()
        data["current"] = id_
        _save(data)


def get_current() -> tuple[str, str] | tuple[None, None]:
    """Returns (id, url) of current tab."""
    data = _load()
    id_ = data.get("current")
    if id_ and id_ in data["tabs"]:
        return id_, data["tabs"][id_]["url"]
    return None, None


def list_tabs() -> list[dict]:
    data = _load()
    current = data.get("current")
    return [
        {"id": id_, "url": e["url"], "title": e["title"], "current": id_ == current}
        for id_, e in data["tabs"].items()
    ]
