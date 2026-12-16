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
import ctypes, ctypes.wintypes as wt, json, math, os, queue, subprocess, sys, tempfile, threading, time
import tkinter as tk
from tkinter import filedialog, ttk

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gpx  # noqa: E402  (shared scoring and helpers)
import update_data  # noqa: E402
import app_update  # noqa: E402
import gamelog  # noqa: E402
import pob_sync  # noqa: E402

APP = "GearPath Exile"
SETTINGS_DIR = os.path.join(os.environ.get("APPDATA", HERE), APP)
SETTINGS_PATH = os.path.join(SETTINGS_DIR, "settings.json")
DEFAULTS = {"hotkey": "Ctrl+C", "build": "", "pob": "", "only_poe": True, "card_seconds": 10,
            "use_installed_pob": False, "auto_update": True, "auto_reload": True,
            "focus": "Balanced", "chase": ["None", "None", "None"],
            "auto_app_update": True, "progress": "Auto (from the game)",
            "sheet": {"Life": "", "EnergyShield": "", "FireResist": "", "DPS": ""},
            "follow_pob": False, "start_with_windows": False, "client_txt": "", "animate": True, "main_skill": ""}
MEMORY_PATH = os.path.join(SETTINGS_DIR, "memory.json")
POB2_BUILDS = os.path.join(os.path.expanduser("~"), "Documents", "Path of Building (PoE2)", "Builds")
AUTO_PROGRESS = "Auto (from the game)"
PROGRESS = ["Use my build's settings", "Act 1", "Act 2", "Act 3", "Act 4", "Interludes", "Endgame", AUTO_PROGRESS]
SHEET = [("Life", "Life"), ("EnergyShield", "ES"), ("FireResist", "Fire res"), ("DPS", "Skill DPS")]
MATCH_OK = 95
UPDATE_EVERY_HOURS = 6
HOTKEY_PRESETS = ["Ctrl+C", "Alt+D", "Ctrl+D", "Ctrl+Shift+C", "F2", "F3", "F4"]

# Forged-metal scale: the better the result, the brighter the gold. No MMO rarity colours.
TIER_COLORS = {"Major upgrade": "#f2c35b", "Strong upgrade": "#d9a441", "Upgrade": "#bf8a43",
               "Small upgrade": "#a48a66", "Sidegrade": "#b9ae9b", "Skip": "#9a4a3f", "Uncertain": "#8fa3b3"}
METAL = ["#6e6457", "#a48a66", "#bf8a43", "#d9a441", "#f2c35b"]   # ash -> tarnished -> bronze -> gold -> bright gold
BG, PANEL, TEXT, MUTED, GOOD, BAD = "#0d0907", "#160f0b", "#d8cfc0", "#8f8374", "#5fd17a", "#ff6a5a"

user32 = ctypes.windll.user32 if os.name == "nt" else None



def mix(a, b, t):
    """Blend two #rrggbb colours: t=0 gives a, t=1 gives b."""
    ca = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(ca, cb))


def load_memory():
    try:
        with open(MEMORY_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"items": {}, "skills": []}


def save_memory(m):
    os.makedirs(SETTINGS_DIR, exist_ok=True)
    with open(MEMORY_PATH, "w", encoding="utf-8") as f:
        json.dump(m, f, indent=2)


def latest_pob_build():
    """The build most recently saved in Path of Building 2."""
    try:
        files = [os.path.join(POB2_BUILDS, f) for f in os.listdir(POB2_BUILDS) if f.lower().endswith(".xml")]
    except OSError:
        return None
    files = [f for f in files if not f.lower().endswith("(gearpath).xml")]
    return max(files, key=os.path.getmtime) if files else None


STARTUP_FILE = os.path.join(os.environ.get("APPDATA", HERE), "Microsoft", "Windows", "Start Menu",
                            "Programs", "Startup", "GearPath Exile.cmd")


def set_start_with_windows(on):
    """Add or remove a small launcher in your Windows Startup folder (starts minimized)."""
    if os.name != "nt":
        return
    try:
        if on:
            exe = sys.executable.replace("python.exe", "pythonw.exe")
            with open(STARTUP_FILE, "w", encoding="utf-8") as f:
                f.write(f'@echo off\r\ncd /d "{HERE}"\r\nstart "" "{exe}" "{os.path.join(HERE, "overlay.pyw")}" --minimized\r\n')
        elif os.path.exists(STARTUP_FILE):
            os.remove(STARTUP_FILE)
    except OSError:
        pass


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



