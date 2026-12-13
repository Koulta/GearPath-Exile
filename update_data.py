"""GearPath Exile - refresh the bundled Path of Building data and rebuild the database.

Downloads only the files that changed in Path of Building Community (PoE2)'s
public GitHub repository (dev branch), checks that the new data loads, then swaps
it in and rebuilds gearpath-db.json. If anything fails, the old data stays.

    py update_data.py            update if there's anything new
    py update_data.py --check    only say whether an update exists
    py update_data.py --rebuild  just rebuild gearpath-db.json from the current data

Only talks to GitHub (api.github.com and raw.githubusercontent.com). Program files
(.dll/.exe) are never downloaded; only Lua code and data.
"""
import argparse, calendar, hashlib, json, os, shutil, subprocess, sys, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gpx  # noqa: E402

REPO = "PathOfBuildingCommunity/PathOfBuilding-PoE2"
BRANCH = "dev"
POB = os.path.join(HERE, "pob")
DB_PATH = os.path.join(HERE, "gearpath-db.json")
STATE = os.path.join(POB, "POB_STATE.json")
USER_AGENT = "GearPath-Exile/0.1 (data updater; github.com)"
SKIP_EXT = (".png", ".jpg", ".dds", ".zst", ".webp", ".dll", ".exe", ".so", ".dylib")


def local_path(repo_path):
    """Map a repo file to where it lives in pob\\, or None if we don't ship it."""
    if repo_path == "LICENSE.md":   # Path of Building's licence notices travel with its data
        return os.path.join(POB, "LICENSE-PathOfBuilding.md")
    if repo_path.lower().endswith(SKIP_EXT):
        return None
    if repo_path.startswith("src/"):
        rel = repo_path[4:]
        if rel.startswith("Export/"):
            return None
    elif repo_path.startswith("runtime/lua/"):
        rel = "lua/" + repo_path[len("runtime/lua/"):]
    else:
        return None
    return os.path.join(POB, *rel.split("/"))


def blob_sha(path):
    """Git's id for a file's contents, so we can tell which files changed."""
    with open(path, "rb") as f:
        data = f.read()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


# ---------------------------------------------------------------- network (replaceable for tests)
def http_get(url, accept=None):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **({"Accept": accept} if accept else {})})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read()
        except Exception:  # noqa: BLE001
            if attempt == 2:
                raise
            time.sleep(2 * (attempt + 1))


def fetch_latest():
    c = json.loads(http_get(f"https://api.github.com/repos/{REPO}/commits/{BRANCH}", "application/vnd.github+json"))
    return c["sha"], c["commit"]["committer"]["date"], c["commit"]["message"].splitlines()[0]


def fetch_tree(sha):
    t = json.loads(http_get(f"https://api.github.com/repos/{REPO}/git/trees/{sha}?recursive=1", "application/vnd.github+json"))
    if t.get("truncated"):
        raise RuntimeError("GitHub sent a partial file list; try again later.")
    return [(e["path"], e["sha"]) for e in t["tree"] if e["type"] == "blob"]


def fetch_file(sha, repo_path):
    return http_get(f"https://raw.githubusercontent.com/{REPO}/{sha}/{repo_path}")


# ---------------------------------------------------------------- steps
def read_state():
    try:
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def build_db(pob_dir, out_path, version_text):
    lib = "lua"
    env = dict(os.environ, LUA_PATH=f"{lib}/?.lua;{lib}/?/init.lua;;")
    tmp = out_path + ".tmp"
    flags = 0x08000000 if os.name == "nt" else 0
    p = subprocess.run([gpx.find_luajit(), os.path.join(HERE, "export_db.lua"), tmp, version_text],
                       cwd=pob_dir, env=env, capture_output=True, text=True, creationflags=flags)
    line = next((l for l in p.stdout.splitlines() if l.startswith("{")), None)
    if p.returncode != 0 or not line or not json.loads(line).get("ok"):
        raise RuntimeError("Path of Building data didn't load: " + (p.stderr or p.stdout)[-600:])
    os.replace(tmp, out_path)
    return json.loads(line)["counts"]


def plan(tree):
    """Which files to download and which to delete, comparing against pob\\."""
    wanted, download = set(), []
    for repo_path, sha in tree:
        lp = local_path(repo_path)
        if not lp:
            continue
        wanted.add(os.path.normcase(os.path.abspath(lp)))
        if not os.path.exists(lp) or blob_sha(lp) != sha:
            download.append((repo_path, lp))
    remove = []
    for root, _, files in os.walk(POB):
        for name in files:
            p = os.path.join(root, name)
            if name.lower().endswith(SKIP_EXT) or name in ("POB_VERSION.txt", "POB_STATE.json"):
                continue
            if os.path.normcase(os.path.abspath(p)) not in wanted:
                remove.append(p)
    return download, remove


