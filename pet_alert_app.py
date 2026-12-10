"""
Pet Alert app - one window to run Pet Alert and change everything about it.

    Pet Alert.bat              opens this window
    pythonw pet_alert_app.py   same thing

Start / Stop runs Pet Alert in the background (no black window). Closing this window
does NOT stop it: open the app again any time to see it or stop it.
Every change is saved to pet_alert_settings.txt straight away (comments are kept), and
a running Pet Alert picks it up without restarting.
"""
import csv
import ctypes
import ctypes.wintypes as wt
import json
import os
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, ttk

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pet_alert as pa  # noqa: E402
from PIL import Image, ImageDraw, ImageTk  # noqa: E402

APP_TITLE = "Pet Alert"

# ---------------------------------------------------------------------------- look
BG, PANEL, PANEL2, HOVER, LINE = "#1e1f22", "#2b2d31", "#313338", "#35373c", "#3f4147"
TEXT, MUTED, FAINT = "#f2f3f5", "#b5bac1", "#80848e"
ACCENT, ACCENT_HI = "#5865f2", "#6d78f5"
GREEN, RED, RED_HI, AMBER, GREY = "#23a55a", "#da373c", "#e25b5f", "#f0b232", "#80848e"
F, FS, ICONS, MONO = "Segoe UI", "Segoe UI Semibold", "Segoe Fluent Icons", "Consolas"
I_HOME, I_BELL, I_PEOPLE, I_GAME, I_LINK = "", "", "", "", ""
I_PLAY, I_STOP, I_ADD, I_DEL, I_SEND = "", "", "", "", ""
I_EYE, I_EYE_OFF, I_FOLDER, I_CHECK, I_HELP = "", "", "", "", ""
I_CHAT = ""
I_COPY = "\ue8c8"
I_UPDATE = "\ue895"

S = 1.0  # screen scale, set once the window exists


def px(n):
    return int(round(n * S))


# ---------------------------------------------------------------------------- Windows bits
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.OpenMutexW.restype = wt.HANDLE
k32.OpenMutexW.argtypes = [wt.DWORD, wt.BOOL, wt.LPCWSTR]
k32.OpenEventW.restype = wt.HANDLE
k32.OpenEventW.argtypes = [wt.DWORD, wt.BOOL, wt.LPCWSTR]
k32.CreateMutexW.restype = wt.HANDLE
k32.CreateMutexW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
k32.SetEvent.argtypes = [wt.HANDLE]
k32.CloseHandle.argtypes = [wt.HANDLE]
u32 = ctypes.WinDLL("user32")
u32.FindWindowW.restype = wt.HWND
u32.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
u32.GetParent.restype = wt.HWND
u32.GetParent.argtypes = [wt.HWND]
u32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
u32.SetForegroundWindow.argtypes = [wt.HWND]


def watcher_running():
    h = k32.OpenMutexW(0x00100000, False, pa.MUTEX_NAME)  # SYNCHRONIZE
    if h:
        k32.CloseHandle(h)
        return True
    return False


def _signal(name):
    h = k32.OpenEventW(0x0002, False, name)  # EVENT_MODIFY_STATE
    if not h:
        return False
    k32.SetEvent(h)
    k32.CloseHandle(h)
    return True


def stop_watcher():
    # Older Pet Alerts only know the 'make way for a new copy' signal.
    return _signal(pa.QUIT_EVENT) or _signal(pa.STOP_EVENT)


def pythonw():
    exe = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return exe if os.path.exists(exe) else sys.executable


def start_watcher():
    return subprocess.Popen([pythonw(), os.path.join(HERE, "pet_alert.py")], cwd=HERE,
                            creationflags=0x00000008 | 0x00000200,  # DETACHED_PROCESS | NEW_PROCESS_GROUP
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            close_fds=True)


def already_open():
    """Only one app window: a second start brings the first one forward."""
    global _APP_MUTEX
    _APP_MUTEX = k32.CreateMutexW(None, False, "Local\\RobloxPetAlert.App")
    if ctypes.get_last_error() != 183:  # ERROR_ALREADY_EXISTS
        return False
    hwnd = u32.FindWindowW(None, APP_TITLE)
    if hwnd:
        u32.ShowWindow(hwnd, 9)  # SW_RESTORE
        u32.SetForegroundWindow(hwnd)
    return True


def style_titlebar(root):
    """Dark title bar on Windows 10/11, matching the window."""
    try:
        hwnd = u32.GetParent(root.winfo_id())
        on = ctypes.c_int(1)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (new, old)
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(on), ctypes.sizeof(on)) == 0:
                break
        r, g, b = (int(BG[i:i + 2], 16) for i in (1, 3, 5))
        color = ctypes.c_int(r | g << 8 | b << 16)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(color), ctypes.sizeof(color))
    except Exception:
        pass


# ---------------------------------------------------------------------------- pictures (drawn smooth)
_IMAGES = {}


def smooth(key, w, h, draw):
    """A small anti-aliased picture (drawn 4x bigger, then shrunk), cached."""
    if key not in _IMAGES:
        big = Image.new("RGBA", (w * 4, h * 4), (0, 0, 0, 0))
        draw(ImageDraw.Draw(big), 4)
        _IMAGES[key] = ImageTk.PhotoImage(big.resize((w, h), Image.LANCZOS))
    return _IMAGES[key]


def dot(color, size=10):
    size = px(size)
    return smooth(("dot", color, size), size, size, lambda d, k: d.ellipse((0, 0, size * k - 1, size * k - 1), fill=color))


