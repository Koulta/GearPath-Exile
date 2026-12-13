"""GearPath Exile - proof-of-concept overlay (Windows).

Copy an item in Path of Exile 2 and an upgrade card appears next to your cursor,
calculated by Path of Building against your build.

Hotkey (change it in Settings):
  * Ctrl+C (default): the app does nothing to the game. You press the game's own
    copy key; when the clipboard changes to a PoE item, the app reads it once.
  * Any other combo (e.g. Alt+D, F2): pressing it sends ONE Ctrl+C to the game
    (one action per key press, like other approved trade tools), then reads it once.

Read-only by design: no memory reading, no game-file changes, no automation.
This product isn't affiliated with or endorsed by Grinding Gear Games in any way.
"""
import ctypes, ctypes.wintypes as wt, json, os, queue, subprocess, sys, tempfile, threading, time
import tkinter as tk
from tkinter import filedialog, ttk

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gpx  # noqa: E402  (shared scoring and helpers)
import update_data  # noqa: E402
import app_update  # noqa: E402

APP = "GearPath Exile"
SETTINGS_DIR = os.path.join(os.environ.get("APPDATA", HERE), APP)
SETTINGS_PATH = os.path.join(SETTINGS_DIR, "settings.json")
DEFAULTS = {"hotkey": "Ctrl+C", "build": "", "pob": "", "only_poe": True, "card_seconds": 10,
            "use_installed_pob": False, "auto_update": True, "auto_reload": True,
            "focus": "Balanced", "chase": ["None", "None", "None"],
            "auto_app_update": True}
UPDATE_EVERY_HOURS = 6
HOTKEY_PRESETS = ["Ctrl+C", "Alt+D", "Ctrl+D", "Ctrl+Shift+C", "F2", "F3", "F4"]

TIER_COLORS = {"Junk": "#8a847a", "Common": "#e6e0d4", "Uncommon": "#4fd36a", "Rare": "#5b9bff",
               "Epic": "#b86cff", "Legendary": "#ff8a1f", "Chase": "#35d6c6"}
BG, PANEL, TEXT, MUTED, GOOD, BAD = "#0d0907", "#160f0b", "#d8cfc0", "#8f8374", "#5fd17a", "#ff6a5a"

user32 = ctypes.windll.user32 if os.name == "nt" else None


def load_settings():
    s = dict(DEFAULTS)
    try:
        with open(SETTINGS_PATH, encoding="utf-8") as f:
            s.update(json.load(f))
    except (OSError, ValueError):
        pass
    return s


def save_settings(s):
    os.makedirs(SETTINGS_DIR, exist_ok=True)
    with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
        json.dump(s, f, indent=2)


# ---------------------------------------------------------------- hotkeys (Win32)
MOD = {"alt": 0x1, "ctrl": 0x2, "shift": 0x4, "win": 0x8}
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312


def parse_hotkey(text):
    """'Ctrl+Shift+C' -> (modifier flags, virtual-key code). Raises ValueError."""
    parts = [p.strip().lower() for p in text.split("+") if p.strip()]
    if not parts:
        raise ValueError("empty hotkey")
    mods, key = 0, parts[-1]
    for p in parts[:-1]:
        if p not in MOD:
            raise ValueError(f"unknown modifier '{p}'")
        mods |= MOD[p]
    if len(key) == 1 and key.isalnum():
        vk = ord(key.upper())
    elif key.startswith("f") and key[1:].isdigit() and 1 <= int(key[1:]) <= 12:
        vk = 0x70 + int(key[1:]) - 1
    else:
        raise ValueError(f"unknown key '{key}'")
    return mods, vk


def is_passive(hotkey):
    return hotkey.replace(" ", "").lower() == "ctrl+c"


