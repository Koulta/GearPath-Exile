"""One-click character sync, done by Path of Building itself.

GearPath Exile can't read your character from GGG: new apps can't register for
GGG's API right now, and borrowing another app's registration isn't allowed. So
this presses Path of Building's own import buttons for you, exactly as you would:

    Ctrl+I (Import/Export Build tab) -> Passive Tree and Jewels -> Enter (confirm)
    -> Items and Skills -> Save button

Path of Building downloads the character under its own registration. GearPath never
talks to GGG and never sends anything to the game: before every single input it checks
that Path of Building is the window in front, and stops if it isn't.

Button positions come from Path of Building's layout code (ImportTab.lua): the import
tab always starts at (312, 32), whatever the window size, in its own UI units, scaled
by its UI scale (Windows DPI, or its "UI scaling override"). Before clicking, GearPath
looks at Path of Building's window to check the button's outline is really there.
"""
import ctypes
import ctypes.wintypes as wt
import os
import re
import subprocess
import time

POB_TITLE = "Path of Building (PoE2)"
POB_DOCS = os.path.join(os.path.expanduser("~"), "Documents", "Path of Building (PoE2)")
POB_EXE = os.path.join(os.environ.get("APPDATA", ""), "Path of Building Community (PoE2)", "Path of Building-PoE2.exe")

# Path of Building UI units (see module docstring).
#   Import tab view starts at (312, 32); "Character Import" section at +(10, 18);
#   "Import:" label at section +(6, 40) +16 +24 +18 +16 -> y 164, 16 high;
#   "Passive Tree and Jewels" (170 x 20) sits 8 to the right of the "Import:" label;
#   "Items and Skills" (110 x 20) is 36 below it, same left edge.
IMPORT_LABEL_W = 46            # width of "Import:" at 16 px (about 44-48)
TREE_LEFT = 328 + IMPORT_LABEL_W + 8
TREE_BTN = (TREE_LEFT + 85, 172)
ITEMS_BTN = (TREE_LEFT + 55, 208)
# Outline of the "Passive Tree and Jewels" button (left x, top y, width): its top edge
# is drawn in grey; the passive tree behind it is mostly near-black.
TREE_TOP = (TREE_LEFT, 162, 170)
# Top bar: "<< Back" (60 wide) at x 4, then "Save" (50 x 20) 8 to its right, y 4.
# Clicked rather than Ctrl+S: after Ctrl+I Path of Building's build-code box has the
# keyboard, and it swallows Ctrl+S.
SAVE_BTN = (4 + 60 + 8 + 25, 14)

user32 = ctypes.windll.user32 if os.name == "nt" else None
VK_RETURN, VK_CONTROL, VK_S, VK_I = 0x0D, 0x11, 0x53, 0x49
MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0002, 0x0004
SW_RESTORE = 9


class SyncError(Exception):
    pass


def _windows():
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, buf, n + 1)
                found.append((hwnd, buf.value))
        return True

    user32.EnumWindows(cb, 0)
    return found


def find_pob_window():
    for hwnd, title in _windows():
        if title.endswith(POB_TITLE):
            return hwnd, title
    return None, None


def ui_scale(hwnd):
    """Path of Building's UI scale: its override if set, else the window's DPI."""
    try:
        with open(os.path.join(POB_DOCS, "Settings.xml"), encoding="utf-8", errors="ignore") as f:
            m = re.search(r'dpiScaleOverridePercent="(\d+)"', f.read())
        if m and int(m.group(1)) > 0:
            return int(m.group(1)) / 100
    except OSError:
        pass
    try:
        return user32.GetDpiForWindow(hwnd) / 96 or 1.0
    except (AttributeError, OSError):
        return 1.0


def _in_front(hwnd):
    return user32.GetForegroundWindow() == hwnd


def _bring_front(hwnd):
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    user32.SetForegroundWindow(hwnd)
    for _ in range(20):
        if _in_front(hwnd):
            return True
        time.sleep(0.05)
    return False


def _guard(hwnd):
    if not _in_front(hwnd):
        raise SyncError("Stopped: Path of Building is no longer the window in front, "
                        "so nothing else was clicked. Press Sync again.")


def _click(hwnd, scale, pos):
    _guard(hwnd)
    pt = wt.POINT(int(pos[0] * scale), int(pos[1] * scale))
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    user32.SetCursorPos(pt.x, pt.y)
    time.sleep(0.05)
    _guard(hwnd)
    user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)


