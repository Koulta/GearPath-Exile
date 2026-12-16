#!/usr/bin/env python3
"""GearPath Exile - milestone 1 proof of concept.

Give it your build (a Path of Building code or .xml) and an item copied from
the game, and it prints the real DPS / Life / EHP / resistance change, worked
out by Path of Building's own calculation engine running in the background.

Read-only by design: it never reads game memory, never touches game files and
never sends input to the game.

    python gpx.py --build mybuild.txt --item item.txt
    python gpx.py --build sample --item samples/item_ring.txt
"""
import argparse, base64, json, os, re, subprocess, sys, tempfile, zlib

HERE = os.path.dirname(os.path.abspath(__file__))
RES_KEYS = ["FireResist", "ColdResist", "LightningResist", "ChaosResist"]
RES_CAP = 75
# Each resistance point you gain toward the cap is worth this many % on the score
# (elemental 0.5, chaos 0.25). Points above the cap count for nothing; points lost
# below the cap count against the item. Idea from PoE Upgrade Checker's scoring.
RES_POINT = {"FireResist": 0.5, "ColdResist": 0.5, "LightningResist": 0.5, "ChaosResist": 0.25}


def load_build_xml(src: str) -> str:
    if src == "sample":
        src = os.path.join(HERE, "samples", "sample_duelist.xml")
    text = open(src, encoding="utf-8").read().strip() if os.path.exists(src) else src.strip()
    if text.lstrip().startswith("<"):
        return text
    # A Path of Building share code: URL-safe base64 of zlib-compressed XML.
    code = text.replace("-", "+").replace("_", "/")
    code += "=" * (-len(code) % 4)
    return zlib.decompress(base64.b64decode(code)).decode("utf-8")


def run_engine(pob_src, xml, item_path, slot):
    with tempfile.NamedTemporaryFile("w", suffix=".xml", delete=False, encoding="utf-8") as f:
        f.write(xml)
        xml_path = f.name
    env = dict(os.environ)
    # Installed PoB keeps its Lua libraries in "lua"; a source checkout in "../runtime/lua".
    lib = "lua" if os.path.isdir(os.path.join(pob_src, "lua")) else "../runtime/lua"
    env["LUA_PATH"] = f"{lib}/?.lua;{lib}/?/init.lua;;"
    cmd = [find_luajit(), os.path.join(HERE, "engine.lua"), xml_path, os.path.abspath(item_path)]
    if slot:
        cmd.append(slot)
    try:
        out = subprocess.run(cmd, cwd=pob_src, env=env, capture_output=True, text=True, timeout=120)
    finally:
        os.unlink(xml_path)
    line = next((l for l in out.stdout.splitlines()[::-1] if l.startswith("{")), None)
    if not line:
        sys.exit("Engine error:\n" + (out.stderr or out.stdout)[-2000:])
    return json.loads(line)


def find_luajit():
    if os.environ.get("LUAJIT"):
        return os.environ["LUAJIT"]
    bundled = os.path.join(HERE, "bin", "luajit.exe")
    return bundled if os.name == "nt" and os.path.exists(bundled) else "luajit"


BUNDLED_POB = os.path.join(HERE, "pob")


def installed_pob():
    appdata = os.environ.get("APPDATA")
    return os.path.join(appdata, "Path of Building Community (PoE2)") if appdata else None


def find_pob(given, use_installed=False):
    """Which Path of Building to calculate with. The bundled copy (newer, with the
    1.0 items and skills) is the default; use_installed picks the user's own copy."""
    candidates = [given] if given else []
    if use_installed:
        candidates.append(installed_pob())
    else:
        candidates += [BUNDLED_POB, installed_pob()]
    for c in candidates:
        if c and os.path.exists(os.path.join(c, "Launch.lua")):
            return c
    return None


def read_item(arg):
    """'-' or 'clipboard' reads the item you just copied in game (Ctrl+C)."""
    if arg not in ("-", "clipboard"):
        return os.path.abspath(arg)
    try:
        import tkinter
        root = tkinter.Tk(); root.withdraw()
        text = root.clipboard_get(); root.destroy()
    except Exception:
        sys.exit("Couldn't read the clipboard. Copy the item in game with Ctrl+C first.")
    f = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8")
    f.write(text); f.close()
    return f.name


def pct(before: float, after: float) -> float:
    if before == 0:
        return 0.0 if after == 0 else 100.0
    return (after - before) / abs(before) * 100


