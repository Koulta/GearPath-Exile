r"""Build GearPath Exile release files (run by the developer, not players).

    py make_release.py 0.3.1 "What changed"

Writes the update channel to updates\ (commit and push it, and every copy of the
app picks it up):
  updates/latest.json                 version + notes
  updates/GearPath-Exile-<v>.zip      the update package
  updates/GearPath-Exile-<v>.zip.sha256
Older packages in updates\ are removed (they stay in git history).

Also writes to release\ (not committed), for a GitHub Release if wanted:

Writes to release\\:
  GearPath-Exile-<v>.zip          app update package (what the auto-updater downloads;
                                  no pob\\ data or builds\\, those are never overwritten)
  GearPath-Exile-<v>.zip.sha256   its checksum, checked before installing
  GearPath-Exile-<v>-full.zip     first-time download with everything (incl. pob\\)

Then publish on GitHub, e.g.:
  gh release create v<v> release/GearPath-Exile-<v>.zip release/GearPath-Exile-<v>.zip.sha256 release/GearPath-Exile-<v>-full.zip --title "GearPath Exile <v>" --notes "What changed"
"""
import hashlib, json, os, sys, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
SKIP_DIRS = {"__pycache__", ".backup", "release", ".git", "updates"}
ALWAYS_SKIP_TOP = {"builds"}          # players' own builds never ship
UPDATE_SKIP_TOP = {"pob"}             # data: only in the -full download
# The full download ships an empty builds folder so first-time users have one.
SKIP_FILES = {"make_release.py"}


def files(include_pob):
    for dirpath, dirs, names in os.walk(HERE):
        rel_dir = os.path.relpath(dirpath, HERE)
        top = rel_dir.split(os.sep)[0]
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.endswith((".new", ".old"))]
        if top in ALWAYS_SKIP_TOP or (not include_pob and top in UPDATE_SKIP_TOP):
            continue
        for n in names:
            if rel_dir == "." and n in SKIP_FILES:
                continue
            yield os.path.join(dirpath, n)


def build(version, notes=""):
    vf = os.path.join(HERE, "version.json")
    with open(vf, encoding="utf-8") as f:
        v = json.load(f)
    v["version"] = version
    with open(vf, "w", encoding="utf-8") as f:
        json.dump(v, f, indent=2)
    out = os.path.join(HERE, "release")
    os.makedirs(out, exist_ok=True)
    for name, full in ((f"GearPath-Exile-{version}.zip", False), (f"GearPath-Exile-{version}-full.zip", True)):
        p = os.path.join(out, name)
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
            for fp in files(full):
                z.write(fp, os.path.join("gpx", os.path.relpath(fp, HERE)))
        digest = hashlib.sha256(open(p, "rb").read()).hexdigest()
        with open(p + ".sha256", "w") as f:
            f.write(f"{digest}  {name}\n")
        print(f"{name}  {os.path.getsize(p) // 1024} KB  sha256 {digest[:16]}…")
    # Update channel inside the repo.
    import shutil
    up = os.path.join(HERE, "updates")
    os.makedirs(up, exist_ok=True)
    for old in os.listdir(up):
        os.remove(os.path.join(up, old))
    name = f"GearPath-Exile-{version}.zip"
    for f in (name, name + ".sha256"):
        shutil.copy2(os.path.join(out, f), os.path.join(up, f))
    with open(os.path.join(up, "latest.json"), "w", encoding="utf-8") as f:
        json.dump({"version": version, "notes": notes}, f, indent=2)
    print(f"Update channel ready in updates\\ ({version}). Commit and push to publish.")


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        sys.exit(__doc__)
    build(sys.argv[1], sys.argv[2] if len(sys.argv) == 3 else "")
