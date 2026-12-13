"""GearPath Exile - update the app itself from GitHub Releases.

How a release is found and trusted:
  1. Read updates/latest.json from the repo in version.json (GitHub Releases are
     used instead if that file doesn't exist).
  2. If its tag (e.g. v0.3.0) is newer than our version, download its
     GearPath-Exile-<version>.zip and the matching .sha256 file.
  3. Check the SHA-256. A mismatch means a broken or tampered download: stop.
  4. Unpack to a staging folder and check it really is GearPath Exile.
  5. Back up every file it will replace, then copy the new files in.
     If anything fails part-way, the backup is put back.

Never touched: your builds (builds\\), the Path of Building data (pob\\, which the
data updater manages), and your settings (kept in %APPDATA%).

    py app_update.py           update if there's a newer version
    py app_update.py --check   only say whether there is one
"""
import argparse, hashlib, json, os, shutil, sys, tempfile, time, urllib.request, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
VERSION_FILE = os.path.join(HERE, "version.json")
BACKUP = os.path.join(HERE, ".backup")
STATE = os.path.join(os.environ.get("APPDATA", HERE), "GearPath Exile", "app_update.json")
USER_AGENT = "GearPath-Exile-Updater"
# Folders and files a release never overwrites.
KEEP = ("builds/", "pob/", ".backup/", "__pycache__/", "updates/", "release/")
REQUIRED = ("version.json", "overlay.pyw", "engine.lua", "gpx.py")


def local_version():
    with open(VERSION_FILE, encoding="utf-8") as f:
        return json.load(f)


def parse_version(v):
    v = v.strip().lstrip("vV")
    parts = []
    for p in v.split("."):
        num = "".join(ch for ch in p if ch.isdigit())
        parts.append(int(num) if num else 0)
    return tuple((parts + [0, 0, 0])[:3])


# ---------------------------------------------------------------- network (replaceable for tests)
def http_get(url, accept=None):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **({"Accept": accept} if accept else {})})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.read()
        except Exception:  # noqa: BLE001
            if attempt == 2:
                raise
            time.sleep(2 * (attempt + 1))


def fetch_latest_release(repo):
    """The update channel: updates/latest.json in the repo, falling back to GitHub Releases."""
    raw = f"https://raw.githubusercontent.com/{repo}/main/updates/"
    try:
        m = json.loads(http_get(raw + "latest.json"))
        zip_name = f"GearPath-Exile-{m['version']}.zip"
        return {"tag": "v" + m["version"], "name": m["version"], "notes": m.get("notes", ""),
                "assets": {zip_name: raw + zip_name, zip_name + ".sha256": raw + zip_name + ".sha256"}}
    except Exception:  # noqa: BLE001
        pass
    data = json.loads(http_get(f"https://api.github.com/repos/{repo}/releases/latest", "application/vnd.github+json"))
    assets = {a["name"]: a["browser_download_url"] for a in data.get("assets", [])}
    return {"tag": data["tag_name"], "name": data.get("name") or data["tag_name"],
            "notes": data.get("body") or "", "assets": assets}


# ---------------------------------------------------------------- steps
def _save_state(**kw):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    st = read_state()
    st.update(kw)
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(st, f, indent=2)


def read_state():
    try:
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def check(log=print):
    """Return release info if a newer version exists, else None."""
    me = local_version()
    rel = fetch_latest_release(me["repo"])
    _save_state(checked=time.time())
    newer = parse_version(rel["tag"]) > parse_version(me["version"])
    if newer:
        log(f"GearPath Exile {rel['tag'].lstrip('vV')} is available (you have {me['version']}).")
        return rel
    log(f"GearPath Exile {me['version']} is up to date.")
    return None