# ---------------------------------------------------------------- what to chase
# Focus presets weight Damage (DPS), Toughness (EHP, effective health) and Sustain
# (life recovered per second); "also value" picks add more.
FOCUS = {
    "Balanced":         {"FullDPS": 1.0, "TotalEHP": 1.0, "Sustain": 0.5},
    "Damage first":     {"FullDPS": 1.5, "TotalEHP": 0.5, "Sustain": 0.25},
    "Survival first":   {"FullDPS": 0.5, "TotalEHP": 1.5, "Sustain": 0.75},
    "Leveling (speed)": {"FullDPS": 1.0, "TotalEHP": 0.75, "Sustain": 0.5, "EffectiveMovementSpeedMod": 1.0},
}
# Label in settings -> stat key(s) from the engine.
CHASE = {
    "None": [],
    "Movement speed": ["EffectiveMovementSpeedMod"],
    "Life": ["Life"],
    "Energy shield": ["EnergyShield"],
    "Armour": ["Armour"],
    "Evasion": ["Evasion"],
    "Fire resistance": ["FireResist"],
    "Cold resistance": ["ColdResist"],
    "Lightning resistance": ["LightningResist"],
    "All elemental resistances": ["FireResist", "ColdResist", "LightningResist"],
    "Chaos resistance": ["ChaosResist"],
    "Hit chance (accuracy)": ["HitChance"],
    "Attack/cast speed": ["Speed"],
    "Crit chance": ["CritChance"],
    "Mana": ["Mana"],
    "Spirit": ["Spirit"],
    "Block": ["BlockChance"],
}
CHASE_WEIGHT = 0.5      # each "also value" pick
POINT_KEYS = {"HitChance", "CritChance", "BlockChance"}   # already in %; compare points


CORE = ("FullDPS", "TotalEHP", "Sustain")   # the three card rows


def delta(key, b, a, life=0):
    """How much a stat changed, in comparable units.
    Sustain: the change in life recovered per second, as % of maximum life (so a
    first point of leech doesn't read as an infinite gain).
    Resistances: points gained toward the 75% cap (going past the cap is worth nothing).
    Movement speed and chance stats: percentage points. Everything else: % change."""
    if key == "Sustain":
        return (a - b) / life * 100 if life > 0 else 0.0
    if key in RES_KEYS:
        return min(a, RES_CAP) - min(b, RES_CAP)
    if key == "EffectiveMovementSpeedMod":
        return (a - b) * 100
    if key in POINT_KEYS:
        return a - b
    return pct(b, a)


def weights_for(prefs):
    prefs = prefs or {}
    w = dict(FOCUS.get(prefs.get("focus"), FOCUS["Balanced"]))
    for pick in prefs.get("chase", []):
        for k in CHASE.get(pick, []):
            w[k] = w.get(k, 0) + CHASE_WEIGHT
    return w


def verdict(net: float, gains: float, res_drop: list) -> str:
    """UPGRADE: the weighted net gain is at least 3%.
    SIDEGRADE: it gains something and the net is within 3% either way (a close call,
    so you decide; we never call a close call junk). SKIP: a clear loss."""
    if res_drop:
        return "SKIP"
    if net >= 3:
        return "UPGRADE"
    if gains > 0 and net > -3:
        return "SIDEGRADE"
    return "SKIP"


def tier(net: float, v: str) -> str:
    """Plain-words grade of the verdict (shown at the top of the card)."""
    if v == "SKIP":
        return "Skip"
    if v == "SIDEGRADE":
        return "Sidegrade"
    return "Major upgrade" if net >= 30 else "Strong upgrade" if net >= 15 else "Upgrade" if net >= 5 else "Small upgrade"


KEEP_AT = 55   # Item Power (or "for its level") at which a Skip still says "Keep"


def keep_reason(ip, verdict_):
    """A Skip for your build can still be a strong item worth keeping (alt, trade, craft)."""
    if not ip or ip.get("unique") or verdict_ != "SKIP":
        return None
    if ip.get("power", 0) >= KEEP_AT:
        return "strong mods"
    if ip.get("forLevel", 0) >= KEEP_AT:
        return "strong for its level"
    return None



# --- Side-by-side item lines ------------------------------------------------------
# The card's main body: the new item's real lines next to what you wear now, the way
# the two tooltips read. No weights or guesses here, only the items' own numbers.
_NUM = re.compile(r"[+-]?\d+(?:\.\d+)?")
_ADDS = re.compile(r"^Adds \d+ to \d+ (Physical|Fire|Cold|Lightning|Chaos) Damage$")


def _template(line):
    return _NUM.sub("#", line).strip()


def _size(nums):
    return sum(abs(float(n)) for n in nums) / max(len(nums), 1)


def _prop_text(p):
    if "lo" in p:
        return f"{p['lo']}\u2013{p['hi']}"
    v = p["v"]
    if p.get("pct"):
        return f"{v:g}%"
    return f"{v:.2f}" if isinstance(v, float) and v % 1 else f"{v:g}"


def _prop_size(p):
    return (p["lo"] + p["hi"]) / 2 if "lo" in p else p["v"]