def fmt_stat(key, v):
    """Show a stat the way the character sheet does."""
    if key == "EffectiveMovementSpeedMod":
        return f"{(v - 1) * 100:+.0f}%"
    if key == "Sustain":
        return f"{v:,.0f}/s" if v >= 10 else f"{v:.1f}/s"
    if key in gpx.POINT_KEYS or key in gpx.RES_KEYS:
        return f"{v:.0f}%"
    if key == "Speed":
        return f"{v:.2f}/s"
    if abs(v) >= 10000:
        return f"{v / 1000:.1f}k"
    return f"{v:,.0f}"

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
        self.baseline = first.get("baseline") or {}

    def _read(self):
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("Path of Building stopped: " + self.proc.stderr.read()[-800:])
            if line.startswith("{"):
                return json.loads(line)

    def request(self, payload):
        with self.lock:
            self.proc.stdin.write(json.dumps(payload) + "\n")
            self.proc.stdin.flush()
            r = self._read()
        if r.get("baseline"):
            self.baseline = r["baseline"]
        return r

    def configure(self, progress):
        """Apply campaign progress (quest rewards, resistance penalty, enemy level)."""
        with self.lock:
            self.proc.stdin.write(json.dumps({"progress": progress}) + "\n")
            self.proc.stdin.flush()
            r = self._read()
        if r.get("baseline"):
            self.baseline = r["baseline"]
        return self.baseline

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
        try:
            app_update.tidy_channel()
        except Exception:  # noqa: BLE001
            pass
        self.applied_progress = None
        self.game = None
        self.levelup_note = ""
        cl = gamelog.find_client_txt(self.s.get("client_txt"))
        if cl:
            self.game = gamelog.GameLog(cl)
            self.game.poll()
        self.apply(save=False, force_restart=True)
        self.wire_auto_apply()
        root.after(2000, self.watch_game)
        if "--minimized" in sys.argv:
            root.after(200, root.iconify)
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

        tk.Label(frm, text="Your progress", bg=BG, fg=TEXT).grid(row=7, column=0, sticky="w", pady=(6, 0))
        self.progress_var = tk.StringVar(value=self.s.get("progress") if self.s.get("progress") in PROGRESS else PROGRESS[0])
        ttk.Combobox(frm, textvariable=self.progress_var, values=PROGRESS, state="readonly", width=22).grid(row=7, column=1, sticky="w", pady=(6, 0))
        tk.Label(frm, text="Sets quest rewards, resistance penalty, enemy level", bg=BG, fg=MUTED).grid(row=7, column=2, sticky="w", padx=8, pady=(6, 0))
        tk.Label(frm, text="Character sheet\n(optional)", bg=BG, fg=TEXT, justify="left").grid(row=8, column=0, sticky="nw", pady=(6, 0))
        sheet_box = tk.Frame(frm, bg=BG)
        sheet_box.grid(row=8, column=1, columnspan=2, sticky="w", pady=4)
        sheet_row = tk.Frame(sheet_box, bg=BG)
        sheet_row.pack(anchor="w")
        self.stats_label = tk.Label(sheet_box, text="", bg=BG, fg=TEXT, justify="left", wraplength=560)
        self.stats_label.pack(anchor="w", pady=(4, 0))
        self.game_label = tk.Label(sheet_box, text="", bg=BG, fg=MUTED, justify="left", wraplength=560)
        self.game_label.pack(anchor="w", pady=(4, 0))
        self.sheet_vars = {}
        for key, label in SHEET:
            tk.Label(sheet_row, text=label, bg=BG, fg=MUTED).pack(side="left", padx=(0, 4))
            v = tk.StringVar(value=str((self.s.get("sheet") or {}).get(key, "")))
            tk.Entry(sheet_row, textvariable=v, width=7, bg=PANEL, fg=TEXT, insertbackground=TEXT).pack(side="left", padx=(0, 10))
            self.sheet_vars[key] = v

        # ---- Path of Building 2 link
        self.follow_var = tk.BooleanVar(value=self.s.get("follow_pob", False))
        ttk.Checkbutton(frm, text="Follow my latest Path of Building 2 save (import, save, and GearPath switches to it)",
                        variable=self.follow_var).grid(row=9, column=0, columnspan=3, sticky="w", pady=(8, 2))
        pob_box = tk.Frame(frm, bg=BG)
        pob_box.grid(row=10, column=0, columnspan=3, sticky="w", pady=(2, 6))
        pob_row = tk.Frame(pob_box, bg=BG)
        pob_row.pack(anchor="w")
        self.sync_btn = ttk.Button(pob_row, text="Sync character", command=self.sync_character)
        self.sync_btn.pack(side="left", padx=(0, 6))
        ttk.Button(pob_row, text="Remember my gear & skills", command=self.remember_build).pack(side="left")
        ttk.Button(pob_row, text="Forget", command=self.forget_memory).pack(side="left", padx=6)
        ttk.Button(pob_row, text="Send build to Path of Building", command=self.send_to_pob).pack(side="left")
        main_row = tk.Frame(pob_box, bg=BG)
        main_row.pack(anchor="w", pady=(6, 0))
        tk.Label(main_row, text="Main skill", bg=BG, fg=TEXT).pack(side="left", padx=(0, 8))
        self.main_skill_var = tk.StringVar(value=self.s.get("main_skill", ""))
        self.main_skill_box = ttk.Combobox(main_row, textvariable=self.main_skill_var, values=[], state="readonly", width=24)
        self.main_skill_box.pack(side="left")
        self.main_skill_box.bind("<<ComboboxSelected>>", self.on_main_skill)
        tk.Label(main_row, text="The skill your damage is judged by. Kept through every sync and import.", bg=BG, fg=MUTED).pack(side="left", padx=8)
        self.memory_label = tk.Label(pob_box, text="", bg=BG, fg=MUTED, justify="left", wraplength=640)
        self.memory_label.pack(anchor="w", pady=(4, 0))

        self.only_poe_var = tk.BooleanVar(value=self.s["only_poe"])
        ttk.Checkbutton(frm, text="Only when Path of Exile 2 is the active window", variable=self.only_poe_var).grid(row=11, column=0, columnspan=3, sticky="w", pady=(10, 4))

        self.installed_var = tk.BooleanVar(value=self.s["use_installed_pob"])
        ttk.Checkbutton(frm, text="Calculate with my installed Path of Building (off = bundled copy with PoE 2 1.0 items)",
                        variable=self.installed_var).grid(row=12, column=0, columnspan=3, sticky="w", pady=(0, 4))

        self.auto_update_var = tk.BooleanVar(value=self.s["auto_update"])
        ttk.Checkbutton(frm, text=f"Keep game data up to date automatically (checks on start and every {UPDATE_EVERY_HOURS} hours)",
                        variable=self.auto_update_var).grid(row=13, column=0, columnspan=3, sticky="w", pady=(0, 4))
        self.auto_reload_var = tk.BooleanVar(value=self.s["auto_reload"])
        ttk.Checkbutton(frm, text="Reload my build when the file changes (e.g. after you save in Path of Building)",
                        variable=self.auto_reload_var).grid(row=14, column=0, columnspan=3, sticky="w", pady=(0, 4))

        self.startup_var = tk.BooleanVar(value=self.s.get("start_with_windows", False))
        self.auto_app_var = tk.BooleanVar(value=self.s["auto_app_update"])
        ttk.Checkbutton(frm, text="Update GearPath Exile automatically (new versions install and the app restarts itself)",
                        variable=self.auto_app_var).grid(row=15, column=0, columnspan=3, sticky="w", pady=(0, 4))
        ttk.Checkbutton(frm, text="Start with Windows (minimized, ready when you play)",
                        variable=self.startup_var).grid(row=16, column=0, columnspan=2, sticky="w", pady=(0, 4))
        self.animate_var = tk.BooleanVar(value=self.s.get("animate", True))
        ttk.Checkbutton(frm, text="Animate the item card", variable=self.animate_var).grid(row=16, column=2, sticky="w", pady=(0, 4))

        ttk.Button(frm, text="Save and apply", command=self.apply).grid(row=17, column=0, sticky="w", pady=(12, 0))
        ttk.Button(frm, text="Test with sample item", command=self.test_sample).grid(row=17, column=1, sticky="w", pady=(12, 0))
        btns = tk.Frame(frm, bg=BG)
        btns.grid(row=17, column=2, sticky="w", pady=(12, 0))
        ttk.Button(btns, text="Check for data update", command=lambda: self.data_check(manual=True)).pack(side="left")
        ttk.Button(btns, text="Check for GearPath update", command=lambda: self.app_check(manual=True)).pack(side="left", padx=(6, 0))
        self.status = tk.Label(frm, text="", bg=BG, fg=MUTED, justify="left", wraplength=520)
        self.status.grid(row=18, column=0, columnspan=3, sticky="w", pady=(12, 0))
        self.app_label = tk.Label(frm, text=f"App: version {self.version['version']}", bg=BG, fg=MUTED, justify="left", wraplength=520)
        self.app_label.grid(row=20, column=0, columnspan=3, sticky="w", pady=(2, 0))
        self.match_label = tk.Label(frm, text="Build match: enter your character sheet numbers to check", bg=BG, fg=MUTED, justify="left", wraplength=560)
        self.match_label.grid(row=21, column=0, columnspan=3, sticky="w", pady=(2, 0))
        self.data_label = tk.Label(frm, text=self.data_summary(), bg=BG, fg=MUTED, justify="left", wraplength=520)
        self.data_label.grid(row=19, column=0, columnspan=3, sticky="w", pady=(4, 0))
        tk.Label(frm, text="Not affiliated with or endorsed by Grinding Gear Games.", bg=BG, fg="#5a5046").grid(row=22, column=0, columnspan=3, sticky="w", pady=(10, 0))

    def pick_build(self):
        # Start in Path of Building 2's own Builds folder, so a build saved there
        # is one click away (and then reloads automatically on every save).
        start = os.path.join(os.path.expanduser("~"), "Documents", "Path of Building (PoE2)", "Builds")
        if not os.path.isdir(start):
            start = os.path.join(HERE, "builds")
        p = filedialog.askopenfilename(title="Choose your build", initialdir=start,
                                       filetypes=[("Build code or XML", "*.txt *.xml"), ("All files", "*.*")])
        if p:
            self.build_var.set(p)

    def set_status(self, text, color=MUTED):
        self.status.config(text=text, fg=color)

    def apply(self, save=True, force_restart=False):
        hotkey = self.hotkey_var.get().strip() or "Ctrl+C"
        if not is_passive(hotkey):
            try:
                parse_hotkey(hotkey)
            except ValueError as e:
                self.set_status(f"Hotkey not recognised: {e}", BAD)
                return
        before = {k: self.s.get(k) for k in ("hotkey", "build", "use_installed_pob", "follow_pob", "progress")}
        new_sheet = {k: v.get().strip() for k, v in self.sheet_vars.items()}
        if new_sheet != (self.s.get("sheet") or {}) and any(new_sheet.values()):
            self.s["sheet_at"] = time.time()      # typed after the last sync: check against it
        self.s.update(hotkey=hotkey, build=self.build_var.get().strip(), only_poe=self.only_poe_var.get(),
                      use_installed_pob=self.installed_var.get(),
                      auto_update=self.auto_update_var.get(), auto_reload=self.auto_reload_var.get(),
                      focus=self.focus_var.get(), chase=[v.get() for v in self.chase_vars],
                      auto_app_update=self.auto_app_var.get(), progress=self.progress_var.get(),
                      sheet=new_sheet,
                      follow_pob=self.follow_var.get(), start_with_windows=self.startup_var.get(),
                      animate=self.animate_var.get())
        if save:
            save_settings(self.s)
        set_start_with_windows(self.s["start_with_windows"])
        # Hotkey (only re-registered when it changed)
        if force_restart or before["hotkey"] != hotkey or (self.hk is None and not is_passive(hotkey)):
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
        if self.s.get("follow_pob") and latest_pob_build():
            self.s["build"] = latest_pob_build()
            self.build_var.set(self.s["build"])
        if not self.s["build"]:
            self.set_status("Choose your build file to start.", MUTED)
            return
        # The calculator only restarts when the build itself changes.
        needs_restart = force_restart or not self.engine or any(
            before[k] != self.s.get(k) for k in ("build", "use_installed_pob", "follow_pob"))
        if needs_restart:
            if not self.engine_starting:
                self.start_engine()
        else:
            if before["progress"] != self.s.get("progress"):
                self.push_progress(force=True)
            self.update_match()
            self.set_status(self.ready_text(), GOOD)

    def wire_auto_apply(self):
        """Dropdowns and checkboxes apply on change; typed boxes when you leave them."""
        for v in [self.focus_var, self.progress_var, self.only_poe_var, self.installed_var, self.auto_update_var,
                  self.auto_reload_var, self.auto_app_var, self.follow_var, self.startup_var, self.animate_var] + self.chase_vars:
            v.trace_add("write", self.schedule_apply)
        self.hotkey_var.trace_add("write", lambda *_: self.schedule_apply() if self.hotkey_var.get() in HOTKEY_PRESETS else None)
        for w in self.root.winfo_children():
            self._bind_entries(w)

    def _bind_entries(self, w):
        if isinstance(w, (tk.Entry, ttk.Combobox)):
            w.bind("<FocusOut>", self.schedule_apply, add="+")
            w.bind("<Return>", self.schedule_apply, add="+")
        for c in w.winfo_children():
            self._bind_entries(c)

    def schedule_apply(self, *_):
        """Settings apply themselves a moment after you change them."""
        if getattr(self, "_apply_job", None):
            self.root.after_cancel(self._apply_job)
        self._apply_job = self.root.after(600, lambda: self.apply())

    def start_engine(self, note=None):
        pob = gpx.find_pob(self.s.get("pob"), self.s.get("use_installed_pob"))
        if not pob:
            self.set_status("Couldn't find Path of Building 2. Install or update it first.", BAD)
            return
        if self.s.get("follow_pob"):
            latest = latest_pob_build()
            if latest:
                self.s["build"] = latest
                self.build_var.set(latest)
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
                payload = {"memory": self.memory_payload()}
                # First run: take the main skill as saved in the build file (before memory
                # fills anything in). After that, your pick is kept through every import.
                if not self.s.get("main_skill") and eng.baseline.get("mainSkill"):
                    self.s["main_skill"] = eng.baseline["mainSkill"]
                    save_settings(self.s)
                if self.s.get("main_skill"):
                    payload["mainSkill"] = self.s["main_skill"]
                prog = self.current_progress_for_boot(eng)
                if prog:
                    payload["progress"] = prog
                r = eng.request(payload)
                self.applied_progress = prog
                self.filled = r.get("filled") or []
                self.auto_remember(eng)
                self.q.put(("engine", eng))
            except Exception as e:  # noqa: BLE001
                self.q.put(("error", f"Path of Building failed to start: {e}"))
            self.engine_starting = False

        threading.Thread(target=boot, daemon=True).start()

    # ------------------------------------------------------------ Path of Building 2 link
    def memory_payload(self):
        """Remembered gear and skills, to fill gaps in the loaded build. An item you
        marked "I'm wearing this" after the build was last saved replaces that slot."""
        m = load_memory()
        build_time = self.file_mtime(self.s.get("build") or "") or 0
        items = {}
        for slot, e in (m.get("items") or {}).items():
            if isinstance(e, str):
                e = {"raw": e}
            items[slot] = {"raw": e.get("raw"), "force": bool(e.get("worn")) and e.get("at", 0) > build_time}
        return {"items": items, "skills": m.get("skills") or []}

    def update_main_skill(self):
        """Fill the Main skill list from the build. The first time, take the build's own
        main skill; after that your pick is kept (an import resets Path of Building's)."""
        b = self.engine.baseline if self.engine else {}
        names = list(dict.fromkeys(b.get("skills") or []))
        self.main_skill_box.config(values=names)
        if not self.s.get("main_skill") and b.get("mainSkill"):
            self.s["main_skill"] = b["mainSkill"]
            save_settings(self.s)
        self.main_skill_var.set(self.s.get("main_skill", ""))

    def on_main_skill(self, *_):
        name = self.main_skill_var.get()
        if not name or name == self.s.get("main_skill"):
            return
        self.s["main_skill"] = name
        save_settings(self.s)
        if self.engine:
            r = self.engine.request({"mainSkill": name})
            if r.get("mainSet"):
                self.set_status(f"Main skill: {name}. {self.ready_text()}", GOOD)
                self.update_match()
            else:
                self.set_status(f"{name} isn't in this build.", BAD)

    def sync_character(self):
        """Press Path of Building's own import buttons, then reload (see pob_sync.py)."""
        build = self.s.get("build") or ""
        if not build.lower().endswith(".xml"):
            self.set_status("Sync needs your build to be a Path of Building save (.xml). Turn on "
                            "'Follow my latest Path of Building 2 save' or browse to it.", BAD)
            return
        self.sync_btn.state(["disabled"])
        self.set_status("Syncing: Path of Building will come to the front for about 15 seconds. "
                        "Don't touch the mouse or keyboard until it's done.")

        def run():
            try:
                msg = pob_sync.sync(build, log=lambda m: self.q.put(("status", "Syncing: " + m)))
                self.q.put(("synced", msg))
            except pob_sync.SyncError as e:
                self.q.put(("sync_failed", str(e)))
            except Exception as e:  # noqa: BLE001
                self.q.put(("sync_failed", f"Sync failed: {e}"))

        self.root.after(400, lambda: threading.Thread(target=run, daemon=True).start())

    def update_memory_label(self):
        m = load_memory()
        n_items, n_skills = len(m.get("items") or {}), len(m.get("skills") or [])
        txt = f"Remembered: {n_items} items, {n_skills} skill setups." if (n_items or n_skills) else \
            "Nothing remembered yet. Click 'Remember my gear & skills' once your build is right."
        filled = getattr(self, "filled", [])
        if filled:
            txt += "  Filled in this build: " + ", ".join(filled)
        self.memory_label.config(text=txt)

    def remember_build(self):
        if not self.engine:
            self.set_status("Load your build first.", BAD)
            return
        r = self.engine.request({"snapshot": True})
        mem = r.get("memory") or {}
        save_memory({"items": {k: {"raw": v, "at": time.time()} for k, v in (mem.get("items") or {}).items()},
                     "skills": mem.get("skills") or []})
        self.filled = []
        self.update_memory_label()
        self.set_status("Remembered your gear and skill setups. They fill any gaps in builds you import later.", GOOD)

    def forget_memory(self):
        save_memory({"items": {}, "skills": []})
        self.filled = []
        self.update_memory_label()
        self.set_status("Forgot remembered gear and skills.", MUTED)

    def send_to_pob(self):
        if not self.engine:
            self.set_status("Load your build first.", BAD)
            return
        os.makedirs(POB2_BUILDS, exist_ok=True)
        name = os.path.splitext(os.path.basename(self.s.get("build") or "Build"))[0].replace(" (GearPath)", "")
        path = os.path.join(POB2_BUILDS, f"{name} (GearPath).xml")
        r = self.engine.request({"saveTo": path})
        if r.get("ok"):
            self.set_status(f"Saved to Path of Building as '{name} (GearPath)'. Open it from Path of Building's build list.", GOOD)
        else:
            self.set_status(f"Couldn't save to Path of Building: {r.get('error')}", BAD)

    def wear_item(self, slot, raw):
        """'I'm wearing this': remember the item for its slot and use it right away."""
        m = load_memory()
        m.setdefault("items", {})[slot] = {"raw": raw, "at": time.time(), "worn": True}
        save_memory(m)
        if self.engine:
            self.engine.request({"memory": {"items": {slot: {"raw": raw, "force": True}}}})
            self.update_match()
        self.close_card()
        self.set_status(f"Got it: you're wearing that in {slot}. Cards now compare against it.", GOOD)
        self.update_memory_label()

    def progress_act(self):
        prog = self.current_progress()
        return prog.get("act") if prog else None

    def current_progress(self):
        """The progress to apply: from the game log (Auto) or the one you picked."""
        p = self.s.get("progress")
        if p == AUTO_PROGRESS:
            if not self.game:
                return None
            level = (self.engine.baseline or {}).get("level") if self.engine else None
            prog = self.game.progress_for(level)
            return {"act": prog["act"], "enemyLevel": prog["enemyLevel"]} if prog else None
        if p in PROGRESS and p != PROGRESS[0]:
            return {"act": PROGRESS.index(p)}
        return None

    def current_progress_for_boot(self, eng):
        p = self.s.get("progress")
        if p == AUTO_PROGRESS:
            if not self.game:
                return None
            prog = self.game.progress_for((eng.baseline or {}).get("level"))
            return {"act": prog["act"], "enemyLevel": prog["enemyLevel"]} if prog else None
        if p in PROGRESS and p != PROGRESS[0]:
            return {"act": PROGRESS.index(p)}
        return None

    def auto_remember(self, eng):
        """Keep the gear/skill memory current: whatever the build now has (after gap
        filling) is remembered, so the next import's gaps can be filled."""
        try:
            mem = eng.request({"snapshot": True}).get("memory") or {}
            old = load_memory()
            items = {}
            for slot, raw in (mem.get("items") or {}).items():
                prev = (old.get("items") or {}).get(slot)
                if isinstance(prev, dict) and prev.get("raw") == raw:
                    items[slot] = prev
                else:
                    items[slot] = {"raw": raw, "at": time.time()}
            if items or mem.get("skills"):
                save_memory({"items": items, "skills": mem.get("skills") or old.get("skills") or []})
        except Exception:  # noqa: BLE001
            pass

    def push_progress(self, force=False):
        """Send the current progress to the calculator if it changed (no restart)."""
        prog = self.current_progress()
        if not self.engine or not prog or (prog == self.applied_progress and not force):
            return
        self.engine.request({"progress": prog})
        self.applied_progress = prog
        self.update_match()

    def watch_game(self):
        """Follow the game's log: zone, monster level and level-ups."""
        try:
            if self.game and self.game.poll():
                if self.s.get("progress") == AUTO_PROGRESS:
                    self.push_progress()
                self.check_levelup()
            self.update_game_label()
        finally:
            self.root.after(2000, self.watch_game)

    def check_levelup(self):
        if not self.game or not self.engine:
            return
        lu = self.game.last_levelup
        build_level = (self.engine.baseline or {}).get("level")
        if lu and build_level and 0 < lu[2] - build_level <= 5:
            self.levelup_note = (f"{lu[0]} is level {lu[2]} but your build is level {build_level}: "
                                 "import your character in Path of Building and save. GearPath picks it up.")
        else:
            self.levelup_note = ""

    def update_game_label(self):
        if not hasattr(self, "game_label"):
            return
        if not self.game:
            self.game_label.config(text="Game log: not found (progress can't be automatic; pick your act instead).", fg=MUTED)
            return
        prog = self.current_progress() if self.s.get("progress") == AUTO_PROGRESS else None
        names = {1: "Act 1", 2: "Act 2", 3: "Act 3", 4: "Act 4", 5: "Interludes", 6: "Endgame"}
        if prog:
            txt = f"Game: {names.get(prog['act'], '?')}"
            if prog.get("enemyLevel"):
                txt += f" · monsters level {prog['enemyLevel']}"
            if self.game.fight_area:
                txt += f" ({self.game.fight_area})"
        elif self.s.get("progress") == AUTO_PROGRESS:
            txt = "Game: waiting for you to enter a zone that fits your build's level…"
        else:
            txt = "Game log found. Pick 'Auto (from the game)' under Your progress to use it."
        if self.levelup_note:
            self.game_label.config(text=txt + "\n" + self.levelup_note, fg="#e0b050")
        else:
            self.game_label.config(text=txt, fg=MUTED)

    def build_match(self):
        """Compare the build with the numbers typed from the in-game character sheet."""
        if not self.engine:
            return None, []
        base, parts, scores = self.engine.baseline or {}, [], []
        for key, label in SHEET:
            raw = str((self.s.get("sheet") or {}).get(key, "")).replace("%", "").replace(",", "").strip()
            if not raw:
                continue
            try:
                game = float(raw)
            except ValueError:
                continue
            mine = float(base.get(key) or 0)
            if key.endswith("Resist"):
                acc = 1 - min(1, abs(mine - game) / 75)
            else:
                acc = 1 - min(1, abs(mine - game) / max(abs(game), 1))
            scores.append(acc)
            parts.append(f"{label} {mine:.0f}/{game:.0f}")
        if not scores:
            return None, []
        return round(100 * sum(scores) / len(scores)), parts

    def update_stats(self):
        """What GearPath is working from: your synced build, calculated by Path of Building
        at your current progress. Read-only; nothing to type."""
        b = self.engine.baseline if self.engine else {}
        if not b or not hasattr(self, "stats_label"):
            return
        res = "  ".join(f"{n} {b.get(k, 0):.0f}%" for n, k in (("Fire", "FireResist"), ("Cold", "ColdResist"),
                                                               ("Lightning", "LightningResist"), ("Chaos", "ChaosResist")))
        skill = b.get("mainSkill") or "Main skill"
        self.stats_label.config(text=f"From your build: Life {b.get('Life', 0):,.0f} · ES {b.get('EnergyShield', 0):,.0f} · "
                                     f"Spirit {b.get('Spirit', 0):.0f} · {skill} DPS {b.get('DPS', 0):,.0f}\n"
                                     f"Resistances: {res}")

    def update_match(self):
        self.update_stats()
        pct, parts = self.build_match()
        if pct is None:
            if self.s.get("synced_at"):
                when = time.strftime("%b %d, %I:%M %p", time.localtime(self.s["synced_at"]))
                self.match_label.config(text=f"Build synced from your character ({when}): nothing to type. "
                                             "Optional: type numbers from your character sheet to double-check.", fg=GOOD)
            else:
                self.match_label.config(text="Build match: press Sync character, or type Life, ES, Fire res and skill DPS "
                                             "from your character sheet to check", fg=MUTED)
            return
        col = GOOD if pct >= MATCH_OK else "#e0b050" if pct >= 85 else BAD
        hint = "" if pct >= MATCH_OK else "  (update your build or progress)"
        self.match_label.config(text=f"Build match: {pct}%  ·  " + "  ·  ".join(parts) + "  (yours/game)" + hint, fg=col)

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
                    self.update_main_skill()
                    self.set_status(self.ready_text(), GOOD)
                    self.update_match()
                    self.update_memory_label()
                    self.check_levelup()
                    self.update_game_label()
                elif msg[0] == "error":
                    self.set_status(msg[1], BAD)
                elif msg[0] == "synced":
                    self.sync_btn.state(["!disabled"])
                    # The build now comes straight from your character, so numbers typed from
                    # the character sheet before the sync are out of date: clear them.
                    self.s["synced_at"] = time.time()
                    self.s["sheet"] = {k: "" for k, _ in SHEET}
                    for v in self.sheet_vars.values():
                        v.set("")
                    save_settings(self.s)
                    self.set_status(msg[1] + " Reloading your build…", GOOD)
                    if not self.engine_starting:
                        self.start_engine(note=msg[1] + " Reloading your build…")
                elif msg[0] == "sync_failed":
                    self.sync_btn.state(["!disabled"])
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
        self.last_item_text = text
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
                latest = latest_pob_build() if self.s.get("follow_pob") else None
                if latest and os.path.normcase(latest) != os.path.normcase(self.s["build"]):
                    self.start_engine(note=f"Following Path of Building: loading {os.path.basename(latest)}…")
                elif m and self.build_mtime and m != self.build_mtime:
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

    def app_check(self, manual=False):
        if self.app_updating:
            if manual:
                self.q.put(("app", "App: already checking…"))
            return
        if not self.version.get("repo"):
            self.q.put(("app", f"App: version {self.version['version']} (update channel not set up yet)"))
            return
        self.app_updating = True
        if manual:
            self.q.put(("app", "App: checking GitHub for a new version…"))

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
        self.last_item_text = None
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

    def place_card(self, c, accent=None):
        c.update_idletasks()
        x, y = self.root.winfo_pointerx() + 24, self.root.winfo_pointery() - 20
        sw, sh = c.winfo_screenwidth(), c.winfo_screenheight()
        x = min(x, sw - c.winfo_width() - 10)
        y = max(10, min(y, sh - c.winfo_height() - 10))
        if self.s.get("animate", True) and accent:
            self.animate_in(c, x, y, accent)
        else:
            c.geometry(f"+{x}+{y}")
        c.after(int(self.s.get("card_seconds", 10) * 1000), self.close_card)

    def animate_in(self, c, x, y, accent):
        """Reveal: the card fades in while rising 10 px, and its border flares hot
        then cools to the result's colour, like metal pulled from a forge.
        A major upgrade keeps a slow glow while it's open."""
        steps, rise = 9, 10
        flare = mix(accent, "#fff4d6", 0.75)

        def frame(i):
            if self.card is not c:
                return
            t = i / steps
            ease = 1 - (1 - t) ** 3
            try:
                c.attributes("-alpha", min(0.97, ease))
            except tk.TclError:
                pass
            c.geometry(f"+{x}+{int(y + rise * (1 - ease))}")
            c.configure(bg=mix(flare, accent, ease))
            if i < steps:
                c.after(18, frame, i + 1)
            elif accent == TIER_COLORS["Major upgrade"]:
                c.after(400, breathe, 0)

        def breathe(k):
            if self.card is not c:
                return
            wave = (1 - math.cos(k / 40 * 2 * math.pi)) / 2      # 0..1 over ~2.4 s
            c.configure(bg=mix(accent, "#fff0c8", 0.45 * wave))
            c.after(60, breathe, (k + 1) % 40)

        try:
            c.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        c.geometry(f"+{x}+{y + rise}")
        frame(1)

    def show_message(self, text):
        c, inner = self.new_card("#6b5236")
        tk.Label(inner, text=text, bg=PANEL, fg=TEXT, font=("Segoe UI", 10)).pack()
        self.place_card(c)

    @staticmethod
    def power_color(p):
        return METAL[4] if p >= 70 else METAL[3] if p >= 50 else METAL[2] if p >= 30 else METAL[1] if p >= 15 else METAL[0]

    @staticmethod
    def tier_tag_color(m):
        if m.get("unknown"):
            return MUTED
        frac = (m["tiers"] - m["tier"]) / max(m["tiers"] - 1, 1)
        return METAL[4] if frac >= 0.85 else METAL[3] if frac >= 0.6 else METAL[2] if frac >= 0.35 else MUTED

    def card_lines(self, inner, r, res, ip):
        """The new item's real lines next to the one you wear, like two tooltips."""
        eq = res.get("equipped")
        unsupported = set((r.get("lines") or {}).get("unsupported") or []) | set((eq or {}).get("unsupported") or [])
        tiers = {m["line"]: m for m in (ip or {}).get("mods", [])} if ip and not ip.get("unique") else {}
        tk.Label(inner, text=f"VS {(eq['name'] if eq else 'EMPTY SLOT').upper()}", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 7, "bold")).pack(anchor="w", pady=(8, 2))
        box = tk.Frame(inner, bg=PANEL)
        box.pack(fill="x")
        box.columnconfigure(2, weight=1)
        glyph = {"up": ("\u25b2", GOOD), "down": ("\u25bc", BAD), "same": ("\u2022", MUTED),
                 "new": ("+", GOOD), "lost": ("\u2212", BAD)}
        for i, row in enumerate(gpx.compare_lines(r.get("lines"), eq)):
            g, gc = glyph[row["mark"]]
            tk.Label(box, text=g, bg=PANEL, fg=gc, font=("Segoe UI", 9, "bold"), width=2).grid(row=i, column=0, sticky="w")
            m = tiers.get(row["label"])
            tag = ("\u2013" if m.get("unknown") else f"T{m['tier']}") if m else ""
            nocalc = row["label"] in unsupported
            if nocalc:
                tag = "?"
            tk.Label(box, text=tag, bg=PANEL, fg=TIER_COLORS["Uncertain"] if nocalc else self.tier_tag_color(m) if m else MUTED, font=("Segoe UI", 8, "bold"),
                     width=3, anchor="w").grid(row=i, column=1, sticky="w")
            lost = row["mark"] == "lost"
            if row.get("prop"):
                text = f"{row['label']}  {row['was'] if lost else row['now']}"
            else:
                text = row["was"] if lost else row["now"]
            tk.Label(box, text=text, bg=PANEL, fg=MUTED if lost else TEXT, font=("Segoe UI", 9, "overstrike" if lost else "normal"),
                     anchor="w", justify="left", wraplength=290).grid(row=i, column=2, sticky="w")
            if lost:
                right, rc = "lost", BAD
            elif row["mark"] == "new":
                right, rc = "new", GOOD
            elif row["was"] and row["mark"] != "same":
                right, rc = f"was {row['was']}", MUTED
            else:
                right, rc = "", MUTED
            tk.Label(box, text=right, bg=PANEL, fg=rc, font=("Segoe UI", 8), anchor="e").grid(row=i, column=3, sticky="e", padx=(8, 0))
        if unsupported:
            n = len(unsupported)
            tk.Label(inner, text=f"? Path of Building can't calculate {'this line' if n == 1 else f'these {n} lines'} yet: "
                     "the totals below leave it out, so judge it yourself.", bg=PANEL, fg=TIER_COLORS["Uncertain"],
                     font=("Segoe UI", 8), wraplength=380, justify="left").pack(anchor="w", pady=(4, 0))

    def show_card(self, r):
        sc = gpx.score(r, {"focus": self.s.get("focus"), "chase": self.s.get("chase")})
        tier, verdict, res, d = sc["tier"], sc["verdict"], sc["res"], sc["delta"]
        color = TIER_COLORS.get(tier, TEXT)
        c, inner = self.new_card(color)
        head = tk.Frame(inner, bg=PANEL)
        head.pack(fill="x")
        tk.Label(head, text=tier.upper(), bg=PANEL, fg=color, font=("Segoe UI", 9, "bold")).pack(side="left", anchor="n")
        ip = sc.get("itemPower")
        if ip and not ip.get("unique"):
            pw = tk.Frame(head, bg=PANEL)
            pw.pack(side="right")
            tk.Label(pw, text=str(ip["power"]), bg=PANEL, fg=self.power_color(ip["power"]), font=("Georgia", 20, "bold")).pack(anchor="e")
            tk.Label(pw, text="ITEM POWER", bg=PANEL, fg=MUTED, font=("Segoe UI", 7, "bold")).pack(anchor="e")
        if sc.get("keep"):
            tk.Label(inner, text=f"KEEP · {sc['keep']}", bg="#1c242a", fg="#8fa3b3", font=("Segoe UI", 8, "bold"), padx=6, pady=2).pack(anchor="w", pady=(4, 0))
        tk.Label(inner, text=r["item"]["name"], bg=PANEL, fg=color, font=("Georgia", 14)).pack(pady=(6, 0))
        sub = f"{res['slot']}"
        if ip and ip.get("itemLevel"):
            sub += f" · ilvl {ip['itemLevel']}"
        tk.Label(inner, text=sub, bg=PANEL, fg=MUTED, font=("Segoe UI", 9)).pack()
        self.card_lines(inner, r, res, ip)
        if ip and not ip.get("unique"):
            tk.Label(inner, text=f"Item Power {ip['power']} · for its level {ip['forLevel']}", bg=PANEL, fg=MUTED, font=("Segoe UI", 8)).pack(anchor="e", pady=(2, 0))
        tk.Frame(inner, bg="#6b5236", height=1, width=260).pack(pady=8)
        rows = [("Damage", "FullDPS"), ("Toughness", "TotalEHP"), ("Sustain", "Sustain")]
        # Stats the player chose to chase (resistances are listed below).
        for k in sc["chased"]:
            if k not in gpx.RES_KEYS and k not in ("Life", "EnergyShield") and k not in gpx.CORE:
                rows.append((sc["labels"].get(k, k), k))
        tk.Label(inner, text="ON YOUR CHARACTER", bg=PANEL, fg=MUTED, font=("Segoe UI", 7, "bold")).pack(anchor="w")
        grid = tk.Frame(inner, bg=PANEL)
        grid.pack(fill="x")
        grid.columnconfigure(1, weight=1)
        for i, (label, key) in enumerate(rows):
            v = d[key]
            col = GOOD if v > 0.05 else BAD if v < -0.05 else MUTED
            tk.Label(grid, text=label, bg=PANEL, fg=MUTED, font=("Segoe UI", 9), anchor="w").grid(row=i, column=0, sticky="w")
            b0, a0 = r["before"].get(key, 0), res["after"].get(key, 0)
            tk.Label(grid, text=f"{fmt_stat(key, b0)} \u2192 {fmt_stat(key, a0)}", bg=PANEL, fg=TEXT,
                     font=("Segoe UI", 9), anchor="e").grid(row=i, column=1, sticky="e", padx=(0, 8))
            tk.Label(grid, text=f"{v:+.1f}%", bg=PANEL, fg=col, font=("Segoe UI", 9, "bold"), width=7, anchor="e").grid(row=i, column=2)
        before, after = r["before"], res["after"]
        rs = sc.get("res_score", 0)
        moved = [k for k in gpx.RES_KEYS if round(d.get(k, 0)) != 0]
        if moved:
            i = len(rows)
            pts = sum(d[k] for k in moved)
            col = GOOD if rs > 0.05 else BAD if rs < -0.05 else MUTED
            tk.Label(grid, text="Resistances", bg=PANEL, fg=MUTED, font=("Segoe UI", 9), anchor="w").grid(row=i, column=0, sticky="w")
            tk.Label(grid, text=f"{pts:+.0f} points toward cap", bg=PANEL, fg=TEXT, font=("Segoe UI", 9),
                     anchor="e").grid(row=i, column=1, sticky="e", padx=(0, 8))
            tk.Label(grid, text=f"{rs:+.1f}%", bg=PANEL, fg=col, font=("Segoe UI", 9, "bold"), width=7, anchor="e").grid(row=i, column=2)
        pool = [f"{lbl} {fmt_stat(k, before[k])} \u2192 {fmt_stat(k, after[k])}"
                for lbl, k in (("Life", "Life"), ("ES", "EnergyShield")) if round(after[k]) != round(before[k])]
        if pool:
            tk.Label(inner, text="  ·  ".join(pool), bg=PANEL, fg=MUTED, font=("Segoe UI", 9)).pack(pady=(4, 0))
        res_changes = [f"{sc['labels'][k]} {before[k]:.0f} \u2192 {after[k]:.0f}%" for k in gpx.RES_KEYS if after[k] != before[k]]
        if res_changes:
            tk.Label(inner, text="  ".join(res_changes), bg=PANEL, fg=TEXT, font=("Segoe UI", 9)).pack(pady=(6, 0))
        if sc["drop"]:
            tk.Label(inner, text="Drops " + ", ".join(sc["drop"]) + " below cap", bg=PANEL, fg=BAD, font=("Segoe UI", 9, "bold")).pack(pady=(4, 0))
        pct, _ = self.build_match()
        if pct is not None and pct < MATCH_OK:
            tk.Label(inner, text=f"Build match {pct}%: these numbers may be off (see Settings)", bg=PANEL, fg="#e0b050", font=("Segoe UI", 8, "bold")).pack(pady=(6, 0))
        raw = getattr(self, "last_item_text", None)
        if raw:
            wear = tk.Label(inner, text="I'm wearing this", bg="#2a1d14", fg="#f0d9a8", font=("Segoe UI", 8, "bold"), padx=8, pady=3, cursor="hand2")
            wear.pack(pady=(8, 0))
            wear.bind("<Button-1>", lambda e, slot=res["slot"], t=raw: (self.wear_item(slot, t), "break")[1])
        tk.Label(inner, text=f"Focus: {self.s.get('focus', 'Balanced')}  ·  Click or Esc to close", bg=PANEL, fg="#5a5046", font=("Segoe UI", 8)).pack(pady=(8, 0))
        self.place_card(c, color)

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
