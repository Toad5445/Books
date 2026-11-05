"""Background Remover: drop or pick a picture, name it, and save a copy with
the background removed (a transparent PNG)."""

from __future__ import annotations

import os
import queue
import re
import subprocess
import sys
import threading
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import tkinter as tk  # noqa: E402
from tkinter import filedialog, messagebox  # noqa: E402

from PIL import Image, ImageDraw, ImageTk  # noqa: E402

import settings  # noqa: E402
import shortcuts  # noqa: E402

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
except Exception:  # drag and drop is a bonus; clicking still works without it
    TkinterDnD = None

IMAGE_TYPES = [
    ("Pictures", "*.jpg *.jpeg *.png *.webp *.bmp *.tif *.tiff *.gif *.jfif"),
    ("All files", "*.*"),
]
ICON_LABELS = {"wand": "Magic wand", "cutout": "Cut-out person", "photo": "Half-erased photo"}

BG = "#f4f5f8"
CARD = "#ffffff"
TEXT = "#1f2330"
MUTED = "#6b7285"
ACCENT = "#6d5dfc"
ACCENT_DARK = "#5847e8"
BORDER = "#c9cede"
LOG = os.path.join(settings.DIR, "log.txt")


def log(msg: str) -> None:
    try:
        os.makedirs(settings.DIR, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(msg.rstrip() + "\n")
    except OSError:
        pass


def clean_name(name: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name).strip().rstrip(".")
    if name.lower().endswith(".png"):
        name = name[:-4].rstrip()
    return name


def checkerboard(w: int, h: int, cell: int) -> Image.Image:
    im = Image.new("RGB", (w, h), "#ffffff")
    d = ImageDraw.Draw(im)
    for y in range(0, h, cell):
        for x in range(0, w, cell):
            if (x // cell + y // cell) % 2:
                d.rectangle([x, y, x + cell - 1, y + cell - 1], fill="#e3e6ee")
    return im


class App:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.cfg = settings.load()
        self.s = max(1.0, root.winfo_fpixels("1i") / 96)  # display scaling (125%, 150%...)
        self.events: queue.Queue = queue.Queue()
        self.jobs: queue.Queue = queue.Queue()
        self.engine = None
        self.source: str | None = None
        self.result: Image.Image | None = None
        self.busy = False
        self.last_saved: str | None = None
        self._photo = None
        self.zone_image: Image.Image | None = None
        self.zone_label = ""

        root.title("Background Remover")
        root.configure(bg=BG)
        self.set_window_icon()
        self.build()
        root.after(100, self.pump)
        threading.Thread(target=self.worker, daemon=True).start()
        threading.Thread(target=self.update_check, daemon=True).start()

    # ---------- layout ----------
    def px(self, n: float) -> int:
        return int(n * self.s)

    def build(self) -> None:
        r = self.root
        font = ("Segoe UI", 10)
        bold = ("Segoe UI Semibold", 10)

        menubar = tk.Menu(r)
        opts = tk.Menu(menubar, tearoff=0)
        self.icon_var = tk.StringVar(value=self.cfg["icon"])
        icons = tk.Menu(opts, tearoff=0)
        for key, label in ICON_LABELS.items():
            icons.add_radiobutton(label=label, value=key, variable=self.icon_var, command=self.change_icon)
        opts.add_cascade(label="App icon", menu=icons)
        opts.add_command(label="Re-create desktop shortcut", command=self.change_icon)
        opts.add_separator()
        opts.add_command(label="Open log file", command=lambda: os.path.exists(LOG) and os.startfile(LOG))
        menubar.add_cascade(label="Options", menu=opts)
        r.config(menu=menubar)

        pad = self.px(18)
        outer = tk.Frame(r, bg=BG)
        outer.pack(fill="both", expand=True, padx=pad, pady=(self.px(10), pad))

        # update banner (hidden until an update arrives)
        self.banner = tk.Frame(outer, bg="#e8f5e9")
        tk.Label(self.banner, text="A new version was installed.", bg="#e8f5e9", fg="#1b5e20", font=font).pack(
            side="left", padx=self.px(10), pady=self.px(6)
        )
        tk.Button(
            self.banner, text="Restart now", command=self.restart, relief="flat", bg="#2e7d32", fg="white",
            activebackground="#1b5e20", activeforeground="white", font=bold, cursor="hand2", bd=0,
            padx=self.px(10), pady=self.px(2),
        ).pack(side="right", padx=self.px(8))

        # drop zone
        self.zw, self.zh = self.px(520), self.px(340)
        self.zone = tk.Canvas(outer, width=self.zw, height=self.zh, bg=CARD, highlightthickness=0, cursor="hand2")
        self.zone.pack(fill="x")
        self.zone.bind("<Button-1>", lambda e: self.browse())
        if TkinterDnD is not None:
            self.zone.drop_target_register(DND_FILES)
            self.zone.dnd_bind("<<Drop>>", self.on_drop)
            self.zone.dnd_bind("<<DropEnter>>", lambda e: self.draw_zone(hover=True) or e.action)
            self.zone.dnd_bind("<<DropLeave>>", lambda e: self.draw_zone() or e.action)
        self.draw_zone()

        form = tk.Frame(outer, bg=BG)
        form.pack(fill="x", pady=(self.px(14), 0))
        form.columnconfigure(1, weight=1)

        tk.Label(form, text="File name", bg=BG, fg=TEXT, font=bold).grid(row=0, column=0, sticky="w")
        name_box = tk.Frame(form, bg=CARD, highlightthickness=1, highlightbackground=BORDER, highlightcolor=ACCENT)
        name_box.grid(row=0, column=1, columnspan=2, sticky="ew", padx=(self.px(10), 0), pady=self.px(4))
        self.name_var = tk.StringVar()
        self.name_entry = tk.Entry(name_box, textvariable=self.name_var, font=font, relief="flat", bg=CARD, fg=TEXT)
        self.name_entry.pack(side="left", fill="x", expand=True, padx=self.px(6), pady=self.px(5))
        self.name_entry.bind("<Return>", lambda e: self.go())
        tk.Label(name_box, text=".png", bg=CARD, fg=MUTED, font=font).pack(side="right", padx=self.px(6))

        tk.Label(form, text="Save to", bg=BG, fg=TEXT, font=bold).grid(row=1, column=0, sticky="w")
        self.dir_label = tk.Label(form, bg=BG, fg=MUTED, font=font, anchor="w")
        self.dir_label.grid(row=1, column=1, sticky="ew", padx=(self.px(10), self.px(8)), pady=self.px(4))
        tk.Button(
            form, text="Change…", command=self.change_dir, relief="flat", bg="#e7e9f0", fg=TEXT,
            activebackground="#d9dce6", font=font, cursor="hand2", bd=0, padx=self.px(10), pady=self.px(3),
        ).grid(row=1, column=2, sticky="e")
        self.show_dir()

        self.button = tk.Button(
            outer, text="Remove background", command=self.go, relief="flat", bg=ACCENT, fg="white",
            activebackground=ACCENT_DARK, activeforeground="white", disabledforeground="#d9d5ff",
            font=("Segoe UI Semibold", 12), cursor="hand2", bd=0, pady=self.px(9),
        )
        self.button.pack(fill="x", pady=(self.px(14), self.px(8)))

        bottom = tk.Frame(outer, bg=BG)
        bottom.pack(fill="x")
        self.status = tk.Label(bottom, text="", bg=BG, fg=MUTED, font=font, anchor="w", justify="left")
        self.status.pack(side="left", fill="x", expand=True)
        self.open_btn = tk.Label(bottom, text="Show in folder", bg=BG, fg=ACCENT, font=("Segoe UI", 10, "underline"),
                                 cursor="hand2")
        self.open_btn.bind("<Button-1>", lambda e: self.show_in_folder())

        self.refresh_button()
        self.set_status("Getting the AI model ready…")
        r.resizable(False, False)

    def draw_zone(self, hover: bool = False) -> None:
        z = self.zone
        z.delete("all")
        m = self.px(6)
        color = ACCENT if hover else BORDER
        if self.zone_image is not None:
            self._photo = ImageTk.PhotoImage(self.zone_image)
            z.create_image(self.zw // 2, self.zh // 2 - self.px(8), image=self._photo)
            if self.zone_label:
                z.create_text(self.zw // 2, self.zh - self.px(16), text=self.zone_label, fill=MUTED,
                              font=("Segoe UI", 9))
            z.create_rectangle(m, m, self.zw - m, self.zh - m, outline=color, width=self.px(2) if hover else 1)
            return
        z.create_rectangle(m, m, self.zw - m, self.zh - m, outline=color, width=self.px(2), dash=(8, 6))
        cx, cy = self.zw // 2, self.zh // 2
        # simple picture glyph
        w, h = self.px(54), self.px(42)
        z.create_rectangle(cx - w // 2, cy - self.px(70), cx + w // 2, cy - self.px(70) + h, outline=color,
                           width=self.px(2))
        z.create_oval(cx - self.px(16), cy - self.px(63), cx - self.px(6), cy - self.px(53), outline=color,
                      width=self.px(2))
        z.create_line(cx - w // 2 + self.px(4), cy - self.px(34), cx - self.px(6), cy - self.px(48),
                      cx + self.px(4), cy - self.px(40), cx + self.px(12), cy - self.px(52),
                      cx + w // 2 - self.px(4), cy - self.px(34), fill=color, width=self.px(2))
        z.create_text(cx, cy + self.px(6), text="Drop a picture here", fill=TEXT, font=("Segoe UI Semibold", 14))
        hint = "or click to choose one" if TkinterDnD is not None else "Click to choose a picture"
        z.create_text(cx, cy + self.px(34), text=hint, fill=MUTED, font=("Segoe UI", 10))

    def preview(self, im: Image.Image, transparent: bool, label: str) -> None:
        box_w, box_h = self.zw - self.px(28), self.zh - self.px(48)
        im = im.copy()
        im.thumbnail((box_w, box_h), Image.LANCZOS)
        if transparent:
            bg = checkerboard(im.width, im.height, self.px(10)).convert("RGBA")
            bg.alpha_composite(im.convert("RGBA"))
            im = bg
        self.zone_image, self.zone_label = im.convert("RGB"), label
        self.draw_zone()

    # ---------- actions ----------
    def browse(self) -> None:
        if self.busy:
            return
        path = filedialog.askopenfilename(title="Choose a picture", filetypes=IMAGE_TYPES)
        if path:
            self.load(path)

    def on_drop(self, event):
        paths = [p for p in self.root.tk.splitlist(event.data) if os.path.isfile(p)]
        if paths and not self.busy:
            self.load(paths[0])
            if len(paths) > 1:
                self.set_status("Only the first picture was used. Drop pictures one at a time.")
        else:
            self.draw_zone()
        return event.action

    def load(self, path: str) -> None:
        try:
            with Image.open(path) as im:
                from PIL import ImageOps

                im = ImageOps.exif_transpose(im)
                im.load()
                shown = im.convert("RGBA")
        except Exception:
            messagebox.showerror("Can't open this file", f"This doesn't look like a picture:\n{path}")
            return
        self.source = path
        self.result = None
        self.last_saved = None
        self.open_btn.pack_forget()
        self.name_var.set(clean_name(os.path.splitext(os.path.basename(path))[0]) + "_nobg")
        self.preview(shown, transparent=shown.mode == "RGBA" and shown.getextrema()[3][0] < 255,
                     label=os.path.basename(path))
        self.set_status(self.ready_text())
        self.refresh_button()
        self.name_entry.focus_set()
        self.name_entry.icursor("end")

    def go(self) -> None:
        if self.busy:
            return
        if not self.source:
            self.browse()
            return
        name = clean_name(self.name_var.get())
        if not name:
            messagebox.showwarning("Name needed", "Type a name for the new picture.")
            return
        os.makedirs(self.cfg["save_dir"], exist_ok=True)
        out = os.path.join(self.cfg["save_dir"], name + ".png")
        if os.path.exists(out) and out != self.last_saved:
            if not messagebox.askyesno("Replace file?", f"{name}.png already exists in that folder.\nReplace it?"):
                return
        if self.result is not None:  # already done for this picture; just save under the new name
            self.save(self.result, out)
            return
        self.busy = True
        self.refresh_button()
        self.set_status("Removing the background…" if self.engine else
                        "Getting the AI model ready… your picture is next.")
        self.jobs.put((self.source, out))

    def save(self, im: Image.Image, out: str) -> None:
        try:
            im.save(out, "PNG")
        except Exception as e:
            messagebox.showerror("Couldn't save", f"{out}\n\n{e}")
            return
        self.last_saved = out
        self.set_status(f"Saved {os.path.basename(out)}")
        self.open_btn.pack(side="right")

    def change_dir(self) -> None:
        d = filedialog.askdirectory(title="Where should pictures be saved?", initialdir=self.cfg["save_dir"])
        if d:
            self.cfg["save_dir"] = os.path.normpath(d)
            settings.save(self.cfg)
            self.show_dir()

    def show_dir(self) -> None:
        d = self.cfg["save_dir"]
        short = d if len(d) <= 48 else "…" + d[-47:]
        self.dir_label.config(text=short)

    def show_in_folder(self) -> None:
        if self.last_saved and os.path.exists(self.last_saved):
            subprocess.Popen(["explorer", "/select,", os.path.normpath(self.last_saved)])

    def change_icon(self) -> None:
        self.cfg["icon"] = self.icon_var.get()
        settings.save(self.cfg)
        self.set_window_icon()
        try:
            shortcuts.install(self.cfg["icon"])
        except Exception:
            log(traceback.format_exc())
            messagebox.showerror("Couldn't update the shortcut", "See Options → Open log file for details.")
            return
        self.set_status("Icon changed. A pinned taskbar icon may update after you sign out and back in.")

    def set_window_icon(self) -> None:
        try:
            self.root.iconbitmap(default=shortcuts.icon_path(self.cfg["icon"]))
        except Exception:
            pass

    def restart(self) -> None:
        subprocess.Popen([sys.executable, os.path.join(HERE, "app.py")], cwd=HERE)
        self.root.destroy()

    # ---------- status ----------
    def ready_text(self) -> str:
        if self.engine is None:
            return "Getting the AI model ready…"
        return f"Ready (using your {self.engine.device})."

    def set_status(self, text: str) -> None:
        self.status.config(text=text)

    def refresh_button(self) -> None:
        if self.busy:
            self.button.config(state="disabled", text="Working…", bg="#a49bfd", cursor="watch")
        else:
            self.button.config(state="normal", text="Remove background" if self.source else "Choose a picture…",
                               bg=ACCENT, cursor="hand2")

    # ---------- background threads ----------
    def worker(self) -> None:
        try:
            from engine import Engine

            engine = Engine()
            self.events.put(("engine", engine))
        except Exception:
            self.events.put(("fatal", traceback.format_exc()))
            return
        while True:
            src, out = self.jobs.get()
            try:
                im = engine.remove(src)
                self.events.put(("done", (src, out, im)))
            except Exception:
                self.events.put(("error", traceback.format_exc()))

    def update_check(self) -> None:
        try:
            import updater

            changed = updater.check_for_updates()
            if changed:
                log("Updated: " + ", ".join(changed))
                self.events.put(("updated", changed))
        except Exception as e:
            log(f"Update check skipped: {e}")

    def pump(self) -> None:
        try:
            while True:
                kind, data = self.events.get_nowait()
                if kind == "engine":
                    self.engine = data
                    if not self.busy:
                        self.set_status(self.ready_text())
                    elif self.source:
                        self.set_status("Removing the background…")
                elif kind == "done":
                    src, out, im = data
                    self.busy = False
                    self.refresh_button()
                    if src == self.source:
                        self.result = im
                        self.preview(im, transparent=True, label="Background removed")
                        self.save(im, out)
                elif kind == "error":
                    log(data)
                    self.busy = False
                    self.refresh_button()
                    self.set_status("Something went wrong with that picture.")
                    messagebox.showerror("Couldn't remove the background", data.strip().splitlines()[-1])
                elif kind == "fatal":
                    log(data)
                    self.busy = False
                    self.button.config(state="disabled", text="Not available")
                    self.set_status("The AI model couldn't start. See Options → Open log file.")
                    messagebox.showerror(
                        "Couldn't start",
                        "The background-removal model couldn't load. Try running setup.bat again.\n\n"
                        + data.strip().splitlines()[-1],
                    )
                elif kind == "updated":
                    self.banner.pack(fill="x", pady=(0, self.px(10)), before=self.zone)
        except queue.Empty:
            pass
        self.root.after(100, self.pump)


def main() -> None:
    if sys.stderr is None or sys.stdout is None:  # pythonw has no console
        os.makedirs(settings.DIR, exist_ok=True)
        out = open(LOG, "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or out
        sys.stderr = sys.stderr or out
    if sys.platform == "win32":
        import ctypes

        try:  # group with the pinned taskbar shortcut
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(shortcuts.APP_ID)
        except Exception:
            pass
        try:  # sharp text on high-resolution screens
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    root = TkinterDnD.Tk() if TkinterDnD is not None else tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        log(traceback.format_exc())
        raise