def recover():
    """Undo a swap that was interrupted (power cut, crash) so pob\\ always exists."""
    old, new = POB + ".old", POB + ".new"
    if not os.path.isdir(POB) and os.path.isdir(old):
        os.replace(old, POB)
    shutil.rmtree(new, ignore_errors=True)
    shutil.rmtree(old, ignore_errors=True)


def prepare(log=print, check_only=False):
    """Check GitHub and, if there's new data, download and verify it in pob.new\\.
    Safe to run while the engine is using pob\\. Returns what commit() needs, or None."""
    recover()
    os.makedirs(POB, exist_ok=True)   # a fresh install (e.g. GitHub "Download ZIP") has no data yet
    sha, date, message = fetch_latest()
    state = read_state()
    if state.get("commit") == sha:
        _write_state(sha, date, message)
        log(f"Up to date (Path of Building {sha[:7]}, {date[:10]}).")
        return None
    tree = fetch_tree(sha)
    download, remove = plan(tree)
    if not download and not remove:
        _write_state(sha, date, message)
        log(f"Up to date (Path of Building {sha[:7]}, {date[:10]}).")
        return None
    log(f"Update found: {sha[:7]} ({date[:10]}) {message}")
    log(f"{len(download)} file{'s' if len(download) != 1 else ''} to download, {len(remove)} to remove.")
    if check_only:
        return {"sha": sha, "check_only": True}

    # Work on a copy, so a failed or half-finished update never breaks the app.
    staging = POB + ".new"
    shutil.rmtree(staging, ignore_errors=True)
    shutil.copytree(POB, staging)
    try:
        for i, (repo_path, lp) in enumerate(download, 1):
            target = os.path.join(staging, os.path.relpath(lp, POB))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            data = fetch_file(sha, repo_path)
            with open(target, "wb") as f:
                f.write(data)
            if i % 25 == 0 or i == len(download):
                log(f"Downloading data {i}/{len(download)}")
        for p in remove:
            try:
                os.remove(os.path.join(staging, os.path.relpath(p, POB)))
            except OSError:
                pass
        version_text = f"Path of Building Community (PoE2) source, commit {sha} ({date})"
        with open(os.path.join(staging, "POB_VERSION.txt"), "w", encoding="utf-8") as f:
            f.write(version_text)
        log("Checking the new data loads…")
        counts = build_db(staging, DB_PATH + ".new", version_text)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        try:
            os.remove(DB_PATH + ".new")
        except OSError:
            pass
        raise
    return {"sha": sha, "date": date, "message": message, "counts": counts}


def commit(pending, log=print):
    """Swap the verified data in. The engine must be stopped first (Windows locks
    files that are in use). Takes a moment."""
    old, staging = POB + ".old", POB + ".new"
    shutil.rmtree(old, ignore_errors=True)
    os.replace(POB, old)
    try:
        os.replace(staging, POB)
    except OSError:
        os.replace(old, POB)
        raise
    os.replace(DB_PATH + ".new", DB_PATH)
    shutil.rmtree(old, ignore_errors=True)
    _write_state(pending["sha"], pending["date"], pending["message"])
    c = pending["counts"]
    log(f"Updated to Path of Building {pending['sha'][:7]} ({pending['date'][:10]}): "
        f"{c['bases']} bases, {c['mods']} mods, {c['gems']} gems, {c['uniques']} uniques.")


def update(log=print, check_only=False):
    pending = prepare(log, check_only)
    if not pending or check_only:
        return bool(pending)
    commit(pending, log)
    return True


def last_checked():
    """Seconds since the last successful check, or None if never."""
    st = read_state().get("checked")
    if not st or st == "bundled":
        return None
    try:
        return time.time() - calendar.timegm(time.strptime(st, "%Y-%m-%dT%H:%M:%SZ"))
    except ValueError:
        return None


def _write_state(sha, date, message):
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump({"commit": sha, "date": date, "message": message, "checked": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}, f, indent=2)


def rebuild(log=print):
    try:
        with open(os.path.join(POB, "POB_VERSION.txt"), encoding="utf-8") as f:
            version_text = f.read().strip()
    except OSError:
        version_text = ""
    counts = build_db(POB, DB_PATH, version_text)
    log(f"Database rebuilt: {counts['bases']} bases, {counts['mods']} mods, {counts['gems']} gems, {counts['uniques']} uniques.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--rebuild", action="store_true")
    a = ap.parse_args()
    try:
        if a.rebuild:
            rebuild()
        else:
            update(check_only=a.check)
    except Exception as e:  # noqa: BLE001
        shutil.rmtree(POB + ".new", ignore_errors=True)
        sys.exit(f"Update failed, nothing was changed: {e}")


if __name__ == "__main__":
    main()