def _screen(hwnd, scale, x, y):
    pt = wt.POINT(int(x * scale), int(y * scale))
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    return pt.x, pt.y


def _button_visible(hwnd, scale):
    """Look at Path of Building's own window (never the game) for the grey top edge
    of the Passive Tree and Jewels button."""
    gdi32 = ctypes.windll.gdi32
    gdi32.GetPixel.restype = wt.DWORD
    dc = user32.GetDC(None)
    try:
        left, top, width = TREE_TOP
        hits = total = 0
        for dx in range(10, width - 10, 8):
            best = 0
            for dy in (0, 1):                     # 1 px tolerance for rounding
                x, y = _screen(hwnd, scale, left + dx, top + dy)
                c = gdi32.GetPixel(dc, x, y)
                if c == 0xFFFFFFFF:
                    continue
                r, g, b = c & 0xFF, (c >> 8) & 0xFF, (c >> 16) & 0xFF
                best = max(best, (r + g + b) / 3)
            total += 1
            hits += best >= 70
        return total and hits / total >= 0.8
    finally:
        user32.ReleaseDC(None, dc)


def _key(hwnd, vk, ctrl=False):
    _guard(hwnd)
    if ctrl:
        user32.keybd_event(VK_CONTROL, 0, 0, 0)
    user32.keybd_event(vk, 0, 0, 0)
    user32.keybd_event(vk, 0, 2, 0)
    if ctrl:
        user32.keybd_event(VK_CONTROL, 0, 2, 0)


def _mtime(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return None


def sync(build_path, log=print):
    """Run the import in Path of Building and save. Returns a short success message,
    or raises SyncError with what to do."""
    if os.name != "nt":
        raise SyncError("Sync works on Windows only.")
    hwnd, title = find_pob_window()
    if not hwnd:
        if os.path.isfile(POB_EXE):
            subprocess.Popen([POB_EXE], cwd=os.path.dirname(POB_EXE))
            raise SyncError("Opened Path of Building. Open your build in it, then press Sync again.")
        raise SyncError("Path of Building 2 isn't running. Open it with your build, then press Sync again.")
    build_name = os.path.splitext(os.path.basename(build_path or ""))[0]
    if title.strip() == POB_TITLE:
        raise SyncError("Open your build in Path of Building first, then press Sync again.")
    if build_name and not title.startswith(build_name):
        raise SyncError(f"Path of Building has a different build open ({title.split(' - ')[0]}). "
                        f"Open {build_name} in it, then press Sync again.")

    before = _mtime(build_path)
    prev = user32.GetForegroundWindow()
    cursor = wt.POINT()
    user32.GetCursorPos(ctypes.byref(cursor))
    if not _bring_front(hwnd):
        raise SyncError("Windows didn't let GearPath bring Path of Building to the front. "
                        "Click Path of Building once, then press Sync again.")
    scale = ui_scale(hwnd)
    try:
        log("Opening Import/Export Build…")
        _key(hwnd, VK_I, ctrl=True)         # Path of Building's own shortcut for the tab
        time.sleep(2.5)                     # the character list loads when the tab opens
        _guard(hwnd)
        if not _button_visible(hwnd, scale):
            raise SyncError("Couldn't find Path of Building's import buttons, so nothing was clicked. "
                            "Open its Import/Export Build tab once and check you're signed in, then "
                            "press Sync again.")
        log("Importing passive tree…")
        _click(hwnd, scale, TREE_BTN)
        time.sleep(0.6)
        _key(hwnd, VK_RETURN)               # "overwrite your current tree?" -> Import
        time.sleep(4.0)
        log("Importing items and skills…")
        _click(hwnd, scale, ITEMS_BTN)
        time.sleep(5.0)
        log("Saving…")
        _click(hwnd, scale, SAVE_BTN)
        time.sleep(1.5)
    finally:
        user32.SetCursorPos(cursor.x, cursor.y)
        if prev and prev != hwnd:
            user32.SetForegroundWindow(prev)
    if _mtime(build_path) == before:
        raise SyncError("Path of Building didn't save a new import. Its Import/Export tab shows why: "
                        "usually GGG's servers answered 'Response code: 500' (unequip Skewer in game, "
                        "change area, and try again), or you need to sign in there.")
    return "Character synced from Path of Building."
