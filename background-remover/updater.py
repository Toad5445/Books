"""Keeps the app up to date from GitHub without re-downloading anything.

On each launch the app asks GitHub which files are in the background-remover
folder on the main branch, and replaces any local file that differs. New code
takes effect the next time the app starts (the app offers a restart).
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import urllib.request

REPO = os.environ.get("BGR_REPO", "Toad5445/Books")
BRANCH = os.environ.get("BGR_BRANCH", "main")
FOLDER = "background-remover"
HERE = os.path.dirname(os.path.abspath(__file__))
UA = {"User-Agent": "background-remover-updater", "Accept": "application/vnd.github+json"}


def _get(url: str) -> bytes:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.read()


def _blob_sha(data: bytes) -> str:
    """The id git gives a file's contents, so local files can be compared with GitHub's."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def _local_bytes(path: str, rel: str) -> bytes | None:
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return None
    if rel.endswith(".bat"):
        data = data.replace(b"\r\n", b"\n")  # .bat files are stored with LF, used with CRLF
    return data


def check_for_updates() -> list[str]:
    """Download changed files. Returns the changed paths (relative to this folder).
    Raises on network errors; the caller ignores them and runs the current version."""
    branch = json.loads(_get(f"https://api.github.com/repos/{REPO}/branches/{BRANCH}"))
    commit = branch["commit"]["sha"]
    tree = json.loads(_get(f"https://api.github.com/repos/{REPO}/git/trees/{commit}?recursive=1"))

    changed = []
    prefix = FOLDER + "/"
    for item in tree.get("tree", []):
        if item.get("type") != "blob" or not item["path"].startswith(prefix):
            continue
        rel = item["path"][len(prefix):]
        path = os.path.join(HERE, *rel.split("/"))
        local = _local_bytes(path, rel)
        if local is not None and _blob_sha(local) == item["sha"]:
            continue
        data = _get(f"https://raw.githubusercontent.com/{REPO}/{commit}/{item['path']}")
        if _blob_sha(data) != item["sha"]:
            continue  # incomplete download; try again next launch
        if rel.endswith(".bat"):
            data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".new"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
        changed.append(rel)

    if "requirements.txt" in changed:
        python = os.path.join(os.path.dirname(sys.executable), "python.exe")
        if not os.path.exists(python):
            python = sys.executable
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.call(
            [python, "-m", "pip", "install", "-q", "-r", os.path.join(HERE, "requirements.txt")],
            creationflags=flags,
        )
    return changed


if __name__ == "__main__":
    print(check_for_updates() or "Up to date.")