def poe_focused():
    if not user32:
        return True
    hwnd = user32.GetForegroundWindow()
    buf = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(hwnd, buf, 256)
    return buf.value.strip() == "Path of Exile 2"


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _INPUTUNION(ctypes.Union):
    # MOUSEINPUT is the largest member (32 bytes on 64-bit); the pad keeps the size right.
    _fields_ = [("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _INPUTUNION)]


def send_copy():
    """Send exactly one Ctrl+C (the game's item-copy command)."""
    events = []
    for vk, up in ((0x11, 0), (0x43, 0), (0x43, 2), (0x11, 2)):  # Ctrl down, C down, C up, Ctrl up
        i = INPUT(type=1)
        i.u.ki = KEYBDINPUT(vk, 0, up, 0, 0)
        events.append(i)
    arr = (INPUT * len(events))(*events)
    user32.SendInput(len(events), arr, ctypes.sizeof(INPUT))


def wait_modifiers_released(timeout=0.6):
    """Let go of Alt/Shift/Win from the user's own hotkey before copying,
    so the game gets a plain Ctrl+C."""
    end = time.time() + timeout
    while time.time() < end:
        if not any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in (0x10, 0x11, 0x12, 0x5B, 0x5C)):
            return
        time.sleep(0.02)


class HotkeyThread(threading.Thread):
    """Registers one global hotkey and posts 'pressed' to the queue each time."""

    def __init__(self, hotkey, q):
        super().__init__(daemon=True)
        self.hotkey, self.q, self.tid, self.error = hotkey, q, None, None
        self.ready = threading.Event()

    def run(self):
        self.tid = ctypes.windll.kernel32.GetCurrentThreadId()
        try:
            mods, vk = parse_hotkey(self.hotkey)
            if not user32.RegisterHotKey(None, 1, mods | MOD_NOREPEAT, vk):
                raise OSError(f"{self.hotkey} is already used by another program")
        except (ValueError, OSError) as e:
            self.error = str(e)
            self.ready.set()
            return
        self.ready.set()
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY:
                self.q.put("pressed")
        user32.UnregisterHotKey(None, 1)

    def stop(self):
        if self.tid:
            user32.PostThreadMessageW(self.tid, 0x0012, 0, 0)  # WM_QUIT


# ---------------------------------------------------------------- PoB engine
class Engine:
    """Keeps Path of Building running in the background so each check takes ~20 ms."""

    def __init__(self, pob, build_xml):
        self.lock = threading.Lock()
        fd, self.xml_path = tempfile.mkstemp(suffix=".xml")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(build_xml)
        lib = "lua" if os.path.isdir(os.path.join(pob, "lua")) else "../runtime/lua"
        env = dict(os.environ, LUA_PATH=f"{lib}/?.lua;{lib}/?/init.lua;;")
        flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
        self.proc = subprocess.Popen(
            [gpx.find_luajit(), os.path.join(HERE, "engine.lua"), "--serve", self.xml_path],
            cwd=pob, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", creationflags=flags)
        first = self._read()
        if not first.get("ready"):
            raise RuntimeError(first.get("error") or self.proc.stderr.read()[-800:])

    def _read(self):
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("Path of Building stopped: " + self.proc.stderr.read()[-800:])
            if line.startswith("{"):
                return json.loads(line)

    def check(self, item_text):
        with self.lock:
            self.proc.stdin.write(json.dumps({"item": item_text}) + "\n")
            self.proc.stdin.flush()
            return self._read()

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.terminate()
        except OSError:
            pass
        try:
            os.unlink(self.xml_path)
        except OSError:
            pass


# ---------------------------------------------------------------- UI
class App:
    def __init__(self, root):
        self.root, self.q = root, queue.Queue()
        self.s = load_settings()
        self.engine, self.hk, self.card = None, None, None
        self.updating = False
        self.build_mtime = None
        self.engine_starting = False
        self.last_seq = user32.GetClipboardSequenceNumber() if user32 else 0
        try:
            self.version = app_update.local_version()
        except (OSError, ValueError, KeyError):
            self.version = {"version": "?", "repo": ""}
        self.app_updating = False
        root.title(f"{APP} {self.version['version']} – Settings")
        root.configure(bg=BG)
        root.resizable(False, False)
        self.build_settings_ui()
        self.apply(save=False)
        root.after(100, self.tick)
        root.after(2000, self.watch_build)
        root.after(3000, self.auto_data_check)
        root.after(5000, self.auto_app_check)
        root.protocol("WM_DELETE_WINDOW", self.quit)
        root.deiconify()
        root.lift()

    def build_settings_ui(self):
        r = self.root
        st = ttk.Style(r)
        st.theme_use("clam")
        st.configure(".", background=BG, foreground=TEXT, fieldbackground=PANEL)
        st.configure("TButton", background="#2a1d14", foreground="#f0d9a8", bordercolor="#6b5236", padding=8)
        st.map("TButton", background=[("active", "#3a281a")])
        st.configure("TCheckbutton", background=BG, foreground=TEXT)
        st.configure("TCombobox", fieldbackground=PANEL, background="#2a1d14", foreground=TEXT, arrowcolor="#f0d9a8",
                     bordercolor="#6b5236", lightcolor=PANEL, darkcolor=PANEL, selectbackground=PANEL, selectforeground=TEXT)
        st.map("TCombobox", fieldbackground=[("readonly", PANEL)], foreground=[("readonly", TEXT)],
               selectbackground=[("readonly", PANEL)], selectforeground=[("readonly", TEXT)])
        r.option_add("*TCombobox*Listbox.background", PANEL)
        r.option_add("*TCombobox*Listbox.foreground", TEXT)
        r.option_add("*TCombobox*Listbox.selectBackground", "#3a281a")
        frm = tk.Frame(r, bg=BG, padx=20, pady=16)
        frm.pack(fill="both")
        tk.Label(frm, text=APP, bg=BG, fg="#e3cfa6", font=("Georgia", 18)).grid(row=0, column=0, columnspan=3, sticky="w")
        tk.Label(frm, text="Copy an item in game to see if it's an upgrade.", bg=BG, fg=MUTED).grid(row=1, column=0, columnspan=3, sticky="w", pady=(0, 12))

        tk.Label(frm, text="Check-item hotkey", bg=BG, fg=TEXT).grid(row=2, column=0, sticky="w")
        self.hotkey_var = tk.StringVar(value=self.s["hotkey"])
        ttk.Combobox(frm, textvariable=self.hotkey_var, values=HOTKEY_PRESETS, width=18).grid(row=2, column=1, sticky="w", pady=4)
        tk.Label(frm, text="Type any combo, e.g. Ctrl+Alt+Q", bg=BG, fg=MUTED).grid(row=2, column=2, sticky="w", padx=8)

        tk.Label(frm, text="Your build", bg=BG, fg=TEXT).grid(row=3, column=0, sticky="w")
        self.build_var = tk.StringVar(value=self.s["build"])
        tk.Entry(frm, textvariable=self.build_var, width=40, bg=PANEL, fg=TEXT, insertbackground=TEXT).grid(row=3, column=1, sticky="w", pady=4)
        ttk.Button(frm, text="Browse…", command=self.pick_build).grid(row=3, column=2, sticky="w", padx=8)
        tk.Label(frm, text="A text file with your Path of Building code, or a saved .xml build", bg=BG, fg=MUTED).grid(row=4, column=1, columnspan=2, sticky="w")

        tk.Label(frm, text="Focus", bg=BG, fg=TEXT).grid(row=5, column=0, sticky="w", pady=(10, 0))
        self.focus_var = tk.StringVar(value=self.s["focus"] if self.s["focus"] in gpx.FOCUS else "Balanced")
        ttk.Combobox(frm, textvariable=self.focus_var, values=list(gpx.FOCUS), state="readonly", width=18).grid(row=5, column=1, sticky="w", pady=(10, 0))
        tk.Label(frm, text="How DPS and survivability are weighed", bg=BG, fg=MUTED).grid(row=5, column=2, sticky="w", padx=8, pady=(10, 0))
        tk.Label(frm, text="Also value", bg=BG, fg=TEXT).grid(row=6, column=0, sticky="w")
        chase_row = tk.Frame(frm, bg=BG)
        chase_row.grid(row=6, column=1, columnspan=2, sticky="w", pady=4)
        picks = (list(self.s.get("chase") or []) + ["None"] * 3)[:3]
        self.chase_vars = []
        for p in picks:
            v = tk.StringVar(value=p if p in gpx.CHASE else "None")
            ttk.Combobox(chase_row, textvariable=v, values=list(gpx.CHASE), state="readonly", width=22).pack(side="left", padx=(0, 6))
            self.chase_vars.append(v)

        self.only_poe_var = tk.BooleanVar(value=self.s["only_poe"])
        ttk.Checkbutton(frm, text="Only when Path of Exile 2 is the active window", variable=self.only_poe_var).grid(row=7, column=0, columnspan=3, sticky="w", pady=(10, 4))

        self.installed_var = tk.BooleanVar(value=self.s["use_installed_pob"])
        ttk.Checkbutton(frm, text="Calculate with my installed Path of Building (off = bundled copy with PoE 2 1.0 items)",
                        variable=self.installed_var).grid(row=8, column=0, columnspan=3, sticky="w", pady=(0, 4))

        self.auto_update_var = tk.BooleanVar(value=self.s["auto_update"])
        ttk.Checkbutton(frm, text=f"Keep game data up to date automatically (checks on start and every {UPDATE_EVERY_HOURS} hours)",
                        variable=self.auto_update_var).grid(row=9, column=0, columnspan=3, sticky="w", pady=(0, 4))
        self.auto_reload_var = tk.BooleanVar(value=self.s["auto_reload"])
        ttk.Checkbutton(frm, text="Reload my build when the file changes (e.g. after you save in Path of Building)",
                        variable=self.auto_reload_var).grid(row=10, column=0, columnspan=3, sticky="w", pady=(0, 4))

        self.auto_app_var = tk.BooleanVar(value=self.s["auto_app_update"])
        ttk.Checkbutton(frm, text="Update GearPath Exile automatically (new versions install and the app restarts itself)",
                        variable=self.auto_app_var).grid(row=11, column=0, columnspan=3, sticky="w", pady=(0, 4))

        ttk.Button(frm, text="Save and apply", command=self.apply).grid(row=12, column=0, sticky="w", pady=(12, 0))
        ttk.Button(frm, text="Test with sample item", command=self.test_sample).grid(row=12, column=1, sticky="w", pady=(12, 0))
        ttk.Button(frm, text="Check for data update", command=lambda: self.data_check(manual=True)).grid(row=12, column=2, sticky="w", pady=(12, 0))
        self.status = tk.Label(frm, text="", bg=BG, fg=MUTED, justify="left", wraplength=520)
        self.status.grid(row=13, column=0, columnspan=3, sticky="w", pady=(12, 0))
        self.app_label = tk.Label(frm, text=f"App: version {self.version['version']}", bg=BG, fg=MUTED, justify="left", wraplength=520)
        self.app_label.grid(row=15, column=0, columnspan=3, sticky="w", pady=(2, 0))
        self.data_label = tk.Label(frm, text=self.data_summary(), bg=BG, fg=MUTED, justify="left", wraplength=520)
        self.data_label.grid(row=14, column=0, columnspan=3, sticky="w", pady=(4, 0))
        tk.Label(frm, text="Not affiliated with or endorsed by Grinding Gear Games.", bg=BG, fg="#5a5046").grid(row=16, column=0, columnspan=3, sticky="w", pady=(10, 0))

    def pick_build(self):
        p = filedialog.askopenfilename(title="Choose your build", filetypes=[("Build code or XML", "*.txt *.xml"), ("All files", "*.*")])
        if p:
            self.build_var.set(p)

    def set_status(self, text, color=MUTED):
        self.status.config(text=text, fg=color)

    def apply(self, save=True):
        hotkey = self.hotkey_var.get().strip() or "Ctrl+C"
        if not is_passive(hotkey):
            try:
                parse_hotkey(hotkey)
            except ValueError as e:
                self.set_status(f"Hotkey not recognised: {e}", BAD)
                return
        self.s.update(hotkey=hotkey, build=self.build_var.get().strip(), only_poe=self.only_poe_var.get(),
                      use_installed_pob=self.installed_var.get(),
                      auto_update=self.auto_update_var.get(), auto_reload=self.auto_reload_var.get(),
                      focus=self.focus_var.get(), chase=[v.get() for v in self.chase_vars],
                      auto_app_update=self.auto_app_var.get())
        if save:
            save_settings(self.s)
        # Hotkey
        if self.hk:
            self.hk.stop()
            self.hk = None
        if not is_passive(hotkey) and user32:
            self.hk = HotkeyThread(hotkey, self.q)
            self.hk.start()
            self.hk.ready.wait(2)
            if self.hk.error:
                self.set_status(f"Couldn't use {hotkey}: {self.hk.error}. Pick another.", BAD)
                self.hk = None
                return
        # Engine (restart only when the build changes)
        if not self.s["build"]:
            self.set_status("Choose your build file to start.", MUTED)
            return
        self.start_engine()

    def start_engine(self, note=None):
        pob = gpx.find_pob(self.s.get("pob"), self.s.get("use_installed_pob"))
        if not pob:
            self.set_status("Couldn't find Path of Building 2. Install or update it first.", BAD)
            return
        try:
            xml = gpx.load_build_xml(self.s["build"])
        except Exception as e:  # noqa: BLE001
            self.set_status(f"Couldn't read your build: {e}", BAD)
            return
        if self.engine:
            self.engine.close()
            self.engine = None
        self.build_mtime = self.file_mtime(self.s["build"])
        self.engine_starting = True
        self.set_status(note or "Starting Path of Building in the background (about 5 seconds)…")

        def boot():
            try:
                eng = Engine(pob, xml)
                self.q.put(("engine", eng))
            except Exception as e:  # noqa: BLE001
                self.q.put(("error", f"Path of Building failed to start: {e}"))
            self.engine_starting = False

        threading.Thread(target=boot, daemon=True).start()

    def ready_text(self):
        hk = self.s["hotkey"]
        how = "Press Ctrl+C on an item in game" if is_passive(hk) else f"Hover an item in game and press {hk}"
        return f"Ready. {how}."

    # Main loop: engine/boot messages, hotkey presses, and clipboard changes.
    def tick(self):
        try:
            while True:
                msg = self.q.get_nowait()
                if msg == "pressed":
                    self.on_hotkey()
                elif msg[0] == "engine":
                    self.engine = msg[1]
                    self.set_status(self.ready_text(), GOOD)
                elif msg[0] == "error":
                    self.set_status(msg[1], BAD)
                elif msg[0] == "status":
                    self.set_status(msg[1])
                elif msg[0] == "data":
                    self.data_label.config(text=msg[1], fg=msg[2] if len(msg) > 2 else MUTED)
                elif msg[0] == "app":
                    self.app_label.config(text=msg[1], fg=msg[2] if len(msg) > 2 else MUTED)
                elif msg[0] == "app_restart":
                    self.restart_app()
                elif msg[0] == "pending":
                    self.apply_data_update(msg[1])
        except queue.Empty:
            pass
        if user32 and is_passive(self.s["hotkey"]):
            seq = user32.GetClipboardSequenceNumber()
            if seq != self.last_seq:
                self.last_seq = seq
                if not self.s["only_poe"] or poe_focused():
                    self.read_and_check(require_item=True)
        self.root.after(100, self.tick)

    def on_hotkey(self):
        if self.s["only_poe"] and not poe_focused():
            return
        wait_modifiers_released()
        send_copy()  # the one game action for this key press
        self.root.after(120, lambda: self.read_and_check(require_item=False))

    def read_and_check(self, require_item):
        try:
            text = self.root.clipboard_get()
        except tk.TclError:
            return
        if "Rarity:" not in text:
            if not require_item:
                self.show_message("No item copied. Hover an item first.")
            return
        self.last_seq = user32.GetClipboardSequenceNumber() if user32 else 0
        if not self.engine:
            self.show_message("Path of Building is still starting…")
            return
        try:
            r = self.engine.check(text)
        except Exception as e:  # noqa: BLE001
            self.show_message(f"Engine error: {e}")
            return
        if not r.get("ok"):
            self.show_message(r.get("error", "Couldn't check that item."))
            return
        self.show_card(r)

    # ------------------------------------------------------------ automation
    @staticmethod
    def file_mtime(path):
        try:
            return os.path.getmtime(path)
        except OSError:
            return None

    def watch_build(self):
        """Reload the build when its file changes, e.g. after a save in Path of Building."""
        try:
            if self.s.get("auto_reload") and self.s.get("build") and not self.engine_starting and not self.updating:
                m = self.file_mtime(self.s["build"])
                if m and self.build_mtime and m != self.build_mtime:
                    self.start_engine(note="Your build file changed, reloading it…")
        finally:
            self.root.after(2000, self.watch_build)

    @staticmethod
    def data_summary():
        st = update_data.read_state()
        if not st.get("commit"):
            return "Game data: bundled copy."
        ago = update_data.last_checked()
        when = "not checked yet" if ago is None else (
            "checked just now" if ago < 120 else
            f"checked {int(ago // 60)} min ago" if ago < 3600 else
            f"checked {int(ago // 3600)} h ago")
        return f"Game data: Path of Building {st['commit'][:7]} ({st.get('date', '')[:10]}), {when}."

    def auto_data_check(self):
        """On start and then every few hours, check GitHub quietly in the background."""
        try:
            if self.s.get("auto_update") and not self.s.get("use_installed_pob"):
                ago = update_data.last_checked()
                if ago is None or ago > UPDATE_EVERY_HOURS * 3600:
                    self.data_check(manual=False)
        finally:
            self.root.after(30 * 60 * 1000, self.auto_data_check)

    def data_check(self, manual):
        """Download and verify new data in the background while you keep playing;
        the engine only pauses for the few seconds it takes to swap and restart."""
        if self.s.get("use_installed_pob"):
            if manual:
                self.q.put(("data", "Data updates apply to the bundled copy. Untick 'Calculate with my installed Path of Building' first.", BAD))
            return
        if self.updating:
            return
        self.updating = True
        self.q.put(("data", "Game data: checking GitHub for new Path of Building data…"))

        def work():
            try:
                pending = update_data.prepare(log=lambda m: self.q.put(("data", "Game data: " + m)))
                if pending:
                    self.q.put(("pending", pending))
                    return
                self.q.put(("data", self.data_summary()))
            except Exception as e:  # noqa: BLE001
                self.q.put(("data", f"Game data: update failed, nothing was changed ({e}). Will retry later.", BAD))
            self.updating = False

        threading.Thread(target=work, daemon=True).start()

    def auto_app_check(self):
        """Check GitHub for a new GearPath Exile on start and every few hours."""
        try:
            if self.s.get("auto_app_update"):
                last = app_update.read_state().get("checked")
                if not last or time.time() - last > UPDATE_EVERY_HOURS * 3600:
                    self.app_check()
        finally:
            self.root.after(30 * 60 * 1000, self.auto_app_check)

    def app_check(self):
        if self.app_updating:
            return
        if not self.version.get("repo"):
            self.q.put(("app", f"App: version {self.version['version']} (update channel not set up yet)"))
            return
        self.app_updating = True

        def work():
            try:
                rel = app_update.update(log=lambda m: self.q.put(("app", "App: " + m)))
                if rel:
                    self.q.put(("app", f"App: updated to {rel['tag'].lstrip('vV')}, restarting…", GOOD))
                    self.q.put(("app_restart",))
                    return
            except Exception as e:  # noqa: BLE001
                self.q.put(("app", f"App: update failed, nothing was changed ({e}). Will retry later.", BAD))
            self.app_updating = False

        threading.Thread(target=work, daemon=True).start()

    def restart_app(self):
        """Start the new version, then close this one."""
        flags = 0x00000008 if os.name == "nt" else 0  # DETACHED_PROCESS
        subprocess.Popen([sys.executable, os.path.join(HERE, "overlay.pyw")], cwd=HERE, creationflags=flags)
        self.root.after(300, self.quit)

    def apply_data_update(self, pending):
        if self.engine:
            self.engine.close()
            self.engine = None
        try:
            update_data.commit(pending, log=lambda m: self.data_label.config(text="Game data: " + m, fg=GOOD))
        except Exception as e:  # noqa: BLE001
            self.data_label.config(text=f"Game data: couldn't swap in the update ({e}). Will retry later.", fg=BAD)
        self.updating = False
        if self.s.get("build"):
            self.start_engine(note="Game data updated, restarting Path of Building…")

    def test_sample(self):
        if not self.engine:
            self.set_status("Choose your build and press Save and apply first.", BAD)
            return
        with open(os.path.join(HERE, "samples", "item_great_sword.txt"), encoding="utf-8") as f:
            r = self.engine.check(f.read())
        if r.get("ok"):
            self.show_card(r)
        else:
            self.set_status(r.get("error", "Sample check failed"), BAD)

    # ------------------------------------------------------------ result card
    def close_card(self, *_):
        if self.card:
            self.card.destroy()
            self.card = None

    def new_card(self, border):
        self.close_card()
        c = tk.Toplevel(self.root)
        c.overrideredirect(True)
        c.attributes("-topmost", True)
        c.configure(bg=border)
        c.bind("<Button-1>", self.close_card)
        c.bind("<Escape>", self.close_card)
        self.card = c
        inner = tk.Frame(c, bg=PANEL, padx=16, pady=12)
        inner.pack(padx=2, pady=2)
        return c, inner

    def place_card(self, c):
        c.update_idletasks()
        x, y = self.root.winfo_pointerx() + 24, self.root.winfo_pointery() - 20
        sw, sh = c.winfo_screenwidth(), c.winfo_screenheight()
        x = min(x, sw - c.winfo_width() - 10)
        y = max(10, min(y, sh - c.winfo_height() - 10))
        c.geometry(f"+{x}+{y}")
        c.after(int(self.s.get("card_seconds", 10) * 1000), self.close_card)

    def show_message(self, text):
        c, inner = self.new_card("#6b5236")
        tk.Label(inner, text=text, bg=PANEL, fg=TEXT, font=("Segoe UI", 10)).pack()
        self.place_card(c)

    @staticmethod
    def power_color(p):
        return TIER_COLORS["Legendary"] if p >= 70 else TIER_COLORS["Epic"] if p >= 50 else \
            TIER_COLORS["Rare"] if p >= 30 else TIER_COLORS["Uncommon"] if p >= 15 else TIER_COLORS["Junk"]

    @staticmethod
    def tier_tag_color(m):
        if m.get("unknown"):
            return MUTED
        frac = (m["tiers"] - m["tier"]) / max(m["tiers"] - 1, 1)
        return TIER_COLORS["Legendary"] if frac >= 0.85 else TIER_COLORS["Epic"] if frac >= 0.6 else \
            TIER_COLORS["Rare"] if frac >= 0.35 else MUTED

    def show_card(self, r):
        sc = gpx.score(r, {"focus": self.s.get("focus"), "chase": self.s.get("chase")})
        tier, verdict, res, d = sc["tier"], sc["verdict"], sc["res"], sc["delta"]
        color = TIER_COLORS.get(tier, TEXT)
        c, inner = self.new_card(color)
        head = tk.Frame(inner, bg=PANEL)
        head.pack(fill="x")
        tk.Label(head, text=f"{tier.upper()} · {verdict}", bg=PANEL, fg=color, font=("Segoe UI", 9, "bold")).pack(side="left", anchor="n")
        ip = sc.get("itemPower")
        if ip and not ip.get("unique"):
            pw = tk.Frame(head, bg=PANEL)
            pw.pack(side="right")
            tk.Label(pw, text=str(ip["power"]), bg=PANEL, fg=self.power_color(ip["power"]), font=("Georgia", 20, "bold")).pack(anchor="e")
            tk.Label(pw, text="ITEM POWER", bg=PANEL, fg=MUTED, font=("Segoe UI", 7, "bold")).pack(anchor="e")
        if sc.get("keep"):
            tk.Label(inner, text=f"KEEP · {sc['keep']}", bg="#0f2a27", fg="#35d6c6", font=("Segoe UI", 8, "bold"), padx=6, pady=2).pack(anchor="w", pady=(4, 0))
        tk.Label(inner, text=r["item"]["name"], bg=PANEL, fg=color, font=("Georgia", 14)).pack(pady=(6, 0))
        sub = f"{res['slot']} · replaces {res['replaces']}"
        if ip and ip.get("itemLevel"):
            sub += f" · ilvl {ip['itemLevel']}"
        tk.Label(inner, text=sub, bg=PANEL, fg=MUTED, font=("Segoe UI", 9)).pack()
        if ip and not ip.get("unique") and ip.get("mods"):
            mods = tk.Frame(inner, bg=PANEL)
            mods.pack(fill="x", pady=(6, 0))
            for m in ip["mods"][:3]:
                row = tk.Frame(mods, bg=PANEL)
                row.pack(fill="x")
                tag = "–" if m.get("unknown") else f"T{m['tier']}"
                tk.Label(row, text=tag, bg=PANEL, fg=self.tier_tag_color(m), font=("Segoe UI", 9, "bold"), width=4, anchor="w").pack(side="left")
                tk.Label(row, text=m["line"], bg=PANEL, fg=TEXT, font=("Segoe UI", 9), anchor="w").pack(side="left")
            tk.Label(inner, text=f"For its level: {ip['forLevel']}", bg=PANEL, fg=MUTED, font=("Segoe UI", 8)).pack(anchor="e")
        tk.Frame(inner, bg="#6b5236", height=1, width=260).pack(pady=8)
        rows = [("DPS", "FullDPS"), ("Life", "Life"), ("EHP", "TotalEHP")]
        # Stats the player chose to chase (resistances are listed below the bars).
        for k in sc["chased"]:
            if k not in gpx.RES_KEYS and k != "Life" and (k, k) not in rows:
                rows.append((sc["labels"].get(k, k), k))
        grid = tk.Frame(inner, bg=PANEL)
        grid.pack(fill="x")
        for i, (label, key) in enumerate(rows):
            v = d[key]
            col = GOOD if v > 0.05 else BAD if v < -0.05 else MUTED
            tk.Label(grid, text=label, bg=PANEL, fg=MUTED, font=("Segoe UI", 10), width=14, anchor="w").grid(row=i, column=0, sticky="w")
            bar = tk.Canvas(grid, width=150, height=8, bg="#0a0706", highlightthickness=0)
            bar.grid(row=i, column=1, padx=6, pady=3)
            bar.create_rectangle(0, 0, min(150, abs(v) / 45 * 150), 8, fill=col, width=0)
            tk.Label(grid, text=f"{v:+.1f}%", bg=PANEL, fg=col, font=("Segoe UI", 10, "bold"), width=8, anchor="e").grid(row=i, column=2)
        before, after = r["before"], res["after"]
        res_changes = [f"{sc['labels'][k]} {after[k] - before[k]:+.0f}" for k in gpx.RES_KEYS if after[k] != before[k]]
        if res_changes:
            tk.Label(inner, text="  ".join(res_changes), bg=PANEL, fg=TEXT, font=("Segoe UI", 9)).pack(pady=(6, 0))
        if sc["drop"]:
            tk.Label(inner, text="Drops " + ", ".join(sc["drop"]) + " below cap", bg=PANEL, fg=BAD, font=("Segoe UI", 9, "bold")).pack(pady=(4, 0))
        tk.Label(inner, text=f"Focus: {self.s.get('focus', 'Balanced')}  ·  Click or Esc to close", bg=PANEL, fg="#5a5046", font=("Segoe UI", 8)).pack(pady=(8, 0))
        self.place_card(c)

    def quit(self):
        if self.hk:
            self.hk.stop()
        if self.engine:
            self.engine.close()
        self.root.destroy()


def main():
    if os.name != "nt":
        sys.exit("The overlay runs on Windows. Use gpx.py on other systems.")
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