def switch_image(on, bg):
    w, h = px(40), px(22)

    def draw(d, k):
        fill = ACCENT if on else "#4e5058"
        d.rounded_rectangle((0, 0, w * k - 1, h * k - 1), radius=h * k // 2, fill=fill)
        r = (h * k) // 2 - 3 * k
        cx = (w * k - h * k // 2) if on else h * k // 2
        d.ellipse((cx - r, h * k // 2 - r, cx + r, h * k // 2 + r), fill="white")
    return smooth(("switch", on, bg, w), w, h, draw)


def app_icon(size):
    def draw(d, k):
        n = size * k
        d.rounded_rectangle((0, 0, n - 1, n - 1), radius=int(n * 0.22), fill=ACCENT)
        u = n / 256
        for x0, y0, x1, y1 in ((48, 92, 92, 146), (86, 50, 130, 106), (126, 50, 170, 106), (164, 92, 208, 146)):
            d.ellipse((x0 * u, y0 * u, x1 * u, y1 * u), fill="white")
        d.ellipse((78 * u, 122 * u, 178 * u, 210 * u), fill="white")
    return smooth(("icon", size), size, size, draw)


# ---------------------------------------------------------------------------- the settings file
LIST_KEYS = ("priority", "priority_place", "role", "want", "color", "ignore")
KEY_RE = re.compile(r"^\s*([A-Za-z_]+)\s*:\s*(.*?)\s*$")


def _active(lines, key):
    return [i for i, line in enumerate(lines) if (m := KEY_RE.match(line)) and m.group(1).lower() == key]


def _bare(lines):
    """Pet names written on a line of their own (they count as 'want')."""
    return [i for i, line in enumerate(lines)
            if line.strip() and not line.strip().startswith("#") and not KEY_RE.match(line)]


def _insert_at(lines, key, anchors):
    """A new 'key:' line goes after the first of `anchors` the file has, else after its example."""
    for anchor in ((anchors,) if isinstance(anchors, str) else anchors or ()):
        if idx := _active(lines, anchor):
            return idx[-1] + 1
    examples = [i for i, line in enumerate(lines) if re.match(rf"^\s*#\s*{key}\s*:", line, re.I)]
    return examples[-1] + 1 if examples else len(lines)


def apply_single(lines, key, value, anchor=None):
    out = list(lines)
    new = f"{key}: {value}".rstrip()
    idx = _active(out, key)
    if idx:
        for i in idx:
            out[i] = new
    else:
        out.insert(_insert_at(out, key, anchor), new)
    return out


def apply_list(lines, key, values, anchor=None):
    out = list(lines)
    idx = sorted(_active(out, key) + (_bare(out) if key == "want" else []))
    pos = idx[0] if idx else _insert_at(out, key, anchor)
    for i in reversed(idx):
        del out[i]
    out[pos:pos] = [f"{key}: {v}" for v in values]
    return out


class SettingsStore:
    """Reads and changes pet_alert_settings.txt line by line, keeping every comment.
    Changes wait in `pending` until flush(), which re-reads the file first, so edits made
    in Notepad meanwhile aren't lost."""

    ANCHORS = {"post_as": "discord", "server_link": "rejoin", "roles_channel": "bot_token",
               "messenger": ("post_as", "discord"), "messenger_token": ("messenger", "post_as", "discord"),
               "messenger_off": ("messenger_token", "messenger", "post_as", "discord")}

    def __init__(self, path):
        self.path = path
        self.pending = {}
        self.mtime = None
        self.reload()

    def _read(self):
        try:
            with open(self.path, "rb") as f:
                raw = f.read()
        except OSError:
            raw = pa.DEFAULT_SETTINGS.encode("utf-8")
        text = raw.decode("utf-8-sig", errors="replace")
        return text.splitlines(), raw.startswith(b"\xef\xbb\xbf"), ("\r\n" if "\r\n" in text else "\n")

    def reload(self):
        lines, _, _ = self._read()
        self.single, self.lists = {}, {k: [] for k in LIST_KEYS}
        for line in lines:
            st = line.strip()
            if not st or st.startswith("#"):
                continue
            m = KEY_RE.match(st)
            if not m:
                self.lists["want"].append(st)
                continue
            key, val = m.group(1).lower(), m.group(2)
            if key in self.lists:
                if val:
                    self.lists[key].append(val)
            else:
                self.single[key] = val
        try:
            self.mtime = os.path.getmtime(self.path)
        except OSError:
            self.mtime = None

    def changed_outside(self):
        try:
            return not self.pending and os.path.getmtime(self.path) != self.mtime
        except OSError:
            return False

    def get(self, key, default=""):
        if key in self.pending:
            v = self.pending[key]
            return list(v) if isinstance(v, list) else v
        if key in LIST_KEYS:
            return list(self.lists[key])
        return self.single.get(key, default)

    def set(self, key, value):
        self.pending[key] = list(value) if isinstance(value, (list, tuple)) else str(value)

    def flush(self):
        if not self.pending:
            return
        pending, self.pending = self.pending, {}
        lines, bom, nl = self._read()
        for key, value in pending.items():
            apply = apply_list if key in LIST_KEYS else apply_single
            lines = apply(lines, key, value, self.ANCHORS.get(key))
        data = (b"\xef\xbb\xbf" if bom else b"") + (nl.join(lines) + nl).encode("utf-8")
        tmp = self.path + ".tmp"
        with open(tmp, "wb") as f:
            f.write(data)
        for _ in range(20):  # Pet Alert may be reading it this very moment
            try:
                os.replace(tmp, self.path)
                break
            except PermissionError:
                time.sleep(0.05)
        self.reload()

    # rejoin is stored as 'rejoin: on/off' + 'server_link: ...' (older files: 'rejoin: <link>')
    def rejoin_on(self):
        return self.get("rejoin", "off").strip().lower() not in pa.OFF_WORDS

    def server_link(self):
        link = self.get("server_link", "").strip()
        raw = self.get("rejoin", "").strip()
        return link or ("" if raw.lower() in pa.ON_WORDS + pa.OFF_WORDS else raw)


def is_on(value, default=True):
    v = (value or "").strip().lower()
    return default if not v else v not in pa.OFF_WORDS


# ---------------------------------------------------------------------------- widgets
class Btn(tk.Frame):
    """A flat button with an optional icon."""

    KINDS = {"accent": (ACCENT, ACCENT_HI, "white"), "danger": (RED, RED_HI, "white"),
             "ghost": (PANEL2, "#3b3d44", TEXT), "plain": (PANEL, HOVER, MUTED)}

    def __init__(self, master, text="", command=None, icon=None, kind="ghost", big=False):
        super().__init__(master, cursor="hand2")
        self.command, self.enabled = command, True
        self.text, self.icon, self.kind = text, icon, None
        self.icon_l = tk.Label(self, font=(ICONS, 12 if big else 10))
        self.text_l = tk.Label(self, font=(FS, 11 if big else 10))
        self.padx, self.pady = (px(22), px(11)) if big else (px(13), px(7))
        for w in (self, self.icon_l, self.text_l):
            w.bind("<Enter>", lambda e: self._paint(True))
            w.bind("<Leave>", lambda e: self._paint(False))
            w.bind("<ButtonRelease-1>", self._click)
        self.set(text, icon, kind)

    def set(self, text=None, icon=None, kind=None):
        if getattr(self, "kind", None) is not None and (text in (None, self.text) and icon in (None, self.icon)
                                                         and kind in (None, self.kind)):
            return  # nothing changed: don't redraw (it's called every second)
        if text is not None:
            self.text = text
        if icon is not None:
            self.icon = icon
        if kind is not None:
            self.kind = kind
        self.icon_l.pack_forget()
        self.text_l.pack_forget()
        if self.icon:
            self.icon_l.config(text=self.icon)
            self.icon_l.pack(side="left", padx=(self.padx, px(7) if self.text else self.padx), pady=self.pady)
        if self.text:
            self.text_l.config(text=self.text)
            self.text_l.pack(side="left", padx=(0 if self.icon else self.padx, self.padx), pady=self.pady)
        self._paint(False)

    def enable(self, on):
        if on == self.enabled:
            return
        self.enabled = on
        self.config(cursor="hand2" if on else "arrow")
        self._paint(False)

    def _paint(self, hover):
        bg, hi, fg = self.KINDS[self.kind]
        if not self.enabled:
            bg, fg = PANEL2, FAINT
        elif hover:
            bg = hi
        for w in (self, self.icon_l, self.text_l):
            w.config(bg=bg)
        self.icon_l.config(fg=fg)
        self.text_l.config(fg=fg)

    def _click(self, e):
        w = e.widget
        inside = 0 <= e.x_root - w.winfo_rootx() < w.winfo_width() and 0 <= e.y_root - w.winfo_rooty() < w.winfo_height()
        if self.enabled and inside and self.command:
            self.command()


class Switch(tk.Label):
    """An on/off switch."""

    def __init__(self, master, command=None, bg=PANEL):
        super().__init__(master, bg=bg, cursor="hand2", bd=0)
        self.bg, self.command, self.value = bg, command, False
        self.bind("<Button-1>", self._click)
        self.set(False)

    def set(self, value):
        self.value = bool(value)
        self.config(image=switch_image(self.value, self.bg))

    def _click(self, _):
        self.set(not self.value)
        if self.command:
            self.command(self.value)


class Scroller(tk.Frame):
    """A page that scrolls with the mouse wheel."""

    def __init__(self, master):
        super().__init__(master, bg=BG)
        self.canvas = tk.Canvas(self, bg=BG, highlightthickness=0, bd=0)
        bar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview, style="Thin.Vertical.TScrollbar")
        self.body = tk.Frame(self.canvas, bg=BG)
        self.win = self.canvas.create_window(0, 0, window=self.body, anchor="nw")
        self.canvas.configure(yscrollcommand=bar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        self.body.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self.win, width=e.width))
        self.bind_all("<MouseWheel>", self._wheel, add="+")

    def _wheel(self, e):
        if not self.winfo_ismapped():
            return
        x, y = self.winfo_pointerxy()
        w = self.winfo_containing(x, y)
        while w is not None and w is not self:
            w = w.master
        if w is self and self.body.winfo_height() > self.canvas.winfo_height():
            self.canvas.yview_scroll(int(-e.delta / 120) * 3, "units")


def card(parent, title=None, subtitle=None):
    """A section box. Returns its inner frame (rows go in it)."""
    outer = tk.Frame(parent, bg=BG)
    outer.pack(fill="x", padx=px(28), pady=(0, px(18)))
    if title:
        tk.Label(outer, text=title.upper(), font=(FS, 9), bg=BG, fg=FAINT, anchor="w").pack(fill="x", pady=(0, px(6)))
    box = tk.Frame(outer, bg=PANEL)
    box.pack(fill="x")
    if subtitle:
        tk.Label(box, text=subtitle, font=(F, 9), bg=PANEL, fg=MUTED, anchor="w", justify="left",
                 wraplength=px(640)).pack(fill="x", padx=px(16), pady=(px(12), 0))
    return box


def divider(box):
    tk.Frame(box, bg=LINE, height=1).pack(fill="x", padx=px(16))


def setting_row(box, title, desc=None, first=False):
    """A row: title + description on the left, the control on the right. Returns the right side."""
    if not first:
        divider(box)
    row = tk.Frame(box, bg=PANEL)
    row.pack(fill="x", padx=px(16), pady=px(12))
    left = tk.Frame(row, bg=PANEL)
    left.pack(side="left", fill="x", expand=True)
    tk.Label(left, text=title, font=(FS, 10), bg=PANEL, fg=TEXT, anchor="w").pack(fill="x")
    if desc:
        tk.Label(left, text=desc, font=(F, 9), bg=PANEL, fg=MUTED, anchor="w", justify="left",
                 wraplength=px(470)).pack(fill="x", pady=(px(2), 0))
    right = tk.Frame(row, bg=PANEL)
    right.pack(side="right", padx=(px(16), 0))
    return right


def page_header(parent, title, subtitle):
    head = tk.Frame(parent, bg=BG)
    head.pack(fill="x", padx=px(28), pady=(px(26), px(18)))
    tk.Label(head, text=title, font=(FS, 20), bg=BG, fg=TEXT, anchor="w").pack(fill="x")
    tk.Label(head, text=subtitle, font=(F, 10), bg=BG, fg=MUTED, anchor="w").pack(fill="x", pady=(px(2), 0))
    return head


# ---------------------------------------------------------------------------- the app
class App:
    def __init__(self):
        global S
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("RobloxPetAlert.App")
        except Exception:
            pass
        self.root = root = tk.Tk()
        S = max(1.0, root.winfo_fpixels("1i") / 96)
        root.title(APP_TITLE)
        root.configure(bg=BG)
        root.geometry(f"{px(1100)}x{px(760)}")
        root.minsize(px(960), px(640))
        root.iconphoto(True, app_icon(64), app_icon(32), app_icon(16))
        self.styles()
        self.store = SettingsStore(pa.SETTINGS_FILE)
        self.refreshers = []      # put the settings into the controls again (after an outside edit)
        self.loading = False
        self.save_job = None
        self.state, self.state_since, self.proc = "stopped", 0.0, None
        self.was_running, self.notice = False, ""
        self.log_pos, self.spawn_mtime, self.spawns = 0, None, []
        self.build()
        self.refresh_all()
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(50, lambda: style_titlebar(root))
        self.poll()

    # -- styles
    def styles(self):
        st = ttk.Style(self.root)
        st.theme_use("clam")
        st.configure(".", background=BG, foreground=TEXT, font=(F, 10), bordercolor=LINE, troughcolor=BG,
                     focuscolor=ACCENT, lightcolor=PANEL2, darkcolor=PANEL2)
        for name in ("TEntry", "TCombobox", "TSpinbox"):
            st.configure(name, fieldbackground=BG, foreground=TEXT, insertcolor=TEXT, bordercolor=LINE,
                         lightcolor=BG, darkcolor=BG, background=PANEL2, arrowcolor=MUTED, padding=(px(8), px(5)),
                         selectbackground=ACCENT, selectforeground="white")
            st.map(name, bordercolor=[("focus", ACCENT)], lightcolor=[("focus", BG)],
                   fieldbackground=[("readonly", BG)], selectbackground=[("readonly", BG)],
                   selectforeground=[("readonly", TEXT)], background=[("active", HOVER)])
        self.root.option_add("*TCombobox*Listbox.background", PANEL2)
        self.root.option_add("*TCombobox*Listbox.foreground", TEXT)
        self.root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
        self.root.option_add("*TCombobox*Listbox.font", (F, 10))
        st.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=TEXT, rowheight=px(30),
                     borderwidth=0, font=(F, 10))
        st.map("Treeview", background=[("selected", "#404249")], foreground=[("selected", TEXT)])
        st.configure("Treeview.Heading", background=PANEL, foreground=FAINT, relief="flat", font=(FS, 9),
                     borderwidth=0, padding=(px(6), px(6)))
        st.map("Treeview.Heading", background=[("active", PANEL)])
        st.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        st.layout("Thin.Vertical.TScrollbar", [("Vertical.Scrollbar.trough", {
            "children": [("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})], "sticky": "ns"})])
        st.configure("Thin.Vertical.TScrollbar", troughcolor=BG, background="#4e5058", bordercolor=BG,
                     lightcolor="#4e5058", darkcolor="#4e5058", gripcount=0, width=px(8))
        st.map("Thin.Vertical.TScrollbar", background=[("active", "#6d6f78")])

    # -- layout
    def build(self):
        root = self.root
        side = tk.Frame(root, bg=PANEL, width=px(230))
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        brand = tk.Frame(side, bg=PANEL)
        brand.pack(fill="x", padx=px(18), pady=(px(22), px(24)))
        tk.Label(brand, image=app_icon(px(34)), bg=PANEL).pack(side="left")
        tk.Label(brand, text="Pet Alert", font=(FS, 15), bg=PANEL, fg=TEXT).pack(side="left", padx=(px(10), 0))

        self.content = tk.Frame(root, bg=BG)
        self.content.pack(side="left", fill="both", expand=True)
        self.saved_l = tk.Label(self.content, text="", font=(F, 9), bg=BG, fg=FAINT)
        self.saved_l.place(relx=1.0, x=-px(28), y=px(14), anchor="ne")

        self.pages, self.nav = {}, {}
        for key, icon, label, build in (("home", I_HOME, "Dashboard", self.page_home),
                                        ("alerts", I_BELL, "Alerts", self.page_alerts),
                                        ("roles", I_PEOPLE, "Pet roles", self.page_roles),
                                        ("roblox", I_GAME, "Roblox", self.page_roblox),
                                        ("discord", I_LINK, "Discord", self.page_discord),
                                        ("messenger", I_CHAT, "Messenger", self.page_messenger)):
            self.nav[key] = self.nav_item(side, key, icon, label)
            frame = tk.Frame(self.content, bg=BG)
            build(frame)
            self.pages[key] = frame

        foot = tk.Frame(side, bg=PANEL)
        foot.pack(side="bottom", fill="x", padx=px(18), pady=px(18))
        self.side_state = tk.Label(foot, text="", font=(FS, 10), bg=PANEL, fg=TEXT, compound="left",
                                   padx=px(6), anchor="w")
        self.side_state.pack(fill="x")
        tk.Label(foot, text="Closing this window doesn't stop Pet Alert.", font=(F, 8), bg=PANEL, fg=FAINT,
                 anchor="w", justify="left", wraplength=px(190)).pack(fill="x", pady=(px(4), px(10)))
        Btn(foot, "Open folder", lambda: os.startfile(HERE), icon=I_FOLDER, kind="plain").pack(anchor="w")
        if pa.UPDATE_REPO and not pa.update_source():
            self.upd_btn = Btn(foot, "Update", self.check_update, icon=I_UPDATE, kind="plain")
            self.upd_btn.pack(anchor="w")
        self.show("home")
        # the saved label sits on top of every page
        self.saved_l.lift()

    def nav_item(self, side, key, icon, label):
        row = tk.Frame(side, bg=PANEL, cursor="hand2")
        row.pack(fill="x", padx=px(10), pady=px(1))
        bar = tk.Frame(row, bg=PANEL, width=px(3))
        bar.pack(side="left", fill="y")
        i = tk.Label(row, text=icon, font=(ICONS, 12), bg=PANEL, fg=MUTED)
        i.pack(side="left", padx=(px(12), px(12)), pady=px(9))
        t = tk.Label(row, text=label, font=(FS, 10), bg=PANEL, fg=MUTED, anchor="w")
        t.pack(side="left", fill="x", expand=True)
        parts = (row, i, t)
        for w in parts:
            w.bind("<Button-1>", lambda e, k=key: self.show(k))
            w.bind("<Enter>", lambda e, k=key: self.paint_nav(k, hover=True))
            w.bind("<Leave>", lambda e, k=key: self.paint_nav(k))
        return {"parts": parts, "bar": bar}

    def paint_nav(self, key, hover=False):
        item, sel = self.nav[key], key == self.current
        bg = PANEL2 if sel else (HOVER if hover else PANEL)
        for w in item["parts"]:
            w.config(bg=bg)
        item["parts"][1].config(fg=TEXT if sel else MUTED)
        item["parts"][2].config(fg=TEXT if sel else MUTED)
        item["bar"].config(bg=ACCENT if sel else bg)

    def show(self, key):
        self.current = key
        for k, frame in self.pages.items():
            frame.pack_forget()
            self.paint_nav(k)
        self.pages[key].pack(fill="both", expand=True)
        self.saved_l.lift()

    # -- saving
    def setting(self, key, value, now=False):
        if self.loading:
            return
        self.store.set(key, value)
        if self.save_job:
            self.root.after_cancel(self.save_job)
        self.saved_l.config(text="Saving…", fg=FAINT)
        self.save_job = self.root.after(60 if now else 700, self.save)

    def save(self):
        self.save_job = None
        try:
            self.store.flush()
        except OSError as e:
            self.saved_l.config(text="Couldn't save", fg=RED)
            messagebox.showerror(APP_TITLE, f"Couldn't save the settings file:\n{e}")
            return
        self.saved_l.config(text="✓  Saved", fg=GREEN)
        self.root.after(2500, lambda: self.saved_l.config(text="") if not self.save_job else None)

    def refresh_all(self):
        self.loading = True
        try:
            for fn in self.refreshers:
                fn()
        finally:
            self.loading = False

    def bind_switch(self, parent, key, default=True, bg=PANEL, on_change=None):
        sw = Switch(parent, bg=bg, command=lambda v: (self.setting(key, "on" if v else "off", now=True),
                                                       on_change and on_change(v)))
        self.refreshers.append(lambda: sw.set(is_on(self.store.get(key), default)))
        return sw

    def bind_entry(self, parent, key, width=34, secret=False, upper=False, check=None, getter=None, saver=None):
        var = tk.StringVar()
        holder = tk.Frame(parent, bg=PANEL)
        e = ttk.Entry(holder, textvariable=var, width=width, show="•" if secret else "")
        e.pack(side="left")
        if secret:
            eye = tk.Label(holder, text=I_EYE, font=(ICONS, 11), bg=PANEL, fg=MUTED, cursor="hand2")
            eye.pack(side="left", padx=(px(8), 0))

            def flip(_):
                hidden = e.cget("show") != ""
                e.config(show="" if hidden else "•")
                eye.config(text=I_EYE_OFF if hidden else I_EYE)
            eye.bind("<Button-1>", flip)

        def changed(*_):
            v = var.get().strip()
            if upper:
                v = v.upper()
            if check and v and not check(v):
                return
            if saver:
                saver(v)
            else:
                self.setting(key, v)
        var.trace_add("write", changed)
        self.refreshers.append(lambda: var.set(getter() if getter else self.store.get(key, "")))
        return holder, var

    def bind_number(self, parent, key, lo, hi, step=1, default="0"):
        var = tk.StringVar()
        sp = ttk.Spinbox(parent, from_=lo, to=hi, increment=step, textvariable=var, width=6, justify="center")

        def changed(*_):
            try:
                v = float(var.get())
            except ValueError:
                return
            if lo <= v <= hi:
                self.setting(key, format(v, "g"))
        var.trace_add("write", changed)
        self.refreshers.append(lambda: var.set(self.store.get(key, default) or default))
        return sp

    # ------------------------------------------------------------------ Dashboard
    def page_home(self, page):
        page_header(page, "Dashboard", "Start or stop Pet Alert and see what it's doing.")
        wrap = tk.Frame(page, bg=BG)
        wrap.pack(fill="both", expand=True, padx=px(28), pady=(0, px(24)))

        # status + the big button
        top = tk.Frame(wrap, bg=PANEL)
        top.pack(fill="x")
        left = tk.Frame(top, bg=PANEL)
        left.pack(side="left", fill="x", expand=True, padx=px(22), pady=px(20))
        self.state_l = tk.Label(left, text="", font=(FS, 18), bg=PANEL, fg=TEXT, compound="left", padx=px(10),
                                anchor="w")
        self.state_l.pack(fill="x")
        self.state_sub = tk.Label(left, text="", font=(F, 10), bg=PANEL, fg=MUTED, anchor="w")
        self.state_sub.pack(fill="x", pady=(px(4), 0))
        self.go = Btn(top, "Start", self.toggle_run, icon=I_PLAY, kind="accent", big=True)
        self.go.pack(side="right", padx=px(22))

        # three numbers
        stats = tk.Frame(wrap, bg=BG)
        stats.pack(fill="x", pady=px(14))
        self.stat = {}
        for i, (key, label) in enumerate((("roblox", "Roblox"), ("today", "Spawns today"), ("last", "Last spawn"))):
            box = tk.Frame(stats, bg=PANEL)
            box.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else px(14), 0))
            stats.columnconfigure(i, weight=1, uniform="stat")
            tk.Label(box, text=label.upper(), font=(FS, 8), bg=PANEL, fg=FAINT, anchor="w").pack(
                fill="x", padx=px(16), pady=(px(14), px(2)))
            v = tk.Label(box, text="—", font=(FS, 15), bg=PANEL, fg=TEXT, anchor="w", compound="left", padx=0)
            v.pack(fill="x", padx=px(16))
            sub = tk.Label(box, text="", font=(F, 9), bg=PANEL, fg=MUTED, anchor="w")
            sub.pack(fill="x", padx=px(16), pady=(0, px(14)))
            self.stat[key] = (v, sub)

        # quick switches
        quick = tk.Frame(wrap, bg=PANEL)
        quick.pack(fill="x")
        for i, (label, make) in enumerate((
                ("Post every spawn", lambda p: self.bind_switch(p, "post_all_spawns")),
                ("Auto-rejoin", lambda p: self.rejoin_switch(p)),
                ("Keep PC awake", lambda p: self.bind_switch(p, "keep_awake")),
                ("No-spawn warning", lambda p: self.quiet_switch(p)))):
            cell = tk.Frame(quick, bg=PANEL)
            cell.grid(row=0, column=i, sticky="ew", padx=px(16), pady=px(14))
            quick.columnconfigure(i, weight=1, uniform="q")
            make(cell).pack(side="left")
            tk.Label(cell, text=label, font=(F, 10), bg=PANEL, fg=TEXT).pack(side="left", padx=(px(10), 0))

        # spawns / activity
        tabs = tk.Frame(wrap, bg=BG)
        tabs.pack(fill="x", pady=(px(18), px(8)))
        self.view_btns = {}
        body = tk.Frame(wrap, bg=PANEL)
        body.pack(fill="both", expand=True)
        self.views = {"spawns": self.spawn_table(body), "activity": self.activity_view(body)}
        for key, label in (("spawns", "Recent spawns"), ("activity", "Activity")):
            b = tk.Label(tabs, text=label, font=(FS, 10), bg=BG, fg=MUTED, cursor="hand2", padx=px(2))
            b.pack(side="left", padx=(0, px(20)))
            b.bind("<Button-1>", lambda e, k=key: self.show_view(k))
            self.view_btns[key] = b
        self.show_view("spawns")

    def show_view(self, key):
        for k, frame in self.views.items():
            frame.pack_forget()
            self.view_btns[k].config(fg=TEXT if k == key else FAINT,
                                     font=(FS, 10, "underline") if k == key else (FS, 10))
        self.views[key].pack(fill="both", expand=True)

    def spawn_table(self, parent):
        frame = tk.Frame(parent, bg=PANEL)
        cols = ("time", "pet", "place", "type")
        tree = ttk.Treeview(frame, columns=cols, show="tree headings", selectmode="browse")
        tree.heading("#0", text="")
        tree.column("#0", width=px(34), minwidth=px(34), stretch=False)
        for c, label, w, stretch in (("time", "TIME", 80, False), ("pet", "PET", 280, True),
                                     ("place", "PLACE", 200, True), ("type", "POSTED AS", 120, False)):
            tree.heading(c, text=label, anchor="w")
            tree.column(c, width=px(w), anchor="w", stretch=stretch)
        tree.tag_configure("ping", foreground=AMBER)
        tree.tag_configure("want", foreground=ACCENT_HI)
        tree.tag_configure("muted", foreground=FAINT)
        bar = ttk.Scrollbar(frame, orient="vertical", command=tree.yview, style="Thin.Vertical.TScrollbar")
        tree.configure(yscrollcommand=bar.set)
        tree.pack(side="left", fill="both", expand=True, padx=(px(8), 0), pady=px(8))
        bar.pack(side="right", fill="y", pady=px(8))
        self.tree = tree
        return frame

    def activity_view(self, parent):
        frame = tk.Frame(parent, bg=PANEL)
        text = tk.Text(frame, bg=PANEL, fg=MUTED, font=(MONO, 9), bd=0, highlightthickness=0, wrap="word",
                       padx=px(14), pady=px(10), insertbackground=PANEL, cursor="arrow")
        bar = ttk.Scrollbar(frame, orient="vertical", command=text.yview, style="Thin.Vertical.TScrollbar")
        text.configure(yscrollcommand=bar.set, state="disabled")
        text.tag_configure("ping", foreground=AMBER)
        text.tag_configure("new", foreground=TEXT)
        text.tag_configure("bad", foreground=RED_HI)
        text.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y", pady=px(8))
        self.log_text = text
        return frame

    def rejoin_switch(self, parent):
        sw = Switch(parent, command=self.set_rejoin)
        self.refreshers.append(lambda: sw.set(self.store.rejoin_on() and bool(self.store.server_link())))
        return sw

    def set_rejoin(self, on):
        link = self.store.server_link()  # read it first: older files keep the link in 'rejoin:' itself
        if on and not link:
            self.refresh_all()
            messagebox.showinfo(APP_TITLE, "Paste your private server link on the Roblox page first.")
            self.show("roblox")
            return
        if link:
            self.setting("server_link", link, now=True)
        self.setting("rejoin", "on" if on else "off", now=True)
        self.refresh_all()

    def quiet_minutes(self):
        try:
            return float(self.store.get("warn_after_quiet_minutes", "20") or 20)
        except ValueError:
            return 20.0

    def quiet_switch(self, parent):
        """The no-spawn warning on/off (off = 0 minutes; on brings back the last number)."""
        self.last_quiet = format(self.quiet_minutes(), "g") if self.quiet_minutes() > 0 else "20"

        def change(v):
            if not v and self.quiet_minutes() > 0:
                self.last_quiet = format(self.quiet_minutes(), "g")
            self.setting("warn_after_quiet_minutes", self.last_quiet if v else "0", now=True)
            self.root.after(150, self.refresh_all)
        sw = Switch(parent, command=change)
        self.refreshers.append(lambda: sw.set(self.quiet_minutes() > 0))
        return sw

    # ------------------------------------------------------------------ Alerts
    def page_alerts(self, page):
        sc = Scroller(page)
        sc.pack(fill="both", expand=True)
        p = sc.body
        page_header(p, "Alerts", "Which spawns ping you, which get a message, and which are left out.")
        pets = self.pet_names()
        box = card(p, "Priority pets", "These ping your phone (@everyone, or the pet's role). Any size counts - "
                                        "put a size first to only count that size, like COLOSSAL HALO LION.")
        self.list_editor(box, "priority", pets, "Add a pet, e.g. SERAPH HYDRA")
        box = card(p, "Unreadable names", "If a pet's name can't be read but it spawned in one of these places, "
                                           "it's treated as a priority pet.")
        places = [re.sub(r"^The ", "", x) for x in pa.KNOWN_PLACES]
        self.list_editor(box, "priority_place", places, "Add a place", upper=False)
        box = card(p, "Also want", "A normal message (no ping). Part of a name works too: COLOSSAL = every colossal pet.")
        self.list_editor(box, "want", pets + pa.NAME_PREFIXES, "Add a pet or a word")
        box = card(p, "Name colors", "Also message for every pet whose name is shown in these colors.")
        self.color_picker(box)
        box = card(p, "Leave out", "Never posted, not even in the running list.")
        self.list_editor(box, "ignore", pets, "Add a pet")
        box = card(p, "Running list & this PC")
        self.bind_switch(setting_row(box, "Post every spawn", "Every other spawn goes to Discord quietly, so the "
                                     "channel is a full list.", first=True), "post_all_spawns").pack()
        self.bind_switch(setting_row(box, "Sound on this PC", "Play a sound here for priority pets."),
                         "sound", default=False).pack()
        self.bind_switch(setting_row(box, "Pop-up on this PC", "Show a Windows notification here for priority pets."),
                         "popup", default=False).pack()
        tk.Frame(p, bg=BG, height=px(10)).pack()

    def pet_names(self):
        names = set(pa.KNOWN_BASES) | set(pa.PET_INFO.names())
        try:
            names |= set(pa.PetPictures().names())
        except Exception:
            pass
        return sorted(n.upper() for n in names if n)

    def list_editor(self, box, key, suggestions, hint, upper=True):
        wrap = tk.Frame(box, bg=PANEL)
        wrap.pack(fill="x", padx=px(16), pady=px(12))
        lb = tk.Listbox(wrap, height=5, bg=BG, fg=TEXT, selectbackground="#404249", selectforeground=TEXT,
                        font=(F, 10), bd=0, highlightthickness=0, activestyle="none")
        lb.pack(fill="x")
        bottom = tk.Frame(wrap, bg=PANEL)
        bottom.pack(fill="x", pady=(px(10), 0))
        var = tk.StringVar()
        combo = ttk.Combobox(bottom, textvariable=var, values=suggestions, width=34)
        combo.pack(side="left")
        placeholder(combo, var, hint)

        def items():
            return self.store.get(key)

        def add(*_):
            v = var.get().strip()
            if not v or v == hint:
                return
            v = v.upper() if upper else v
            cur = items()
            if v.lower() not in (x.lower() for x in cur):
                self.setting(key, cur + [v], now=True)
                self.root.after(120, self.refresh_all)
            var.set("")

        def remove():
            sel = lb.curselection()
            if not sel:
                return
            cur = items()
            del cur[sel[0]]
            self.setting(key, cur, now=True)
            self.root.after(120, self.refresh_all)
        combo.bind("<Return>", add)
        Btn(bottom, "Add", add, icon=I_ADD, kind="accent").pack(side="left", padx=(px(8), 0))
        Btn(bottom, "Remove selected", remove, icon=I_DEL, kind="ghost").pack(side="right")

        def refresh():
            lb.delete(0, "end")
            for v in items():
                lb.insert("end", "  " + v)
            lb.config(height=max(3, min(12, lb.size())))
        self.refreshers.append(refresh)

    def color_picker(self, box):
        wrap = tk.Frame(box, bg=PANEL)
        wrap.pack(fill="x", padx=px(16), pady=px(12))
        vars_ = {}

        def changed():
            self.setting("color", [c for c in pa.COLOR_NAMES if vars_[c].get()], now=True)
        for i, c in enumerate(pa.COLOR_NAMES):
            v = tk.BooleanVar()
            vars_[c] = v
            cb = tk.Checkbutton(wrap, text=" " + c.title(), variable=v, command=changed, bg=PANEL, fg=TEXT,
                                selectcolor=BG, activebackground=PANEL, activeforeground=TEXT, font=(F, 10),
                                bd=0, highlightthickness=0, anchor="w", cursor="hand2")
            cb.grid(row=i // 5, column=i % 5, sticky="w", padx=(0, px(26)), pady=px(3))

        def refresh():
            chosen = {c.lower() for c in self.store.get("color")}
            for c, v in vars_.items():
                v.set(c in chosen)
        self.refreshers.append(refresh)

    # ------------------------------------------------------------------ Pet roles
    def page_roles(self, page):
        sc = Scroller(page)
        sc.pack(fill="both", expand=True)
        p = sc.body
        page_header(p, "Pet roles", "People pick pets in #pick-your-pets and get pinged only for those.")
        box = card(p, "Discord bot")
        holder, _ = self.bind_entry(setting_row(box, "Bot token", "Lets Pet Alert make the roles and the picker. "
                                                "Not needed on a second PC that posts to the same Discord.",
                                                first=True), "bot_token", width=30, secret=True)
        holder.pack()
        holder, _ = self.bind_entry(setting_row(box, "Picker channel", "Where people react to pick their pets."),
                                    "roles_channel", width=22,
                                    getter=lambda: self.store.get("roles_channel") or "pick-your-pets")
        holder.pack()
        note = tk.Label(box, text="No bot token on this PC: the roles and the picker are run from the PC that has "
                                  "the bot. Pings from here still use the roles made there.", font=(F, 9), bg=PANEL,
                        fg=AMBER, anchor="w", justify="left", wraplength=px(640))
        self.refreshers.append(lambda: note.pack_forget() if self.store.get("bot_token") else
                               note.pack(fill="x", padx=px(16), pady=(0, px(12))))
        box = card(p, "Roles", "One role per pet. Tick sizes to limit a role to them; no sizes = every size. "
                               "Changes here update the roles in your Discord server.")
        wrap = tk.Frame(box, bg=PANEL)
        wrap.pack(fill="x", padx=px(16), pady=px(12))
        lb = tk.Listbox(wrap, height=5, bg=BG, fg=TEXT, selectbackground="#404249", selectforeground=TEXT,
                        font=(F, 10), bd=0, highlightthickness=0, activestyle="none")
        lb.pack(fill="x")
        add = tk.Frame(wrap, bg=PANEL)
        add.pack(fill="x", pady=(px(12), 0))
        var = tk.StringVar()
        combo = ttk.Combobox(add, textvariable=var, values=self.pet_names(), width=30)
        combo.grid(row=0, column=0, sticky="w")
        placeholder(combo, var, "Pet, e.g. HALO LION")
        sizes = tk.Frame(add, bg=PANEL)
        sizes.grid(row=1, column=0, columnspan=3, sticky="w", pady=(px(8), 0))
        size_vars = {}
        for i, z in enumerate(pa.NAME_PREFIXES):
            v = tk.BooleanVar()
            size_vars[z] = v
            tk.Checkbutton(sizes, text=" " + z.title(), variable=v, bg=PANEL, fg=TEXT, selectcolor=BG,
                           activebackground=PANEL, activeforeground=TEXT, font=(F, 9), bd=0, highlightthickness=0,
                           cursor="hand2").grid(row=i // 6, column=i % 6, sticky="w", padx=(0, px(18)), pady=px(2))

        def describe(entry):
            pet, _, sz = entry.partition("=")
            words = [w.strip().title() for w in sz.replace(",", " ").split() if w.strip()]
            return f"  {pet.strip()}   —   " + (", ".join(words) if words else "any size")

        def add_role(*_):
            pet = var.get().strip().upper()
            if not pet or pet.startswith("PET, E.G."):
                return
            chosen = [z for z in pa.NAME_PREFIXES if size_vars[z].get()]
            entry = pet + (" = " + ", ".join(chosen) if chosen else "")
            cur = [r for r in self.store.get("role") if r.partition("=")[0].strip().upper() != pet]
            self.setting("role", cur + [entry], now=True)
            var.set("")
            for v in size_vars.values():
                v.set(False)
            self.root.after(120, self.refresh_all)

        def remove():
            sel = lb.curselection()
            if sel:
                cur = self.store.get("role")
                del cur[sel[0]]
                self.setting("role", cur, now=True)
                self.root.after(120, self.refresh_all)
        combo.bind("<Return>", add_role)
        Btn(add, "Add role", add_role, icon=I_ADD, kind="accent").grid(row=0, column=1, padx=(px(8), 0), sticky="w")
        Btn(add, "Remove selected", remove, icon=I_DEL, kind="ghost").grid(row=0, column=2, padx=(px(8), 0), sticky="e")
        add.columnconfigure(2, weight=1)

        def refresh():
            lb.delete(0, "end")
            for r in self.store.get("role"):
                lb.insert("end", describe(r))
            lb.config(height=max(3, min(12, lb.size())))
        self.refreshers.append(refresh)
        tk.Frame(p, bg=BG, height=px(10)).pack()

    # ------------------------------------------------------------------ Roblox
    def page_roblox(self, page):
        sc = Scroller(page)
        sc.pack(fill="both", expand=True)
        p = sc.body
        page_header(p, "Roblox", "Rejoining by itself, and keeping you AFK-safe.")
        box = card(p, "Auto-rejoin")
        self.rejoin_switch(setting_row(box, "Rejoin by itself", "If Roblox closes, crashes or disconnects, "
                                       "reopen it and join your server again.", first=True)).pack()
        right = setting_row(box, "Server link", "Roblox > your private server > Share > Copy link.")
        holder, var = self.bind_entry(right, "server_link", width=30, secret=True,
                                      getter=self.store.server_link, saver=self.save_link)
        holder.pack(side="left")
        Btn(right, "Join now", self.join_now, icon=I_PLAY, kind="ghost").pack(side="left", padx=(px(10), 0))
        self.link_var = var
        self.bind_number(setting_row(box, "Wait until I'm away (minutes)", "0 = right away. Otherwise only "
                                     "rejoin once nobody has used this PC for that long."),
                         "rejoin_when_away_minutes", 0, 120, default="0").pack()
        box = card(p, "AFK safety")
        self.bind_switch(setting_row(box, "Keep PC awake", "Stop the PC from sleeping or turning off the screen "
                                     "while Pet Alert runs.", first=True), "keep_awake").pack()
        self.bind_number(setting_row(box, "No-spawn warning (minutes)", "Warn in Discord when nothing spawns for "
                                     "this long. 0 = off."), "warn_after_quiet_minutes", 0, 240, default="20").pack()
        box = card(p, "Advanced")
        self.bind_number(setting_row(box, "Read the chat every (seconds)", "The big spawn banner is checked "
                                     "twice a second no matter what.", first=True), "check_every", 0.5, 30,
                         step=0.5, default="2").pack()
        tk.Frame(p, bg=BG, height=px(10)).pack()

    def save_link(self, link):
        if self.loading:
            return
        # Older files keep the link in 'rejoin:' itself - switch to 'rejoin: on/off' + 'server_link:'.
        if self.store.get("rejoin", "off").strip().lower() not in pa.ON_WORDS + pa.OFF_WORDS:
            self.setting("rejoin", "on")
        self.setting("server_link", link)

    def join_now(self):
        url = pa.rejoin_url(self.store.server_link())
        if not url:
            messagebox.showinfo(APP_TITLE, "Paste your private server link first.")
            return
        try:
            pa.launch_roblox(url)
        except OSError as e:
            messagebox.showerror(APP_TITLE, f"Couldn't open Roblox:\n{e}")

    # ------------------------------------------------------------------ Discord
    def page_discord(self, page):
        sc = Scroller(page)
        sc.pack(fill="both", expand=True)
        p = sc.body
        page_header(p, "Discord", "Where the alerts are posted.")
        box = card(p, "Channel")
        holder, _ = self.bind_entry(setting_row(box, "Webhook link", "Server Settings > Integrations > Webhooks > "
                                                "Copy Webhook URL. Keep it private.", first=True),
                                    "discord", width=30, secret=True, check=lambda v: v.startswith("http"))
        holder.pack()
        holder, _ = self.bind_entry(setting_row(box, "Post as", "The name the posts show. Blank = the webhook's own "
                                                "name."), "post_as", width=30)
        holder.pack()
        box = card(p, "Check it works")
        right = setting_row(box, "Send test messages", "Posts a test line and a test ping to your channel.",
                            first=True)
        self.test_btn = Btn(right, "Send test", self.send_test, icon=I_SEND, kind="ghost")
        self.test_btn.pack()
        right = setting_row(box, "Setup guide", "Step by step: make the channel and the webhook.")
        Btn(right, "Open guide", lambda: self.open_file("HOW TO SET UP DISCORD.txt"), icon=I_HELP,
            kind="ghost").pack()
        tk.Frame(p, bg=BG, height=px(10)).pack()

    # ------------------------------------------------------------------ Messenger
    def page_messenger(self, page):
        sc = Scroller(page)
        sc.pack(fill="both", expand=True)
        p = sc.body
        page_header(p, "Messenger", "Priority pings in Facebook Messenger, sent by your own Facebook Page - "
                                    "to you and anyone you add.")
        box = card(p, "Status")
        row = tk.Frame(box, bg=PANEL)
        row.pack(fill="x", padx=px(16), pady=px(16))
        buttons = tk.Frame(row, bg=PANEL)
        buttons.pack(side="right", padx=(px(16), 0))  # packed first, so a long status line can't squeeze them
        left = tk.Frame(row, bg=PANEL)
        left.pack(side="left", fill="x", expand=True)
        self.msg_state = tk.Label(left, text="", font=(FS, 14), bg=PANEL, fg=TEXT, compound="left", padx=px(8),
                                  anchor="w")
        self.msg_state.pack(fill="x")
        self.msg_sub = tk.Label(left, text="", font=(F, 9), bg=PANEL, fg=MUTED, anchor="w", justify="left",
                                wraplength=px(420))
        self.msg_sub.pack(fill="x", pady=(px(4), 0))
        self.msg_btn = Btn(buttons, "Connect & test", self.messenger_test, icon=I_SEND, kind="accent")
        self.msg_btn.pack(side="left")
        Btn(buttons, "Setup guide", lambda: self.open_file("HOW TO SET UP MESSENGER.txt"), icon=I_HELP,
            kind="ghost").pack(side="left", padx=(px(8), 0))

        box = card(p, "People", "Everyone who has messaged your Page. They all get the priority pings. To add "
                                "someone: your Meta app > App roles > Roles > Add Testers; once they accept and "
                                "message your Page, they're in.")
        self.msg_people = tk.Frame(box, bg=PANEL)
        self.msg_people.pack(fill="x", pady=(px(4), px(4)))
        self.msg_rows, self.msg_order = {}, None
        right = setting_row(box, "Link for friends", "Opens a chat with your Page in Messenger - send it to "
                                                     "someone you've added as a tester. Searching for the Page "
                                                     "often doesn't find it.")
        self.link_btn = Btn(right, "Copy link", self.copy_page_link, icon=I_COPY, kind="ghost")
        self.link_btn.pack()

        box = card(p, "Settings")
        self.bind_switch(setting_row(box, "Send priority pings to Messenger", "Only the pets that are priority on "
                                     "the Alerts page, with the pet's picture.", first=True), "messenger").pack()
        holder, _ = self.bind_entry(setting_row(box, "Page token", "From your Meta app: Messenger API settings > "
                                                "Generate (next to your Page). Keep it private."),
                                    "messenger_token", width=30, secret=True, saver=self.save_messenger_token)
        holder.pack()

        box = card(p, "Good to know")
        for line in ("Facebook only lets your Page message someone for 24 hours after their last message to it. "
                     "About 3 hours before that ends, Pet Alert asks them for a reply - any reply keeps it on "
                     "for another 24 hours.",
                     "If your own 24 hours run out, Messenger goes quiet for you and Discord tells you. Discord "
                     "pings carry on either way.",
                     "Anyone can send STOP to the Page to stop their messages, and START to get them again. "
                     "The switches above turn someone off from here.",
                     "Only testers can get messages: a Meta app that isn't published can only message its own "
                     "admins and testers."):
            tk.Label(box, text="•  " + line, font=(F, 10), bg=PANEL, fg=MUTED, anchor="w", justify="left",
                     wraplength=px(680)).pack(fill="x", padx=px(16), pady=(px(10), 0))
        tk.Frame(box, bg=PANEL, height=px(12)).pack()
        tk.Frame(p, bg=BG, height=px(10)).pack()

    def save_messenger_token(self, token):
        if self.loading:
            return
        if not self.store.get("messenger", ""):
            self.setting("messenger", "on")  # older settings files don't have the line yet
        self.setting("messenger_token", re.sub(r"\s+", "", token))

    def copy_page_link(self):
        page_id = str(pa.load_messenger_state().get("page_id") or "")
        if not page_id.isdigit():
            messagebox.showinfo(APP_TITLE, "Paste your Page token and press Connect & test first - then Pet Alert "
                                           "knows which Page to link to.")
            return
        link = f"https://m.me/{page_id}"
        self.root.clipboard_clear()
        self.root.clipboard_append(link)
        self.root.update()  # keep it on the clipboard
        self.link_btn.set(text="Copied", icon=I_CHECK)
        self.root.after(2500, lambda: self.link_btn.set(text="Copy link", icon=I_COPY))

    def messenger_off(self):
        return [x for x in re.split(r"[\s,]+", self.store.get("messenger_off", "")) if x.isdigit()]

    def set_person(self, psid, on):
        off = [x for x in self.messenger_off() if x != psid] + ([] if on else [psid])
        self.setting("messenger_off", ", ".join(off), now=True)

    def paint_messenger(self):
        st = pa.load_messenger_state()
        chats = pa.messenger_chats(st)
        token = self.store.get("messenger_token", "").strip()
        on = is_on(self.store.get("messenger"), True)
        off = set(self.messenger_off())
        page = (st.get("page_name") or "").strip() or "your Page"
        mine = chats.get(st.get("psid") or "")
        left = pa.messenger_hours_left(mine) if mine else None
        looks = {psid: pa.messenger_person_state(c, psid in off, psid == st.get("psid"))
                 for psid, c in chats.items()}
        reach = sum(1 for look in looks.values() if look[1] == "green")
        people = f"{reach} {'person' if reach == 1 else 'people'}"
        if not token:
            look = ("Not set up", GREY, "Follow the setup guide, then paste your Page token below.")
        elif not on:
            look = ("Off", GREY, "Messenger pings are switched off below.")
        elif not mine:
            look = ("Waiting for your first message", AMBER,
                    "Send your Page any message in Messenger (like “hi”), then press Connect & test.")
        elif st.get("error"):
            look = ("Problem", RED, st["error"])
        elif looks[st["psid"]][1] != "green":
            look = ("On" if reach else "Paused", GREEN if reach else AMBER,
                    f"Not reaching you: {looks[st['psid']][0].lower()}  ·  alerts reach {people}  ·  "
                    f"Page “{page}”")
        else:
            look = ("On", GREEN, f"Alerts reach {people}  ·  yours for {pa.hours_text(left)} more  ·  "
                                 f"Page “{page}”")
        self.msg_state.config(text=look[0], image=dot(look[1], 12))
        self.msg_sub.config(text=look[2])
        self.paint_people(st, chats, looks, off)

    def paint_people(self, st, chats, looks, off):
        colors = {"green": GREEN, "amber": AMBER, "grey": GREY, "red": RED}
        order = sorted(chats, key=lambda x: (x != st.get("psid"), (chats[x].get("name") or "").lower()))
        if order != self.msg_order:  # someone new: lay the rows out again
            self.msg_order = order
            for w in self.msg_people.winfo_children():
                w.destroy()
            self.msg_rows = {}
            if not order:
                tk.Label(self.msg_people, text="Nobody yet - message your Page once, then press Connect & test.",
                         font=(F, 10), bg=PANEL, fg=MUTED, anchor="w").pack(fill="x", padx=px(16), pady=px(8))
            for i, psid in enumerate(order):
                if i:
                    divider(self.msg_people)
                row = tk.Frame(self.msg_people, bg=PANEL)
                row.pack(fill="x", padx=px(16), pady=px(8))
                sw = Switch(row, command=lambda v, x=psid: self.set_person(x, v))
                sw.pack(side="right", padx=(px(16), 0))
                left = tk.Frame(row, bg=PANEL)
                left.pack(side="left", fill="x", expand=True)
                name = tk.Label(left, font=(FS, 10), bg=PANEL, fg=TEXT, anchor="w")
                name.pack(fill="x")
                state = tk.Label(left, font=(F, 9), bg=PANEL, fg=MUTED, anchor="w", compound="left", padx=px(6),
                                 justify="left", wraplength=px(520))
                state.pack(fill="x", pady=(px(2), 0))
                self.msg_rows[psid] = (name, state, sw)
        for psid, (name, state, sw) in self.msg_rows.items():
            c = chats.get(psid, {})
            text, color = looks.get(psid, ("", "grey"))
            name.config(text=(c.get("name") or "Someone") + ("  (you)" if psid == st.get("psid") else ""))
            state.config(text=text, image=dot(colors.get(color, GREY), 8))
            if sw.value != (psid not in off):
                sw.set(psid not in off)

    def messenger_test(self):
        self.flush_now()
        token = self.store.get("messenger_token", "").strip()
        if not token:
            messagebox.showinfo(APP_TITLE, "Paste your Page token first (see the setup guide).")
            return
        self.msg_btn.enable(False)
        self.msg_btn.set(text="Sending…")

        def run():
            try:
                ok, msg = pa.messenger_test(token)
            except Exception as e:
                ok, msg = False, f"{e.__class__.__name__}: {e}"
            self.root.after(0, lambda: self.messenger_test_done(ok, msg))
        threading.Thread(target=run, daemon=True).start()

    def messenger_test_done(self, ok, msg):
        self.msg_btn.enable(True)
        self.msg_btn.set(text="Connect & test")
        self.paint_messenger()
        (messagebox.showinfo if ok else messagebox.showwarning)(APP_TITLE, msg)

    # ------------------------------------------------------------------ updates
    def check_update(self):
        self.flush_now()
        self.upd_btn.enable(False)
        self.upd_btn.set(text="Checking…")

        def run():
            changed, err, was = [], None, False
            try:
                changed = pa.update_from_github()
                if any(f.endswith(".py") for f in changed):
                    was = watcher_running()
                    if was:  # it has to restart to use the new code
                        stop_watcher()
                        for _ in range(100):
                            if not watcher_running():
                                break
                            time.sleep(0.2)
            except Exception as e:
                err = str(e) if isinstance(e, RuntimeError) else f"Couldn't reach GitHub ({e.__class__.__name__})."
            self.root.after(0, lambda: self.update_done(changed, err, was))
        threading.Thread(target=run, daemon=True).start()

    def update_done(self, changed, err, was_running):
        self.upd_btn.enable(True)
        self.upd_btn.set(text="Update")
        if err:
            messagebox.showwarning(APP_TITLE, err)
            return
        if not changed:
            messagebox.showinfo(APP_TITLE, "You already have the newest Pet Alert.")
            return
        n = len(changed)
        files = f"{n} file{'s' if n != 1 else ''}"
        if not any(f.endswith(".py") for f in changed):
            messagebox.showinfo(APP_TITLE, f"Updated {files} (pictures and guides).")
            return
        messagebox.showinfo(APP_TITLE, f"Updated {files}. Pet Alert opens again now"
                                       + (" and starts watching." if was_running else "."))
        k32.CloseHandle(_APP_MUTEX)  # so the new window can open
        subprocess.Popen([pythonw(), os.path.join(HERE, "pet_alert_app.py")] + (["--start"] if was_running else []),
                         cwd=HERE, creationflags=0x00000008 | 0x00000200, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
        self.root.destroy()

    def open_file(self, name):
        path = os.path.join(HERE, name)
        if os.path.exists(path):
            os.startfile(path)

    def send_test(self):
        if not messagebox.askyesno(APP_TITLE, "Send test messages to your Discord channel now?\n\n"
                                              "That's a test spawn line and a test @everyone ping."):
            return
        self.flush_now()
        self.test_btn.enable(False)
        self.test_btn.set(text="Sending…")

        def run():
            try:
                r = subprocess.run([pythonw(), os.path.join(HERE, "pet_alert.py"), "--test-discord"], cwd=HERE,
                                   capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
                                   creationflags=0x08000000)  # CREATE_NO_WINDOW
                ok = "Done." in r.stdout
                msg = "Sent - check your Discord channel." if ok else (pa.ANSI.sub("", r.stdout + r.stderr).strip()[-400:]
                                                                      or "Nothing was sent.")
            except Exception as e:
                ok, msg = False, str(e)
            self.root.after(0, lambda: self.test_done(ok, msg))
        threading.Thread(target=run, daemon=True).start()

    def test_done(self, ok, msg):
        self.test_btn.enable(True)
        self.test_btn.set(text="Send test")
        (messagebox.showinfo if ok else messagebox.showwarning)(APP_TITLE, msg)

    # ------------------------------------------------------------------ running Pet Alert
    def toggle_run(self):
        if self.state in ("starting", "stopping"):
            return
        self.flush_now()
        if watcher_running():
            if stop_watcher():
                self.set_state("stopping")
            else:
                messagebox.showwarning(APP_TITLE, "Pet Alert didn't answer. If it's in a black window, close that window.")
        else:
            try:
                self.proc = start_watcher()
            except OSError as e:
                messagebox.showerror(APP_TITLE, f"Couldn't start Pet Alert:\n{e}")
                return
            self.notice = ""
            self.set_state("starting")

    def set_state(self, state):
        self.state, self.state_since = state, time.time()
        self.paint_state()

    def poll(self):
        try:
            self.tick()
        finally:
            self.root.after(1000, self.poll)

    def tick(self):
        running = watcher_running()
        waited = time.time() - self.state_since
        if self.state == "starting":
            if running:
                self.set_state("running")
            elif self.proc is not None and self.proc.poll() is not None:
                self.notice = "Pet Alert stopped right after starting - see Activity."
                self.set_state("stopped")
            elif waited > 45:
                self.notice = "Pet Alert is taking long to start - see Activity."
                self.set_state("stopped")
        elif self.state == "stopping":
            if not running:
                self.notice = ""
                self.set_state("stopped")
            elif waited > 40:
                self.set_state("running")
        else:
            new = "running" if running else "stopped"
            if new != self.state:
                if self.was_running and not running:
                    self.notice = f"Pet Alert stopped at {datetime.now():%H:%M}."
                self.set_state(new)
        self.was_running = running and self.state == "running"
        if self.store.changed_outside():
            self.store.reload()
            self.refresh_all()
        self.paint_state()
        self.paint_messenger()
        self.read_spawns()
        self.read_log()

    def status(self):
        try:
            with open(pa.STATUS_FILE, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def paint_state(self):
        st = self.state
        info = self.status() if st == "running" else {}
        fresh = info.get("running") and time.time() - info.get("beat", 0) < 20
        look = {"running": ("Running", GREEN), "starting": ("Starting…", AMBER),
                "stopping": ("Stopping…", AMBER), "stopped": ("Stopped", GREY)}[st]
        self.state_l.config(text=look[0], image=dot(look[1], 14))
        self.side_state.config(text=look[0], image=dot(look[1], 9))
        if st == "running":
            if fresh:
                since = info.get("started", "")[11:16]
                n = info.get("posted", 0)
                text = f"Watching since {since}  ·  {n} spawn{'s' if n != 1 else ''} posted"
                if info.get("turn") == "standby":
                    text = f"Watching since {since}  ·  standing by: the main PC is posting to Discord"
                elif info.get("turn") == "backup":
                    text += "  ·  the main PC isn't watching, so this one posts"
                self.state_sub.config(text=text, fg=MUTED)
            elif info.get("beat"):
                ago = int(time.time() - info["beat"])
                self.state_sub.config(text=f"Watching  ·  no update for {ago // 60} min {ago % 60} s", fg=AMBER)
            else:
                self.state_sub.config(text="Watching (an older Pet Alert - Stop and Start it to see more here)",
                                      fg=MUTED)
            self.go.set("Stop", I_STOP, "danger")
        elif st == "stopped":
            self.state_sub.config(text=self.notice or "Spawns aren't being watched. Press Start.",
                                  fg=AMBER if self.notice else MUTED)
            self.go.set("Start", I_PLAY, "accent")
        else:
            self.state_sub.config(text="One moment…", fg=MUTED)
        self.go.enable(st in ("running", "stopped"))
        # Roblox
        v, sub = self.stat["roblox"]
        r = info.get("roblox") if fresh else None
        text, color, hint = {"ok": ("In game", GREEN, "Reading the game"),
                             "closed": ("Closed", RED, "Auto-rejoin reopens it" if self.store.rejoin_on() else "Open Roblox"),
                             "minimized": ("Minimized", AMBER, "Restore the window"),
                             "disconnected": ("Disconnected", RED, "Rejoining" if self.store.rejoin_on() else "Rejoin the server"),
                             "starting": ("Checking…", GREY, "")}.get(
            r, ("—", None, "Stop and Start Pet Alert to see this" if st == "running" else "Pet Alert isn't running"))
        v.config(text=("  " if color else "") + text, image=dot(color, 10) if color else "")
        sub.config(text=hint)

    def read_spawns(self):
        try:
            mtime = os.path.getmtime(pa.LOG_FILE)
        except OSError:
            return
        if mtime == self.spawn_mtime:
            return
        self.spawn_mtime = mtime
        rows = []
        try:
            with open(pa.LOG_FILE, encoding="utf-8", errors="replace", newline="") as f:
                for row in csv.reader(f):
                    if len(row) >= 5 and re.match(r"\d{4}-\d\d-\d\d \d", row[0]):
                        rows.append(row)
        except OSError:
            return
        today = datetime.now().strftime("%Y-%m-%d")
        todays = [r for r in rows if r[0].startswith(today)]
        pings = sum(1 for r in todays if r[4].startswith("priority"))
        v, sub = self.stat["today"]
        v.config(text=str(len(todays)))
        sub.config(text=f"{pings} pinged  ·  {len(todays) - pings} in the list")
        v, sub = self.stat["last"]
        if rows:
            last = rows[-1]
            v.config(text=(last[1] or "Unreadable").title())
            sub.config(text=f"{last[3]}  ·  {last[0][11:16]}" + ("" if last[0].startswith(today) else f"  ·  {last[0][:10]}"))
        tree = self.tree
        tree.delete(*tree.get_children())
        for r in reversed(rows[-300:]):
            when, name, color, place, how = r[0], r[1], r[2], r[3], r[4]
            kind = how.split()[0] if how else ""
            label = {"priority": "Ping", "want": "Wanted", "list": "List", "ignore": "Left out"}.get(kind, kind.title())
            tag = {"priority": "ping", "want": "want", "ignore": "muted"}.get(kind, "")
            day = "" if when.startswith(today) else f"{when[5:10]} "
            tree.insert("", "end", image=dot(color_hex(color), 9),
                        values=(day + when[11:16], (name or "Unreadable").title(), place, label), tags=(tag,))

    def read_log(self):
        path = pa.RUN_LOG_FILE
        try:
            size = os.path.getsize(path)
        except OSError:
            return
        if size < self.log_pos:  # a new start: the log began again
            self.log_pos = 0
            self.log_text.config(state="normal")
            self.log_text.delete("1.0", "end")
            self.log_text.config(state="disabled")
        if size == self.log_pos:
            return
        try:
            with open(path, "rb") as f:
                if self.log_pos == 0 and size > 200_000:
                    self.log_pos = size - 200_000
                f.seek(self.log_pos)
                chunk = f.read()
        except OSError:
            return
        cut = chunk.rfind(b"\n")
        if cut < 0:
            return
        self.log_pos += cut + 1
        lines = chunk[:cut + 1].decode("utf-8", errors="replace").splitlines()
        t = self.log_text
        at_end = t.yview()[1] > 0.98
        t.config(state="normal")
        for line in lines:
            tag = ("ping" if "PRIORITY" in line or "WANTED" in line else "bad" if " ! " in line or "Traceback" in line
                   or "Error" in line else "new" if "New:" in line else "")
            t.insert("end", line + "\n", tag)
        extra = int(t.index("end-1c").split(".")[0]) - 3000
        if extra > 0:
            t.delete("1.0", f"{extra}.0")
        t.config(state="disabled")
        if at_end:
            t.see("end")

    # -- closing
    def flush_now(self):
        if self.save_job:
            self.root.after_cancel(self.save_job)
            self.save()

    def close(self):
        self.flush_now()
        self.root.destroy()

    def run(self):
        self.root.mainloop()


def color_hex(name):
    c = pa.COLOR_BAR.get(name, 0x80848E)
    if name == "dark":
        c = 0x4E5058  # a black dot wouldn't show on the dark background
    return f"#{c:06x}"


def placeholder(combo, var, hint):
    """Grey hint text in an empty box."""
    def show(_=None):
        if not var.get():
            var.set(hint)
            combo.config(foreground=FAINT)

    def hide(_=None):
        if var.get() == hint:
            var.set("")
        combo.config(foreground=TEXT)
    combo.bind("<FocusIn>", hide, add="+")
    combo.bind("<FocusOut>", show, add="+")
    combo.bind("<<ComboboxSelected>>", hide, add="+")
    show()


ERROR_FILE = os.path.join(HERE, "pet_alert_app_error.txt")


def report_error(text, shown=[]):
    """There's no console behind this window, so errors go to a file and a message box."""
    try:
        with open(ERROR_FILE, "a", encoding="utf-8") as f:
            f.write(f"--- {datetime.now():%Y-%m-%d %H:%M:%S}\n{text}\n")
    except OSError:
        pass
    if not shown:  # once is enough
        shown.append(1)
        try:
            messagebox.showerror(APP_TITLE, "Something went wrong in the Pet Alert app:\n\n" + text[-700:] +
                                 "\n\n(Saved in pet_alert_app_error.txt.)")
        except Exception:
            pass


if __name__ == "__main__":
    # --start: also start Pet Alert (if it isn't running).  --page NAME: open on that page.
    import traceback
    try:
        if not already_open():
            app = App()
            app.root.report_callback_exception = lambda *exc: report_error("".join(traceback.format_exception(*exc)))
            if "--page" in sys.argv[:-1]:
                app.show(sys.argv[sys.argv.index("--page") + 1])
            if "--start" in sys.argv:
                app.root.after(800, lambda: None if watcher_running() else app.toggle_run())
            app.run()
    except Exception:
        report_error(traceback.format_exc())
