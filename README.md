# GearPath Exile – Milestone 1 proof of concept (Windows)

Copy an item in game, and this tells you the real change to your DPS, toughness (EHP), healing per second and
resistances, worked out by Path of Building's own calculation engine, with a verdict
(Upgrade / Sidegrade / Skip) and an upgrade tier.

It is read-only: it never reads game memory and never touches game files. With the
default Ctrl+C hotkey it sends nothing to the game at all. With a custom hotkey it
sends exactly one Ctrl+C (the game's own copy command) per key press. It uses your installed Path of Building 2 without
changing anything in its folder.

```
  Doom Reaver, Dread Longsword  (Two Hand Sword)
  Slot: Weapon 1  -  replaces Grim Edge, Ritual Sword
  Verdict: UPGRADE   Tier: Major upgrade
  --------------------------------------------
  DPS                  9.9 ->       82.4   +735.3%
  Life               665.0 ->      623.0     -6.3%
  EHP                501.3 ->      469.7     -6.3%
  Build load 0.64s, comparison 10 ms
```

## What you need

- **Nothing from Path of Building to install.** A newer copy of Path of Building 2's
  calculation code and game data (with the PoE 2 1.0 items and skills) is bundled in
  `pob\`. See `pob\POB_VERSION.txt` for the exact version. To use your installed
  Path of Building instead, tick **Calculate with my installed Path of Building** in
  Settings (or pass `--installed-pob`).
- **Python 3** (the `py` launcher from python.org).

Nothing else to install: the LuaJIT engine that runs Path of Building in the
background is included in `bin\`.

## Game database

`gearpath-db.json` holds the game data the overlay will score items with, made from
the bundled Path of Building data:

| Section | What's in it |
|---|---|
| `bases` | 1,609 item bases: type, tags, implicit, requirements, weapon/armour stats |
| `mods` | 10,833 mods with affix name, prefix/suffix, item level, **tier (T1 = best)**, what they roll on |
| `gems` | 1,244 skill and support gems: tags, requirements, max level |
| `uniques` | 443 uniques with their mods |
| `keystones` | All keystone passives |

**Keeping it current (automatic):** with **Keep game data up to date automatically**
ticked (the default), the app checks GitHub when it starts and every 6 hours while it
runs. New data downloads and gets checked in the background while you keep playing;
the engine only pauses for a few seconds to swap it in. The line under the status
shows which version you're on and when it last checked. You can still click
**Check for data update** (or double-click `Update game data.bat`) any time. It asks GitHub what changed in Path of
Building's data, downloads only those files, checks they load, then swaps them in and
rebuilds the database. If anything fails, nothing changes. It never downloads program
files (.dll/.exe), only Lua code and data.

## Working with Path of Building 2

Path of Building 2 is where you edit your build; GearPath Exile follows it.

- **Follow my latest Path of Building 2 save:** GearPath uses whichever build you
  saved last in Path of Building 2 (`Documents\Path of Building (PoE2)\Builds`).
  Import your character, press Ctrl+S, and GearPath switches to it in ~2 seconds.
- **Remember my gear & skills:** once a build is right, click this. From then on,
  any equipment slot or skill setup a later import comes back *without* (e.g. 1.0
  items Path of Building can't import yet) is filled from memory. Anything the
  import does have always wins, so when Path of Building fully supports 1.0 nothing
  gets filled. The settings window lists what was filled.
- **I'm wearing this** (on a card): equip an item, copy it, click this. GearPath
  uses it for that slot right away and keeps it until your next Path of Building save
  includes the slot.
- **Send build to Path of Building:** writes GearPath's complete build to your
  Builds folder as `<name> (GearPath).xml`.

GearPath never changes your Path of Building install or your own build files; it
only reads them (and writes the separate "(GearPath)" copy when you ask).

### Sync character (one click)

**Sync character** updates your build from the game: GearPath brings Path of Building to
the front and presses its own buttons for you (Import/Export Build → Passive Tree and
Jewels → confirm → Items and Skills → save), then reloads. It takes about 15 seconds;
don't touch the mouse or keyboard while it runs. Path of Building must be open with
your build (sign in to its Path of Exile import once).

Why this way: GearPath can't read your character from GGG itself. GGG isn't registering
new apps right now, and borrowing another app's registration isn't allowed. Path of
Building is registered, so it does the download, exactly as when you click.

Safety: GearPath never sends anything to the game. Before every click and key press it
checks that Path of Building is the window in front, and stops otherwise. It puts your
mouse and the previous window back when it's done.

If GGG's servers answer "Response code: 500" (a GGG bug, e.g. while Skewer is equipped),
nothing is saved and GearPath says so: unequip Skewer, change area in game, and sync again.

**No typing after a sync:** the Character sheet boxes only exist to check the build against
your real character. A sync rebuilds the build from your real character, so it clears those
boxes and turns the check off. You can still type numbers to double-check; GearPath uses
them until your next sync.

**Main skill:** an import resets Path of Building's main skill to the first skill group.
GearPath keeps its own **Main skill** setting (first taken from your saved build) and
applies it after every sync and import, so damage is always judged by the skill you use.

## What runs by itself

| Automatic | How |
|---|---|
| Your act and monster level | Read from the game's log, `Client.txt` (only zone and level-up lines; chat is ignored). Entering a zone updates it instantly, no restart. Zones far from your build's level (another character, a high map) are ignored |
| Level-up reminder | When the log shows your character passed your build's level: "import in Path of Building and save" |
| Following Path of Building 2 | Your latest save is loaded within ~2 seconds |
| Gear and skill memory | Refreshed every time a build loads, so the next import's gaps are filled |
| Settings | Dropdowns and checkboxes apply as you change them; typed boxes when you leave them. Only build changes restart the calculator |
| Game data and app updates | On start and every 6 hours (buttons to check now) |
| Start with Windows | Optional; starts minimized |

Still manual, by GGG's rules: the character-sheet numbers (GearPath never reads
your screen) and anything inside the game (GearPath never sends input except one
Ctrl+C per hotkey press, and none at all with the default Ctrl+C mode).

## Your progress and build match

- **Your progress** — **Auto (from the game)** by default, or pick Act 1–4,
  Interludes, Endgame: applies the quest rewards from
  earlier acts (+Life, +Spirit, +resistances), the act's elemental resistance
  penalty, and normal monsters near your level. Pick "Use my build's settings" to
  keep what's saved in the build.
- **Character sheet:** type Life, ES, Fire res and your main skill's DPS from the
  game. The window shows **Build match: 97%** (yours/game for each). Below 95%,
  every card warns that its numbers may be off.

## Item Power

Every rare and magic item gets an **Item Power** score (0–100) in the card's corner,
graded against GGG's own mod data (as extracted by Path of Building), independent
of your build:

- Each mod is matched to the mod it came from, among those that can roll on that
  base. Its **tier** (T1 = best that exists) and its **roll** within the tier's
  range are scored: 75% tier, 25% roll.
- Item Power = the mods' scores added up, against a perfect 6-affix rare.
- **For its level** grades the same mods only against tiers that can exist at the
  item's level, so a great early item still scores well.
- The card tags each mod line with its tier (T1 = best).

An item that's a **Skip** for your build but has Item Power or "for its level" of 55+
gets a **KEEP** tag (strong mods / strong for its level): worth keeping for an alt,
trading or crafting, instead of salvaging. Uniques aren't graded.

## App updates

With **Update GearPath Exile automatically** ticked (the default), the app checks
`updates/latest.json` in github.com/Koulta/GearPath-Exile on start and every 6 hours. When there's a newer version it:

1. downloads the update package and checks its **SHA-256** fingerprint (a corrupted
   or tampered download is refused and nothing changes),
2. checks the package really is GearPath Exile and matches its version number,
3. backs up every file it replaces to `.backup\`, installs, and restarts itself.

Your builds (`builds\`), game data (`pob\`) and settings are never touched. To undo
the last update: `py app_update.py --rollback`. The line under the status shows the
version you're on, and **Check for GearPath update** checks right away.

Developers: `py make_release.py 0.3.1 "What changed"` writes the new package to
`updates\`. Commit and push it (GitHub Desktop) and every copy updates itself.

**New install:** download the code from GitHub (Code → Download ZIP), unzip, and run
`GearPath Exile.bat`. On first start it downloads the game data (about 1,300 files).

## Your build

`builds\KoultaKnight-GearPath.xml` is your Duelist with the Hypnotic Scalpel and
Sword Slash added (the public Path of Building release can't import 1.0 weapons yet).
Support gems aren't in it, so DPS reads lower than in game; % changes still compare
like for like.

## The overlay (recommended)

Double-click **`GearPath Exile.bat`**. The settings window opens:

1. **Your build:** click **Browse…** and pick a text file with your Path of Building
   code (Import/Export Build → Generate → Copy, paste into e.g. `mybuild.txt`) or a
   saved `.xml` build.
2. **Check-item hotkey:** leave it on **Ctrl+C** (default), pick a preset, or type any
   combo such as `Ctrl+Alt+Q`, `Alt+D` or `F3`. Modifiers: Ctrl, Alt, Shift, Win.
   Keys: A–Z, 0–9, F1–F12.
3. **Save and apply.** After about 5 seconds the status says **Ready**. Press
   **Test with sample item** to see a card.

In game, hover an item and press your hotkey. A card appears by your cursor: it fades in,
rises slightly, and its border flares hot and cools to the result's colour (a major upgrade
keeps a slow glow). Turn this off with **Animate the item card** in Settings.

| Grade | When | Colour |
|---|---|---|
| Major upgrade | weighted gain 30% or more | bright gold |
| Strong upgrade | 15–30% | gold |
| Upgrade | 5–15% | bronze |
| Small upgrade | 3–5% | tarnished bronze |
| Sidegrade | within 3% either way, or a mix | bone |
| Skip | a clear loss, or a capped resistance drops | dried red |
| Uncertain | not an upgrade by the numbers, but the item has lines Path of Building can't calculate | steel |

Lines Path of Building can't calculate yet get a **?** tag and a note under them, instead of
silently counting as nothing.

The card's main part is the item's **real lines next to the item you wear**, read from both
items the same way their in-game tooltips show them:

| Mark | Meaning |
|---|---|
| ▲ / ▼ | More / less of that stat than your current item, with "was …" |
| + new | Your current item doesn't have this line |
| − lost (struck out) | Your current item has this line and the new one doesn't |

Weapons list their damage, attack speed and crit at the top; armour lists armour, evasion,
energy shield and block. "Adds X to Y damage" lines on weapons are folded into the damage
rows, as in game. T-tags show each mod's tier.

Under that, **On your character** shows what the swap does to your whole build in Path of
Building, before → after:

| Row | What it answers | From Path of Building |
|---|---|---|
| **Damage** | How fast you kill | DPS |
| **Toughness** | How big a hit you can take | Effective HP: life and energy shield, scaled up by armour, evasion, block and resistances |
| **Sustain** | How fast you heal | Life per second from regeneration, leech and life on hit. The % is the change as a share of your maximum life |

**Resistances** get their own row: every point you gain toward the 75% cap adds 0.5% to the
score (chaos 0.25%), and every point you lose below the cap takes it away. Points above
the cap count for nothing. An item that drops an already-capped resistance below the cap
is always a Skip.

Life and energy shield changes show as a small line under the rows (they're already part
of Toughness), with resistance changes below that.

How the two hotkey modes work:

| Mode | What happens on a key press |
|---|---|
| **Ctrl+C** (default) | You press the game's own copy key. The app doesn't hook the key; it notices the clipboard changed, and if it holds a PoE item it reads it once |
| **Any other key** | The app waits for you to let go of the modifiers, sends one Ctrl+C to the game, then reads the clipboard once |

**Focus and Also value:** choose what the verdict cares about.

| Focus | Damage | Toughness | Sustain |
|---|---|---|---|
| Balanced (default) | 1 | 1 | 0.5 |
| Damage first | 1.5 | 0.5 | 0.25 |
| Survival first | 0.5 | 1.5 | 0.75 |
| Leveling (speed) | 1 | 0.75 | 0.5, plus movement speed |

Up to three **Also value** picks (movement speed, life, ES, armour, evasion, each
resistance or all elemental, hit chance, attack/cast speed, crit, mana, spirit, block)
add weight to those stats and show them on the card. Resistances only count up to
the 75% cap, so overcapping earns nothing.

Verdicts: **Upgrade** if the weighted gain is at least 3%. **Sidegrade** if it gains
something and the result is within 3% either way: a close call, so you decide.
**Skip** only for a clear loss, or if it drops a capped resistance below the cap.

**Reload my build when the file changes** (on by default): save your build in Path
of Building and the app reloads it within a couple of seconds. No need to press
Save and apply.

**Only when Path of Exile 2 is the active window** (on by default) means the app
ignores items copied anywhere else, like a trade site.

Settings are saved in `%APPDATA%\GearPath Exile\settings.json`. If a hotkey is already
used by another program (an Awakened PoE Trade or Exiled Exchange key, say), the status
tells you to pick another.

## Command-line version

1. **Test with the samples:** double-click `run_samples.bat`. You should see four cards.
2. **Check a real item against your build:**
    1. In Path of Building, open your character, go to **Import/Export Build**, click
       **Generate**, then **Copy**. Paste the code into a text file, for example
       `mybuild.txt`.
    2. In game, hover an item and press **Ctrl+C**.
    3. Drag `mybuild.txt` onto `check_item.bat`.

Or from a command prompt in this folder:

```
py gpx.py --build mybuild.txt --item clipboard
py gpx.py --build mybuild.txt --item clipboard --slot "Ring 2"
py gpx.py --build mybuild.txt --item someitem.txt --json
```

`--build` also takes a saved Path of Building `.xml` build.

## Files

| File | What it does |
|---|---|
| `overlay.pyw`, `GearPath Exile.bat` | The overlay: settings window, hotkey and result cards |
| `pob_sync.py` | Sync character: presses Path of Building's own import buttons, checking it's the front window before every input |
| `gpx.py` | The command you run. Decodes your build code, runs the engine, scores the result and prints the card |
| `engine.lua` | Runs Path of Building headless, swaps the item into every valid slot and returns before/after stats. `--serve` keeps it running for the overlay |
| `pob\` | Bundled Path of Building 2 code and game data (MIT licence) |
| `builds\` | Your fixed build |
| `itempower.lua` | Item Power grading |
| `gearpath_patches.lua` | Corrections to Path of Building's new 1.0 data, each following GGG's own data (see the file) |
| `gearpath-db.json`, `export_db.lua` | The game database and the script that builds it |
| `app_update.py`, `version.json`, `make_release.py` | App auto-updater, current version, release builder |
| `update_data.py`, `Update game data.bat` | One-click data refresh from GitHub |
| `HeadlessWrapper.lua` | Lets Path of Building run without its window. Installed copies don't include it, so this one comes from PoB's source |
| `bin\luajit.exe`, `bin\lua51.dll` | LuaJIT, built at the version Path of Building pins |
| `check_item.bat`, `run_samples.bat` | Double-click helpers |
| `samples\` | A small sample Duelist build and four example items |

## What the PoC proved

- **Real PoB numbers work headless.** Swapping an item and recalculating takes
  **6–26 ms** per item once the build is loaded.
- **Cold start is the only slow part:** about 4 seconds to start Path of Building and
  0.4 seconds to load a build. The real overlay keeps it running in the background.

## Known limits

- First Windows run: this was built and tested on Linux, and this package hasn't run on
  Windows yet. If something fails, send the error text.
- The overlay uses plain Windows windows (tkinter) for now; the animated Tauri
  overlay from the mockup comes later. Controller support isn't in yet.
- Build changes in PoB aren't picked up live: press **Save and apply** to reload.
- No Item Power score yet: that needs the auto stat weights (milestone 2).
- Weapon-swap sets are skipped. Three-set Master at Arms builds need a setting for
  which sets count.
- Verdict thresholds are starting values and need tuning.

## Credits and licences

- [Path of Building Community for PoE 2](https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2):
  MIT licence, © David Gowor and contributors. `HeadlessWrapper.lua` comes from its source.
- Game data in `pob\Data` and `gearpath-db.json` is © Grinding Gear Games, as
  extracted by Path of Building. GearPath Exile is free and non-commercial.
- [LuaJIT](https://luajit.org): MIT licence, © Mike Pall (see `bin\LuaJIT-COPYRIGHT.txt`).

This product isn't affiliated with or endorsed by Grinding Gear Games in any way.
