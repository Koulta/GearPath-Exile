"""GearPath Exile - read Path of Exile 2's own log file (Client.txt).

The game writes a plain-text log as you play. GearPath reads only two kinds of line:

    ... Generating level 18 area "G2_10_2" with seed ...          (zone + monster level)
    ... : KoultaKnight (Duelist) is now level 19                   (character level-ups)

Nothing else is read or kept (chat in the log is ignored). This is passive reading
of a log file on disk: no game memory, no game files changed, no input sent.

From those lines it works out where you are in the campaign:
    G1_..G4_  -> Act 1-4      P1_..P3_ -> Interludes      Map*/G_Endgame_Town -> Endgame
Towns and hideouts are skipped for the monster level (their level isn't the fight).
"""
import os
import re
import string

AREA_RE = re.compile(r'Generating level (\d+) area "([^"]+)"')
LEVEL_RE = re.compile(r": (\S+) \(([^)]+)\) is now level (\d+)")
TAIL_BYTES = 4 * 1024 * 1024   # on start, look back this far in the log


def act_for_area(area_id):
    """1-4 = Act 1-4, 5 = Interludes, 6 = Endgame, None = unknown (hideouts etc.)."""
    m = re.match(r"G(\d)_", area_id)
    if m and 1 <= int(m.group(1)) <= 4:
        return int(m.group(1))
    if re.match(r"P\d_", area_id):
        return 5
    if area_id.startswith("Map") or area_id.startswith("G_Endgame"):
        return 6
    return None


def is_fight_area(area_id):
    low = area_id.lower()
    return "town" not in low and not low.startswith("hideout") and "hub" not in low


def _steam_libraries():
    roots = []
    for base in (r"C:\Program Files (x86)\Steam", r"C:\Program Files\Steam"):
        vdf = os.path.join(base, "steamapps", "libraryfolders.vdf")
        roots.append(base)
        try:
            with open(vdf, encoding="utf-8", errors="ignore") as f:
                roots += [p.replace("\\\\", "\\") for p in re.findall(r'"path"\s+"([^"]+)"', f.read())]
        except OSError:
            pass
    for d in string.ascii_uppercase:
        for sub in ("SteamLibrary", "Steam", r"Gaming\Steam", r"Games\Steam"):
            roots.append(f"{d}:\\{sub}")
    return roots


def find_client_txt(override=None):
    """Find the game's log: an explicit path, Steam libraries, or the standalone client."""
    cands = [override] if override else []
    for lib in _steam_libraries():
        cands.append(os.path.join(lib, "steamapps", "common", "Path of Exile 2", "logs", "Client.txt"))
    for base in (r"C:\Program Files (x86)\Grinding Gear Games", r"C:\Program Files\Grinding Gear Games"):
        cands.append(os.path.join(base, "Path of Exile 2", "logs", "Client.txt"))
    seen = set()
    for c in cands:
        if c and c.lower() not in seen:
            seen.add(c.lower())
            if os.path.isfile(c):
                return c
    return None


class GameLog:
    """Follows Client.txt. Call poll() now and then; it reads only what's new."""

    def __init__(self, path):
        self.path = path
        self.pos = None
        self.area = None          # last zone id
        self.area_level = None    # monster level of the last fight zone
        self.fight_area = None
        self.act = None
        self.char_levels = {}     # character name -> level (from level-up lines)
        self.last_levelup = None  # (name, class, level)

    def _feed(self, text):
        for line in text.splitlines():
            if "Generating level" in line:
                m = AREA_RE.search(line)
                if m:
                    lvl, area = int(m.group(1)), m.group(2)
                    self.area = area
                    if is_fight_area(area):
                        self.fight_area, self.area_level = area, lvl
                    a = act_for_area(area)
                    if a:
                        self.act = (a, lvl, area)
            elif "is now level" in line:
                m = LEVEL_RE.search(line)
                if m:
                    name, cls, lvl = m.group(1), m.group(2), int(m.group(3))
                    self.char_levels[name] = lvl
                    self.last_levelup = (name, cls, lvl)

    def poll(self):
        """Read new lines. Returns True if anything changed."""
        try:
            size = os.path.getsize(self.path)
        except OSError:
            return False
        before = (self.area, self.area_level, self.act, tuple(sorted(self.char_levels.items())))
        if self.pos is None or size < self.pos:      # first run, or the log was cleared
            self.pos = max(0, size - TAIL_BYTES)
        if size == self.pos:
            return False
        with open(self.path, "rb") as f:
            f.seek(self.pos)
            data = f.read(size - self.pos)
        self.pos = size
        self._feed(data.decode("utf-8", errors="ignore"))
        return before != (self.area, self.area_level, self.act, tuple(sorted(self.char_levels.items())))

    def progress_for(self, char_level):
        """Act and monster level that fit a character of this level, or None.
        Zones far from your level (another character, a high-level map) are ignored."""
        if not self.act:
            return None
        act, lvl, area = self.act
        check = self.area_level if self.area_level else lvl   # towns' levels aren't the fight
        if char_level and not (char_level - 12 <= check <= char_level + 14):
            return None
        enemy = self.area_level if self.area_level and char_level and abs(self.area_level - char_level) <= 14 else None
        return {"act": act, "enemyLevel": enemy, "area": self.fight_area or area}