def _mark(new, old):
    if new > old:
        return "up"
    if new < old:
        return "down"
    return "same"


def compare_lines(new, old):
    """Rows of {label, now, was, mark}. mark: up / down / same / new / lost.
    "up" means more of that stat than the item you wear, nothing more."""
    rows = []
    new, old = new or {"props": [], "mods": []}, old or {"props": [], "mods": []}
    oprops = {p["key"]: p for p in old["props"]}
    seen = set()
    for p in new["props"]:
        o = oprops.get(p["key"])
        seen.add(p["key"])
        if o:
            rows.append({"label": p["key"], "now": _prop_text(p), "was": _prop_text(o),
                         "mark": _mark(_prop_size(p), _prop_size(o)), "prop": True})
        else:
            rows.append({"label": p["key"], "now": _prop_text(p), "was": None, "mark": "new", "prop": True})
    for o in old["props"]:
        if o["key"] not in seen:
            rows.append({"label": o["key"], "now": None, "was": _prop_text(o), "mark": "lost", "prop": True})
    # On weapons, "Adds X to Y <type> Damage" is already in that damage row above.
    def shown(item):
        has_dmg = any("lo" in p for p in item["props"])
        return [l for l in item["mods"] if not (has_dmg and _ADDS.match(l))]
    new, old = dict(new, mods=shown(new)), dict(old, mods=shown(old))
    omods = {}
    for line in old["mods"]:
        omods.setdefault(_template(line), line)
    used = set()
    for line in new["mods"]:
        t = _template(line)
        o = omods.get(t)
        if o and t not in used:
            used.add(t)
            mk = _mark(_size(_NUM.findall(line)), _size(_NUM.findall(o)))
            pct = "%" if "#%" in t else ""
            was = " to ".join(n + pct for n in _NUM.findall(o)) if mk != "same" else None
            rows.append({"label": line, "now": line, "was": was, "mark": mk})
        else:
            rows.append({"label": line, "now": line, "was": None, "mark": "new"})
    for t, line in omods.items():
        if t not in used:
            rows.append({"label": line, "now": None, "was": line, "mark": "lost"})
    return rows


