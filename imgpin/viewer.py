"""The window itself. Run by the CLI as: python -m imgpin.viewer SPEC_JSON"""
import ctypes
import ctypes.util
import io
import json
import os
import subprocess
import sys
import tkinter as tk

from PIL import Image, ImageOps, ImageTk

from . import registry
from .monitors import Monitors, bounds, bring_back
from .source import newest, signature

POLL_MS = 700
MONITOR_MS = 1000
MIN_SIZE = 100
KEYCODE_C = 54      # physical C key in X11: works in non-Latin layouts too


def load(path):
    with Image.open(path) as src:
        img = ImageOps.exif_transpose(src)
        if "A" in img.getbands() or "transparency" in img.info:
            img = img.convert("RGBA")
            flat = Image.new("RGBA", img.size, "#202329")
            return Image.alpha_composite(flat, img).convert("RGB")
        return img.convert("RGB")


def scale_to_screen(img, w, h, mode):
    if mode == "auto":
        ratio = (img.width / img.height) / (w / h)
        mode = "fill" if 0.8 <= ratio <= 1.25 else "fit"
    resize = ImageOps.fit if mode == "fill" else ImageOps.contain
    return resize(img, (w, h), Image.LANCZOS)


def compose(img, monitors, mode):
    """One picture for the whole X screen, with `img` scaled to each monitor."""
    canvas = Image.new("RGB", bounds(monitors), img.getpixel((0, 0)))
    for x, y, w, h in monitors:
        part = scale_to_screen(img, w, h, mode)
        canvas.paste(part, (x + (w - part.width) // 2, y + (h - part.height) // 2))
    return canvas


class Viewer:
    def __init__(self, spec):
        self.spec = spec
        self.pin_id = None
        self.signature = signature(spec["path"])
        self.img = load(spec["path"])
        self.size = list(spec["size"])

        self.root = root = tk.Tk()
        self.monitor_source = Monitors((root.winfo_screenwidth(), root.winfo_screenheight()))
        self.monitors = self.monitor_source.get() or self.monitor_source.fallback
        self.title = f"imgpin-{os.getpid()}"
        root.title(self.title)
        self.label = tk.Label(root, bd=0)
        self.label.pack(fill="both", expand=True)
        self.label.bind("<Button-3>", lambda e: self.quit())

        # Workspaces and the "below" layer belong to the window manager, so such
        # pins must be managed windows; "splash" keeps them free of a frame.
        self.managed = spec["bg"] or spec["workspace"] is not None
        if self.managed:
            root.wm_attributes("-type", "splash")
            root.wm_attributes("-alpha", 0.0)       # no flash before it is in place
        else:
            root.overrideredirect(True)
            root.wm_attributes("-topmost", True)

        if spec["bg"]:
            self.cover_screen()
        else:
            root.geometry("+{}+{}".format(*spec["at"]))
            self.setup_floating()
        self.render()

        root.after(100, self.place if self.managed else self.ready)
        root.after(MONITOR_MS, self.poll_monitors)
        if spec["watch"]:
            root.after(POLL_MS, self.poll)

    # --- drawing -----------------------------------------------------------
    def render(self):
        if self.spec["bg"]:
            img = compose(self.img, self.monitors, self.spec["mode"])
        else:
            img = self.img.copy()
            img.thumbnail(self.size)
        self.photo = ImageTk.PhotoImage(img)        # Tk does not keep a reference
        self.label.configure(image=self.photo)

    # --- placing -----------------------------------------------------------
    def wmctrl(self, *args):
        return subprocess.run(["wmctrl", "-F", "-r", self.title, *args],
                              capture_output=True).returncode == 0

    def place(self, tries=30):
        workspace = self.spec["workspace"]
        layer = "below" if self.spec["bg"] else "above"
        ok = self.wmctrl("-b", f"add,{layer}" + ("" if workspace else ",sticky"))
        if not ok:
            if tries == 0:
                sys.exit("the window manager did not accept the window")
            self.root.after(100, self.place, tries - 1)
            return
        self.wmctrl("-b", "add,skip_taskbar,skip_pager")
        if workspace:
            self.wmctrl("-t", str(workspace - 1))
        self.root.after(100, self.ready)

    def cover_screen(self):
        self.root.geometry("{}x{}+0+0".format(*bounds(self.monitors)))

    def bring_back(self):
        root = self.root
        root.update_idletasks()
        old = root.winfo_x(), root.winfo_y()
        new = bring_back(*old, root.winfo_reqwidth(), root.winfo_reqheight(), self.monitors)
        if new != old:
            root.geometry("+{}+{}".format(*new))

    def poll_monitors(self):
        monitors = self.monitor_source.get()
        if monitors:        # none while switching: keep the old picture
            changed = monitors != self.monitors
            self.monitors = monitors
            if self.spec["bg"]:
                if changed:
                    self.render()
                # Not only on change: the window manager may rearrange windows later.
                root = self.root
                if (root.winfo_width(), root.winfo_height()) != bounds(monitors) \
                        or (root.winfo_x(), root.winfo_y()) != (0, 0):
                    self.cover_screen()
            elif changed:
                self.bring_back()
        self.root.after(MONITOR_MS, self.poll_monitors)

    def ready(self):
        if self.managed:
            self.root.wm_attributes("-alpha", 1.0)
        self.pin_id = registry.register(self.record())
        if not self.spec["bg"]:
            self.bring_back()
        if not self.managed:
            self.grab_focus()

    def record(self):
        return {"pid": os.getpid(), **self.spec}

    def quit(self):
        if self.pin_id is not None:
            registry.unregister(self.pin_id)
        self.root.destroy()

    # --- --watch -----------------------------------------------------------
    def poll(self):
        try:
            self.reload_if_changed()
        except (OSError, ValueError, SyntaxError):
            pass        # missing or half-written file: keep the old image, try again
        self.root.after(POLL_MS, self.poll)

    def reload_if_changed(self):
        path = self.spec["path"]
        if self.spec["latest"]:
            path = str(newest(self.spec["latest"], self.spec["match"]) or path)
        sig = signature(path)
        if sig == self.signature:
            return
        self.img = load(path)
        self.signature = sig
        self.spec["path"] = path
        self.render()
        if self.pin_id is not None:
            registry.update(self.pin_id, self.record())

    # --- floating pins: move, resize, copy ---------------------------------
    def setup_floating(self):
        self.label.bind("<ButtonPress-1>", self.drag_start)
        self.label.bind("<B1-Motion>", self.drag)
        grip = tk.Label(self.root, bg="gray", cursor="bottom_right_corner")
        grip.place(relx=1.0, rely=1.0, anchor="se", width=10, height=10)
        grip.bind("<ButtonPress-1>", self.resize_start)
        grip.bind("<B1-Motion>", self.resize)
        self.toast = tk.Label(self.root, fg="white", font=("sans", 11, "bold"), padx=8, pady=3)
        self.root.bind("<Control-KeyPress>",
                       lambda e: self.copy() if e.keycode == KEYCODE_C else None)
        self.root.bind("<Enter>", self.grab_focus)
        try:
            x11 = ctypes.cdll.LoadLibrary(ctypes.util.find_library("X11"))
            x11.XOpenDisplay.restype = ctypes.c_void_p
            x11.XSetInputFocus.argtypes = [ctypes.c_void_p, ctypes.c_ulong,
                                           ctypes.c_int, ctypes.c_ulong]
            x11.XFlush.argtypes = [ctypes.c_void_p]
            self.x11, self.x_display = x11, x11.XOpenDisplay(None)
        except (OSError, TypeError, AttributeError):
            self.x11 = self.x_display = None

    def grab_focus(self, event=None):
        # A frameless window never gets the keyboard from the window manager and
        # Tk's focus_force is not enough, so ask X directly (needed for Ctrl+C).
        if self.x_display and self.root.winfo_viewable():
            self.x11.XSetInputFocus(self.x_display, self.root.winfo_id(), 2, 0)
            self.x11.XFlush(self.x_display)
        self.root.after(30, self.root.focus_force)

    def drag_start(self, event):
        self.grabbed = event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y()

    def drag(self, event):
        self.root.geometry(f"+{event.x_root - self.grabbed[0]}+{event.y_root - self.grabbed[1]}")

    def resize_start(self, event):
        # From the visible size, so the corner follows the pointer at once.
        self.resize_from = (event.x_root, event.y_root,
                            self.label.winfo_width(), self.label.winfo_height())

    def resize(self, event):
        x, y, w, h = self.resize_from
        scale = max((w + event.x_root - x) / w, (h + event.y_root - y) / h)
        self.size = [max(MIN_SIZE, round(w * scale)), max(MIN_SIZE, round(h * scale))]
        self.render()

    def copy(self):
        data = io.BytesIO()
        self.img.save(data, "PNG")
        try:
            subprocess.run(["xclip", "-selection", "clipboard", "-t", "image/png"],
                           input=data.getvalue(), stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, check=True, timeout=5)
            self.toast.configure(text="copied", bg="#2f9e44")
        except FileNotFoundError:
            self.toast.configure(text="xclip is not installed", bg="#c92a2a")
        except subprocess.SubprocessError:
            self.toast.configure(text="copy failed", bg="#c92a2a")
        self.toast.place(relx=0.5, rely=0.0, anchor="n", y=6)
        self.toast.lift()
        self.root.after(1200, self.toast.place_forget)


def main():
    spec = json.loads(sys.argv[1])
    try:
        viewer = Viewer(spec)
    except (OSError, ValueError, SyntaxError, tk.TclError) as exc:
        sys.exit(f"cannot show {spec['path']}: {exc}")
    viewer.root.mainloop()


if __name__ == "__main__":
    main()
