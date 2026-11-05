"""Background Remover: drop or pick a picture, name it, and save a copy with
the background removed (a transparent PNG).

The window is a small web page (ui/) shown in a native Windows window by
pywebview. This file is the bridge: the page calls the methods of Api.
"""

from __future__ import annotations

import base64
import ctypes
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import threading
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import settings  # noqa: E402
import shortcuts  # noqa: E402

LOG = os.path.join(settings.DIR, "log.txt")
INBOX = os.path.join(settings.DIR, "inbox")  # pasted pictures land here
ICON_LABELS = {"wand": "Magic wand", "cutout": "Cut-out", "photo": "Photo"}
PREVIEW_MAX = 1600


def log(msg: str) -> None:
    try:
        os.makedirs(settings.DIR, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S  ") + msg.rstrip() + "\n")
    except OSError:
        pass


def clean_name(name: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name or "").strip().rstrip(".")
    if name.lower().endswith(".png"):
        name = name[:-4].rstrip()
    return name


def human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return ""


def data_url(im, fmt: str) -> str:
    from PIL import Image

    im = im.copy()
    im.thumbnail((PREVIEW_MAX, PREVIEW_MAX), Image.LANCZOS)
    buf = io.BytesIO()
    if fmt == "jpeg":
        im.convert("RGB").save(buf, "JPEG", quality=88)
    else:
        im.save(buf, "WEBP", quality=92)
    return f"data:image/{fmt};base64," + base64.b64encode(buf.getvalue()).decode()


def system_dark() -> bool:
    try:
        import winreg

        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        return winreg.QueryValueEx(key, "AppsUseLightTheme")[0] == 0
    except Exception:
        return False


def write_theme(pref: str) -> None:
    """Hand the saved theme to the page before it draws (see ui/index.html)."""
    try:
        with open(os.path.join(HERE, "ui", "theme.js"), "w", encoding="utf-8") as f:
            f.write(f"window.BGR_THEME = {json.dumps(pref)};\n")
    except OSError:
        pass


class Api:
    """Everything the page can ask for. Names starting with _ stay private."""

    def __init__(self) -> None:
        self._cfg = settings.load()
        self._window = None
        self._engine = None
        self._engine_error: str | None = None
        self._engine_ready = threading.Event()
        self._job = threading.Lock()
        self._source: str | None = None
        self._source_name = ""
        self._result = None
        self._last_saved: str | None = None
        threading.Thread(target=self._load_engine, daemon=True).start()

    # ----- start-up -----
    def _load_engine(self) -> None:
        try:
            from engine import Engine

            self._engine = Engine()
        except Exception:
            self._engine_error = traceback.format_exc()
            log(self._engine_error)
        self._engine_ready.set()

    def init(self) -> dict:
        return {
            "theme": self._cfg["theme"],
            "icon": self._cfg["icon"],
            "icons": [{"key": k, "label": v, "src": f"../icons/{k}.png"} for k, v in ICON_LABELS.items()],
            "folder": self._folder(),
        }

    def engine_status(self) -> dict:
        self._engine_ready.wait()
        if self._engine is None:
            return {"ok": False, "error": (self._engine_error or "").strip().splitlines()[-1:]}
        return {"ok": True, "device": "GPU" if self._engine.device == "graphics card" else "CPU"}

    def check_updates(self) -> dict:
        try:
            import updater

            changed = updater.check_for_updates()
            if changed:
                log("Updated: " + ", ".join(changed))
            return {"changed": len(changed)}
        except Exception as e:
            log(f"Update check skipped: {e}")
            return {"changed": 0}

    # ----- pictures -----
    def _load(self, path: str, display_name: str | None = None) -> dict:
        from PIL import Image, ImageOps

        try:
            with Image.open(path) as im:
                im = ImageOps.exif_transpose(im)
                im.load()
        except Exception:
            return {"error": "That file isn’t a picture this app can open."}
        name = display_name or os.path.basename(path)
        self._source, self._source_name = path, name
        self._result, self._last_saved = None, None
        has_alpha = im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info
        return {
            "name": name,
            "default_name": clean_name(os.path.splitext(name)[0]) + "_nobg",
            "width": im.width,
            "height": im.height,
            "size": human_size(os.path.getsize(path)),
            "preview": data_url(im.convert("RGBA") if has_alpha else im, "webp" if has_alpha else "jpeg"),
        }

    def browse(self):
        import webview

        kinds = ("Pictures (*.jpg;*.jpeg;*.png;*.webp;*.bmp;*.tif;*.tiff;*.gif;*.jfif)", "All files (*.*)")
        paths = self._window.create_file_dialog(webview.FileDialog.OPEN, file_types=kinds)
        if not paths:
            return None
        return self._load(paths[0] if isinstance(paths, (list, tuple)) else paths)

    def load_data(self, name: str, url: str) -> dict:
        """A picture sent by the page itself (pasted, or dropped when the path wasn't available)."""
        try:
            raw = base64.b64decode(url.split(",", 1)[1])
            os.makedirs(INBOX, exist_ok=True)
            for old in os.listdir(INBOX):
                try:
                    os.remove(os.path.join(INBOX, old))
                except OSError:
                    pass
            safe = clean_name(os.path.basename(name)) or "picture"
            path = os.path.join(INBOX, safe if "." in safe else safe + ".png")
            with open(path, "wb") as f:
                f.write(raw)
        except Exception:
            log(traceback.format_exc())
            return {"error": "Couldn’t read that picture."}
        return self._load(path, os.path.basename(name) or "pasted.png")

    def _on_drop(self, event) -> None:
        files = (event.get("dataTransfer") or {}).get("files") or []
        path = next((f.get("pywebviewFullPath") for f in files if f.get("pywebviewFullPath")), None)
        if not path or self._job.locked():
            return
        self._js("bgr.dropStarted()")
        info = self._load(path)
        self._js(f"bgr.loaded({json.dumps(info)})")

    def clear(self) -> None:
        self._source, self._result, self._last_saved = None, None, None

    def remove(self, name: str, overwrite: bool = False) -> dict:
        name = clean_name(name)
        if not self._source:
            return {"status": "error", "message": "Choose a picture first."}
        if not name:
            return {"status": "error", "message": "Type a name for the new picture."}
        folder = self._cfg["save_dir"]
        out = os.path.join(folder, name + ".png")
        if os.path.exists(out) and not overwrite and out != self._last_saved:
            return {"status": "exists", "file": name + ".png", "folder": self._folder()["name"]}

        with self._job:
            seconds = None
            preview = None
            if self._result is None:
                self._engine_ready.wait()
                if self._engine is None:
                    return {"status": "error", "message": "The model couldn’t start. Options → Open log file."}
                source = self._source
                t0 = time.perf_counter()
                try:
                    result = self._engine.remove(source)
                except Exception:
                    log(traceback.format_exc())
                    return {"status": "error", "message": "Couldn’t remove the background from this picture."}
                seconds = time.perf_counter() - t0
                if source != self._source:  # a different picture was opened meanwhile
                    return {"status": "error", "message": "Cancelled."}
                self._result = result
                preview = data_url(result, "webp")
            try:
                os.makedirs(folder, exist_ok=True)
                self._result.save(out, "PNG")
            except Exception as e:
                log(traceback.format_exc())
                return {"status": "error", "message": f"Couldn’t save: {e}"}
            self._last_saved = out
            return {"status": "saved", "file": name + ".png", "folder": self._folder()["name"],
                    "preview": preview, "seconds": seconds}

    # ----- settings -----
    def _folder(self) -> dict:
        path = self._cfg["save_dir"]
        return {"path": path, "name": os.path.basename(path.rstrip("\\/")) or path}

    def change_folder(self):
        import webview

        picked = self._window.create_file_dialog(webview.FileDialog.FOLDER, directory=self._cfg["save_dir"])
        if not picked:
            return None
        self._cfg["save_dir"] = os.path.normpath(picked[0] if isinstance(picked, (list, tuple)) else picked)
        settings.save(self._cfg)
        return self._folder()

    def set_theme(self, pref: str) -> None:
        if pref in ("light", "dark", "auto"):
            self._cfg["theme"] = pref
            settings.save(self._cfg)
            write_theme(pref)
            self._title_bar()

    def set_icon(self, key: str) -> dict:
        if key not in ICON_LABELS:
            return {"ok": False, "message": "Unknown icon."}
        self._cfg["icon"] = key
        settings.save(self._cfg)
        try:
            shortcuts.install(key)
        except Exception:
            log(traceback.format_exc())
            return {"ok": False, "message": "Couldn’t update the shortcut. Options → Open log file."}
        return {"ok": True, "message": "Icon changed. A pinned taskbar icon may update after you sign in again."}

    def show_in_folder(self) -> None:
        if self._last_saved and os.path.exists(self._last_saved):
            subprocess.Popen(["explorer", "/select,", os.path.normpath(self._last_saved)])

    def open_log(self) -> None:
        if os.path.exists(LOG):
            os.startfile(LOG)

    def restart(self) -> None:
        subprocess.Popen([sys.executable, os.path.join(HERE, "app.py")], cwd=HERE)
        self._window.destroy()

    # ----- window plumbing -----
    def _js(self, code: str) -> None:
        try:
            self._window.evaluate_js(code)
        except Exception:
            log(traceback.format_exc())

    def _dark(self) -> bool:
        t = self._cfg["theme"]
        return t == "dark" or (t == "auto" and system_dark())

    def _title_bar(self) -> None:
        """Match the Windows title bar to the app's light or dark look."""
        try:
            hwnd = self._window.native.Handle.ToInt32()
            value = ctypes.c_int(1 if self._dark() else 0)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(value), ctypes.sizeof(value))
        except Exception:
            pass


