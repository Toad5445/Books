"""Remembers the save folder, icon and theme between runs (in %APPDATA%\\BackgroundRemover)."""

from __future__ import annotations

import json
import os

DIR = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "BackgroundRemover")
FILE = os.path.join(DIR, "settings.json")


def downloads_folder() -> str:
    try:  # the real Downloads folder, even if it was moved (e.g. to another drive)
        from win32com.shell import shell

        return shell.SHGetKnownFolderPath(shell.FOLDERID_Downloads)
    except Exception:
        return os.path.join(os.path.expanduser("~"), "Downloads")


def load() -> dict:
    data = {}
    try:
        with open(FILE, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        pass
    if not data.get("save_dir") or not os.path.isdir(data["save_dir"]):
        data["save_dir"] = downloads_folder()
    data.setdefault("icon", "wand")
    if data.get("theme") not in ("light", "dark", "auto"):
        data["theme"] = "auto"
    return data


def save(data: dict) -> None:
    os.makedirs(DIR, exist_ok=True)
    with open(FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