def score(r, prefs=None):
    """Pick the best slot for the item and work out changes, verdict and tier,
    weighted by what the player said they're chasing."""
    labels = {s["key"]: s["label"] for s in r["labels"]}
    before = r["before"]
    w = weights_for(prefs)
    # Sustain is extra on top: it doesn't dilute the DPS/EHP scale the tiers are set on.
    total_w = sum(wt for k, wt in w.items() if k != "Sustain") or 1
    scored = []
    for res in r["results"]:
        after = res["after"]
        d = {k: delta(k, before[k], after.get(k, 0), before.get("Life", 0)) for k in before}
        gains = sum(wt * max(d.get(k, 0), 0) for k, wt in w.items())
        losses = sum(wt * max(-d.get(k, 0), 0) for k, wt in w.items())
        # Normalise so Balanced (weights 1+1) reads like the old "best of DPS/EHP" scale.
        net = (gains - losses) * 2 / total_w
        res_score = sum(RES_POINT[k] * d.get(k, 0) for k in RES_KEYS)
        net += res_score
        gains += max(res_score, 0)
        res["res_score"] = res_score
        drop = [labels[k] for k in RES_KEYS if after[k] < before[k] and after[k] < RES_CAP and before[k] >= RES_CAP]
        v = verdict(net, gains, drop)
        scored.append((net, res, d, drop, v))
    best = max(scored, key=lambda s: s[0])
    net, res, d, drop, v = best
    chased = [k for k in w if k not in CORE]
    ip = r.get("itemPower")
    # Lines Path of Building can't calculate: say so rather than pretend they're worth 0.
    unsupported = list((r.get("lines") or {}).get("unsupported") or [])
    t = tier(net, v)
    if unsupported and v != "UPGRADE" and not drop:
        t = "Uncertain"
    return {"res_score": res.get("res_score", 0), "unsupported": unsupported, "res": res, "delta": d, "drop": drop, "verdict": v, "tier": t, "net": net,
            "labels": labels, "scored": scored, "chased": chased,
            "itemPower": ip, "keep": keep_reason(ip, v)}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--build", required=True, help="PoB code, a file holding one, a .xml build, or 'sample'")
    ap.add_argument("--item", required=True, help="text file with the item copied in game, or 'clipboard' to use what you just copied")
    ap.add_argument("--slot", help="force a slot, e.g. 'Ring 2'")
    ap.add_argument("--pob", default=os.environ.get("POB_SRC", ""), help="Path of Building 2 folder (default: the copy bundled in pob\\)")
    ap.add_argument("--installed-pob", action="store_true", help="Use your installed Path of Building 2 instead of the bundled copy")
    ap.add_argument("--json", action="store_true", help="print raw JSON instead of the card")
    ap.add_argument("--focus", default="Balanced", choices=list(FOCUS), help="what to prioritise")
    ap.add_argument("--chase", action="append", default=[], choices=[c for c in CHASE if c != "None"],
                    help="extra stat to value (repeat up to 3 times)")
    a = ap.parse_args()
    pob = find_pob(a.pob, a.installed_pob)
    if not pob:
        sys.exit("Couldn't find Path of Building 2. Pass --pob with its folder.")

    r = run_engine(pob, load_build_xml(a.build), read_item(a.item), a.slot)
    if not r.get("ok"):
        sys.exit(r.get("error", "Unknown error"))

    sc = score(r, {"focus": a.focus, "chase": a.chase[:3]})
    res, d, drop, v, labels, before = sc["res"], sc["delta"], sc["drop"], sc["verdict"], sc["labels"], r["before"]
    scored = sc["scored"]

    if a.json:
        print(json.dumps({"engine": r, "best_slot": res["slot"], "delta": d, "net": sc["net"], "verdict": v, "tier": sc["tier"]}, indent=2))
        return

    it = r["item"]
    print()
    print(f"  {it['name']}  ({it['type']})")
    print(f"  Slot: {res['slot']}  -  replaces {res['replaces']}")
    print(f"  Verdict: {v}   Tier: {sc['tier']}   (weighted {sc['net']:+.1f}%, focus: {a.focus})")
    if sc.get("res_score"):
        print(f"  Resistances toward cap: {sc['res_score']:+.1f}% of that")
    ip = sc["itemPower"]
    if ip and ip.get("unique"):
        print("  Item Power: unique (not graded)")
    elif ip:
        print(f"  Item Power: {ip['power']}   for its level: {ip['forLevel']}   (item level {ip.get('itemLevel')})")
        for m in ip["mods"][:6]:
            print(f"    {'??' if m.get('unknown') else 'T%d/%d' % (m['tier'], m['tiers']):<6} {m['line']}")
    if sc["keep"]:
        print(f"  KEEP: {sc['keep']} (not an upgrade for this build, but a good item)")
    print("  " + "-" * 44)
    eq = res.get("equipped")
    print(f"  vs {eq['name'] if eq else '(empty slot)'}")
    sym = {"up": "+", "down": "-", "same": " ", "new": "+", "lost": "-"}
    for row in compare_lines(r.get("lines"), eq):
        if row["mark"] == "lost":
            print(f"  -  {row['label']}   (lost)" if not row.get("prop") else f"  -  {row['label']} {row['was']}   (lost)")
        elif row.get("prop"):
            was = f"   was {row['was']}" if row["was"] and row["mark"] != "same" else ("   new" if row["mark"] == "new" else "")
            print(f"  {sym[row['mark']]}  {row['label']} {row['now']}{was}")
        else:
            was = f"   was {row['was']}" if row["was"] else ("   new" if row["mark"] == "new" else "")
            print(f"  {sym[row['mark']]}  {row['now']}{was}")
    print("  " + "-" * 44)
    extra = [k for k in sc["chased"] if k not in RES_KEYS and k not in ("Life", "Armour", "Evasion")]
    for key in ["FullDPS", "TotalEHP", "Sustain", "Life", "Armour", "Evasion"] + extra + RES_KEYS:
        b, aft = before[key], res["after"][key]
        if b == aft and key not in CORE:
            continue
        if key in RES_KEYS:
            print(f"  {labels[key]:<14}{b:>9.0f}% -> {aft:>6.0f}%   ({aft - b:+.0f})")
        elif key == "EffectiveMovementSpeedMod":
            print(f"  {labels[key]:<14}{(b - 1) * 100:>9.1f}% -> {(aft - 1) * 100:>6.1f}%   ({d[key]:+.1f})")
        elif key in POINT_KEYS:
            print(f"  {labels[key]:<14}{b:>9.1f}% -> {aft:>6.1f}%   ({d[key]:+.1f})")
        elif key == "Sustain":
            print(f"  {labels[key]:<14}{b:>8.1f}/s -> {aft:>8.1f}/s   {d[key]:+6.1f}% of life/s")
        else:
            print(f"  {labels[key]:<14}{b:>10.1f} -> {aft:>10.1f}   {d[key]:+6.1f}%")
    if drop:
        print(f"  WARNING: drops {', '.join(drop)} below the {RES_CAP}% cap")
    if len(scored) > 1:
        others = ", ".join(f"{x[1]['slot']} ({x[0]:+.1f}%)" for x in scored if x[1] is not res)
        print(f"  Also checked: {others}")
    t = r["timing"]
    print(f"  Build load {t['loadSeconds']:.2f}s, comparison {t['calcSeconds'] * 1000:.0f} ms")
    print()


if __name__ == "__main__":
    main()