def main() -> None:
    if sys.stderr is None or sys.stdout is None:  # pythonw has no console
        os.makedirs(settings.DIR, exist_ok=True)
        out = open(LOG, "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or out
        sys.stderr = sys.stderr or out
    if sys.platform == "win32":
        try:  # group with the pinned taskbar shortcut
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(shortcuts.APP_ID)
        except Exception:
            pass

    import webview
    from webview.dom import DOMEventHandler

    api = Api()
    write_theme(api._cfg["theme"])
    page = os.path.join(HERE, "ui", "index.html")
    window = webview.create_window(
        "Background Remover",
        # A plain file:// address: Windows treats "?..." after a file name as part of the
        # name, so the theme is handed over in theme.js instead of the address.
        url=pathlib.Path(page).as_uri(),
        js_api=api,
        width=900,
        height=700,
        min_size=(620, 540),
        background_color="#131312" if api._dark() else "#f4f2ee",
    )
    api._window = window

    def on_loaded():
        api._title_bar()
        doc = window.dom.document
        doc.events.dragenter += DOMEventHandler(lambda e: None, True, False)
        doc.events.dragover += DOMEventHandler(lambda e: None, True, False, debounce=500)
        doc.events.drop += DOMEventHandler(api._on_drop, True, False)

    def on_shown():
        api._title_bar()

    window.events.loaded += on_loaded
    window.events.shown += on_shown
    webview.start(icon=shortcuts.icon_path(api._cfg["icon"]), private_mode=False,
                  storage_path=os.path.join(settings.DIR, "webview"))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        log(traceback.format_exc())
        raise
