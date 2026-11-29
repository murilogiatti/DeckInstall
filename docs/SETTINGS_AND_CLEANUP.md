# Settings, Components & Cleanup

The **Settings** tab is a single scrolling page organized top-to-bottom into six cards.

## 1. Updates

The **Updates** card checks and updates DeckInstall and the managed components active on your system (in parallel):
- **Check now:** Re-checks installed components and queries GitHub Releases (with ETag caching and a 60 s cooldown). If offline or rate-limited, shows the last known versions; includes a **Release notes** link when an update is available.
- **Update selected:** Updates runtimes first, then updates the AppImage last (verifying SHA-256 against the GitHub Release digest / `SHA256SUMS`), and shows one summary (restarting the updated AppImage is optional on desktop and manual in Gaming Mode).
- **Check once a day when DeckInstall opens:** Runs a silent background check at most once every 24 hours after a successful check and only notifies you via a badge and **See updates** banner — it **never downloads automatically**. You can uncheck it or set `DECKINSTALL_NO_UPDATE_CHECK=1`.

## 2. Components

Shows one row per component with its status and actions (hover over a component name to see what it is for):

- **Proton (UMU-Proton):** Default runtime for Standalone games (downloaded with SHA-512 verification). **Download** installs it when missing; **Remove…** lets you remove any Proton in your user `compatibilitytools.d` folder (never system Protons) and shows which games currently run on it or keep it as their rollback version.
- **Game starter (`umu-run` + Steam Runtime):** Runs Standalone games inside Valve's runtime container outside Steam. If a system `umu-run` is on your `PATH`, DeckInstall uses it before the managed copy.
- **MangoHud:** Performance overlay for Standalone mode (**Download** / **Remove…**).
- **OptiScaler:** Shows package status (downloaded automatically on demand the first time you install OptiScaler on a game; can be removed here).
- **System tools:** Read-only status of optional host tools DeckInstall calls when present:
  - `7z` / `7zz` (unpacks OptiScaler `.7z` packages)
  - `innoextract` (unpacks GOG offline installers directly)
  - `gamemoderun` (enables system performance mode)

> On **SteamOS**, Standalone-only components (`UMU-Proton`, `umu-run`, `MangoHud`) are greyed out with an explanation because SteamOS uses Steam mode exclusively.

## 3. Preferences

- **Theme:** `Auto` (follows your desktop/Qt6 color scheme), `Dark`, or `Light`.
- **Language:** Lists every translation `*.json` file in `locales/` (English and Brazilian Portuguese bundled). Takes effect on next restart.
- **Interface size:** `Automatic` (125% in SteamOS Gaming Mode so text and buttons stay touch-friendly on the Deck, never leaked to child games), `100%`, or `125%`.
- **Default FPS cap for new games:** Pre-fills the frame cap on new installations.
- **SteamGridDB API key:** Optional key used by **Artwork** and **Fetch missing artwork** in the Library. Stored privately at `~/.config/DeckInstall/steamgriddb.key` with `0600` permissions and stripped from child game environments.

## 4. System

- **Steam installation & Steam account:** Shows the active Steam root (native or Flatpak) with **Re-detect Steam** (override with `DECKINSTALL_STEAM_ROOT` if you have multiple Steams). When more than one Steam account exists, a **Steam account** selector lets you choose which account receives shortcuts and artwork.
- **Hardware summary:** One-line CPU/GPU/driver summary (hover for full details including Mesa/NVIDIA driver versions).
- **About & Copy diagnostics:** Opens the About dialog or copies a masked `--doctor --share` report to your clipboard for bug reports.

## 5. Cleanup Candidates

The **Cleanup Candidates** card shows disk space used by Wine prefixes and runtimes and scans managed libraries and recognized gaming folders for leftovers.

### Filter Groups
Results are organized into **4 filter pills** (sorted largest first; click any column header to sort):
- **Games** *(checked by default)* — Empty game folders, orphan Steam `compatdata`, orphan `shadercache`, orphan `.desktop` files, caches/logs of removed games, verified imported save backups, duplicate save snapshots, and inspection-only unregistered game folders/prefixes.
- **Other launchers' leftovers** *(checked by default)* — Unused external prefixes (suppressed automatically if any external launcher scan fails, so active prefixes are never misclassified).
- **Runtimes** *(unchecked by default)* — Older managed Proton/runtime builds not in use and not kept for rollback, plus leftover runtime download/extract workspaces.
- **Game caches and logs** *(unchecked by default)* — Regenerable runtime data (prefix temp/caches), Steam logs, GPU shader cache, app cache, and trash.

### Actions & Safety Guarantees
- **Scan Now:** Scans all groups; with Steam, attempts to import saves from external prefixes into matching Steam shortcuts first (when no Wine game is running) so more prefixes can be cleaned safely.
- **Select All in Filter / Deselect All in Filter** and right-click context menu (**Open folder**, **Backup saves (.zip)**).
- **1-Click Safe Clean:** Removes only verified safe candidates inside the active filter (never inspection-only items or prefixes with unvalidated saves).
- **Delete Selected:** Removes checked items; if a selected prefix has unvalidated saves, prompts you with **Backup saves (.zip) & Delete** or **Delete anyway**.
- Every deletion **re-validates** each candidate under file locks (`cleanup.lock` / Steam transaction lock) immediately before deleting.

## 6. Remove DeckInstall from This PC

Opens a dialog where you choose which parts to remove (managed runtimes, caches, logs, settings, and Flatpak Steam overrides). For root-level changes (installed system packages or the `/etc/apparmor.d/bwrap` profile), it lists the exact undo commands recorded in `system-changes.json`. The AppImage file itself is left for you to delete manually.

**Your games and saves are never deleted.**