def download_and_verify(rel, log=print):
    ver = rel["tag"].lstrip("vV")
    zip_name = f"GearPath-Exile-{ver}.zip"
    if zip_name not in rel["assets"] or zip_name + ".sha256" not in rel["assets"]:
        raise RuntimeError(f"release {rel['tag']} is missing {zip_name} or its .sha256 file")
    log(f"Downloading GearPath Exile {ver}…")
    blob = http_get(rel["assets"][zip_name])
    expected = http_get(rel["assets"][zip_name + ".sha256"]).decode("utf-8").split()[0].strip().lower()
    actual = hashlib.sha256(blob).hexdigest()
    if actual != expected:
        raise RuntimeError("download failed its safety check (SHA-256 mismatch); nothing was changed")
    staging = tempfile.mkdtemp(prefix="gpx-update-")
    zpath = os.path.join(staging, zip_name)
    with open(zpath, "wb") as f:
        f.write(blob)
    out = os.path.join(staging, "files")
    with zipfile.ZipFile(zpath) as z:
        for info in z.infolist():
            # Refuse paths that would escape the folder.
            target = os.path.normpath(os.path.join(out, info.filename))
            if not target.startswith(os.path.normpath(out) + os.sep) and target != os.path.normpath(out):
                raise RuntimeError(f"unsafe path in update: {info.filename}")
        z.extractall(out)
    # Releases may have everything inside one top folder (gpx/); find the app root.
    root = out
    entries = os.listdir(out)
    if len(entries) == 1 and os.path.isdir(os.path.join(out, entries[0])):
        root = os.path.join(out, entries[0])
    missing = [r for r in REQUIRED if not os.path.exists(os.path.join(root, r))]
    if missing:
        raise RuntimeError(f"update doesn't look like GearPath Exile (missing {', '.join(missing)})")
    with open(os.path.join(root, "version.json"), encoding="utf-8") as f:
        if parse_version(json.load(f)["version"]) != parse_version(ver):
            raise RuntimeError("update's version.json doesn't match its release tag")
    return staging, root


def _kept(rel_path):
    p = rel_path.replace("\\", "/")
    return any(p == k.rstrip("/") or p.startswith(k) for k in KEEP)


def apply(root, log=print):
    """Copy the new files over the app, backing up what's replaced. Rolls back on error."""
    shutil.rmtree(BACKUP, ignore_errors=True)
    os.makedirs(BACKUP)
    replaced, added = [], []
    try:
        for dirpath, _, files in os.walk(root):
            for name in files:
                src = os.path.join(dirpath, name)
                rel = os.path.relpath(src, root)
                if _kept(rel):
                    continue
                dst = os.path.join(HERE, rel)
                if os.path.exists(dst):
                    b = os.path.join(BACKUP, rel)
                    os.makedirs(os.path.dirname(b), exist_ok=True)
                    shutil.copy2(dst, b)
                    replaced.append(rel)
                else:
                    added.append(rel)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(src, dst + ".new")
                os.replace(dst + ".new", dst)
    except Exception:
        for rel in replaced:
            shutil.copy2(os.path.join(BACKUP, rel), os.path.join(HERE, rel))
        for rel in added:
            try:
                os.remove(os.path.join(HERE, rel))
            except OSError:
                pass
        raise
    log(f"Installed: {len(replaced)} files updated, {len(added)} added. Backup in .backup\\")
    return replaced, added


def tidy_channel():
    """Remove old packages from updates\\ (only the one latest.json names is needed)."""
    up = os.path.join(HERE, "updates")
    try:
        with open(os.path.join(up, "latest.json"), encoding="utf-8") as f:
            keep = f"GearPath-Exile-{json.load(f)['version']}.zip"
    except (OSError, ValueError, KeyError):
        return 0
    removed = 0
    for name in os.listdir(up):
        if name.startswith("GearPath-Exile-") and name not in (keep, keep + ".sha256"):
            try:
                os.remove(os.path.join(up, name))
                removed += 1
            except OSError:
                pass
    return removed


def rollback(log=print):
    """Put back the files from the last update's backup."""
    if not os.path.isdir(BACKUP):
        raise RuntimeError("no backup to roll back to")
    n = 0
    for dirpath, _, files in os.walk(BACKUP):
        for name in files:
            src = os.path.join(dirpath, name)
            shutil.copy2(src, os.path.join(HERE, os.path.relpath(src, BACKUP)))
            n += 1
    log(f"Rolled back {n} files.")


def update(log=print, check_only=False):
    rel = check(log)
    if not rel or check_only:
        return rel
    staging, root = download_and_verify(rel, log)
    try:
        apply(root, log)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    _save_state(installed=rel["tag"], installed_at=time.time())
    return rel


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--rollback", action="store_true")
    a = ap.parse_args()
    try:
        if a.rollback:
            rollback()
        else:
            update(check_only=a.check)
    except Exception as e:  # noqa: BLE001
        sys.exit(f"Update failed: {e}")


if __name__ == "__main__":
    main()
