# Library & Bulk Actions

DeckInstall always opens on the **Library** tab, showing your managed games (Steam mode and Standalone mode), existing Steam non-Steam shortcuts, and games detected from external launchers.

## 1. List View vs Covers View

Use the **List** and **Covers** buttons at the top right of the Library to switch between:

- **List view (sortable table):**
  - Columns in order: **Name** (favorites show `★`), **Source** (`Steam`, `Standalone`, or external launcher name), **Proton / Runner**, **Graphics** (DirectX 8–12, Vulkan, OpenGL, DirectDraw, Glide — read statically from game binaries without launching), **Engine** (Unity, Unreal 1–5, Godot, RE Engine, Frostbite, Creation, Source 2, RPG Maker, etc., with version when present), **Size**, and **Executable**.
  - Click any column header to sort. Hovering over a game's name shows its recorded play time (for games launched by DeckInstall).
- **Covers view (Steam-style covers):**
  - Displays portrait covers loaded from artwork already on disk (with initials tiles when no cover is cached yet).
  - Clicking a cover selects the game for every action in the row below, and pressing `Delete` triggers **Uninstall** just like in List view.
  - Double-clicking a row opens **Configure**.

## 2. Search, Filters & Keyboard Shortcuts

- **Search (`Ctrl+F`):** Filters the Library instantly across all columns (name, source, runner, graphics, engine, path). Use **Clear filters** to reset search and active pills.
- **Source filter pills:** `All`, `Steam`, `Standalone`, `External`, and `★ Favorites`.
- **Tab navigation:** `Ctrl+Tab` / `Ctrl+Shift+Tab` cycles across **Library**, **Install game**, **Saves**, and **Settings**.
- **Unavailable games:** Games stored on an unmounted microSD or USB disk are listed in a notice banner above the Library until the disk is mounted again.
- **Refresh button:** Re-scans Steam shortcuts, DeckInstall libraries, and external launchers.

## 3. Actions for the Selected Game

The row under the list/grid shows every action available for the currently selected game (no hidden context menus):

| Action | What it does |
|---|---|
| **Play / Stop** | Starts the game like Steam (*Loading…* while starting, *Stop* while running). Multiple games can run at once; closing DeckInstall never closes a running game. Warns before starting if total free RAM + swap is under 8 GiB (*Cancel* is the default). |
| **Configure** | Opens the unified [Configure Game](CONFIGURE_GAME.md) dialog (Proton, GPU, FPS cap, launch options, OptiScaler, files, mode, prefix tools, logs). |
| **★ Favorite** | Pins/unpins the game for the `★ Favorites` filter. |
| **Artwork** | Fetches SteamGridDB artwork (covers, heroes, logos) for the selected game (requires a SteamGridDB API key in **Settings → Preferences**). |
| **Move to another disk…** | Moves the game (and its prefix/cache when the destination filesystem supports Linux permissions) to another DeckInstall library on microSD/USB, with a pre-move save snapshot, `syncfs` durability, and a crash recovery journal. |
| **Uninstall** | For managed games, follows the `.deckinstall.json` manifest and shows each item (game files, prefix, save snapshot, Steam link, menu/desktop shortcuts, artwork, OptiScaler, cache, logs) with the disk space it frees — never deleting a prefix shared with another game. For standalone Steam shortcuts, removes the shortcut. |

For **External** games (detected from Heroic, Lutris, Bottles, Hydra, UMU), DeckInstall instead offers:
- **Add to Steam** — Creates a Steam shortcut for that game (warns if Steam already has a shortcut pointing to it).
- **Import Saves to…** — Copies saves from the external game's Wine prefix into a Steam or Standalone game prefix.

## 4. All Games at Once (Bulk Actions)

Below the Library card, the **All games at once** card provides batch operations:

- **Proton of several games…** — View and update Proton versions across DeckInstall games and Steam shortcuts in one pass (or switch them back to **Default**).
- **OptiScaler in several games…** — Install, update, or remove OptiScaler across DeckInstall games, Steam shortcuts, and Steam library games with automatic compatibility checks (in Desktop Mode, Steam closes and reopens once; in Gaming Mode, Steam edits are queued until Steam closes).
- **Fetch missing artwork** — Downloads missing covers, banners, and logos via SteamGridDB for games that do not have complete artwork on disk yet.
