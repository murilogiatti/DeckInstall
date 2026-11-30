# Settings, components and cleanup

The **Settings** tab is one scrolling page with six sections, from top to bottom. Use the jump buttons at the top (**Updates and Components**, **Preferences and System**, **Cleanup**) to skip straight to a section on the Steam Deck.

![DeckInstall Settings tab](screenshots/settings.png)

## 1. Updates

This section checks for updates to DeckInstall and to the components you use. The checks run in parallel.

- **Check now** looks at your installed components and asks GitHub Releases for new versions. It uses ETag caching and waits at least 60 seconds between checks. If you're offline or rate-limited, it shows the last versions it knew about. When an update is available, there's a **Release notes** link.
- **Update selected** updates the runtimes first and the AppImage last. The AppImage is checked with SHA-256 against the GitHub Release digest or `SHA256SUMS`. At the end you get one summary. On the desktop you can restart into the new AppImage or skip that. In Gaming Mode you restart it yourself.
- **Check once a day when DeckInstall opens** runs a quiet check in the background, at most once every 24 hours after a successful check. If something's new, you see a badge and a **See updates** banner. It never downloads anything by itself. To turn it off, untick the box or set `DECKINSTALL_NO_UPDATE_CHECK=1`.

## 2. Components

Each component has its own row with its status and buttons. Hover over a name to see what it's for.

- **Proton (UMU-Proton)** is the default runtime for Standalone games, downloaded with SHA-512 verification. **Download** installs it if it's missing. **Remove…** can remove any Proton in your user `compatibilitytools.d` folder, but never system Protons. It shows which games use that Proton now or keep it as their rollback version.
- **umu-run (+ Steam Runtime)** runs Standalone games inside Valve's runtime container without Steam. If you have a system `umu-run` on your `PATH`, DeckInstall uses that one instead of its own copy.
- **MangoHud** is the performance overlay for Standalone mode. It has **Download** and **Remove…** buttons.
- **OptiScaler** shows the package status. DeckInstall downloads it the first time you add OptiScaler to a game, and you can remove it here.
- **System tools** shows optional tools on your system that DeckInstall uses when it finds them. You can't change them here.
  - `7z` / `7zz` unpacks OptiScaler `.7z` packages.
  - `innoextract` unpacks GOG offline installers directly.
  - `gamemoderun` turns on system performance mode.

> SteamOS only uses Steam mode, so the Standalone components (`UMU-Proton`, `umu-run`, `MangoHud`) are greyed out there with a short explanation.

## 3. Preferences

- **Theme** can be `Auto` (follows your desktop or Qt6 color scheme), `Dark` or `Light`.
- **Language** lists every translation `*.json` file in `locales/`. English and Brazilian Portuguese come built in. The change applies after a restart.
- **Interface size** can be `Automatic`, `100%` or `125%`. Automatic uses 125% in SteamOS Gaming Mode so text and buttons are easy to tap on the Deck. Games you launch don't inherit this scaling.
- **Default FPS cap for new games** sets the starting FPS cap for new installs.
- **SteamGridDB API key** is optional. **Artwork** and **Fetch missing artwork** in the Library need it. It's saved at `~/.config/DeckInstall/steamgriddb.key` with `0600` permissions, and games you launch never see it.

## 4. System

- **Steam installation and account.** Shows which Steam DeckInstall is using (native or Flatpak). **Re-detect Steam** looks again. If you have more than one Steam, set `DECKINSTALL_STEAM_ROOT` to pick one. If there's more than one Steam account, a **Steam account** menu lets you choose which one gets shortcuts and artwork.
- **Hardware.** A one-line CPU, GPU and driver summary. Hover over it for the full details, including Mesa or NVIDIA driver versions.
- **About and Copy diagnostics.** Opens the About dialog, or copies a masked `--doctor --share` report to your clipboard for bug reports.

## 5. Cleanup candidates

This section shows how much space Wine prefixes and runtimes use. It also scans your libraries and known gaming folders for leftover files.

### Filter groups

Results are split into 4 groups, each with its own filter button. The biggest items come first, and you can click any column header to sort.

| Group | Selected by default | What it finds |
|---|---|---|
| Games | Yes | Empty game folders, orphaned Steam `compatdata`, orphaned `shadercache`, orphaned `.desktop` files, caches and logs of removed games, verified imported save backups, duplicate save snapshots, and game folders or prefixes that aren't registered (shown for inspection only). |
| Other launchers' leftovers | Yes | Prefixes from other launchers that nothing uses. If scanning any launcher fails, this group is left empty so a prefix in use is never marked as unused. |
| Runtimes | No | Older Proton or runtime builds that no game uses and that aren't kept for rollback, plus leftover download and unpack folders. |
| Game caches and logs | No | Data that gets recreated anyway: prefix temp files and caches, Steam logs, GPU shader cache, app cache and trash. |

### Buttons and safety

- **Scan Now** scans every group. If you use Steam and no Wine game is running, it first tries to copy saves from other launchers' prefixes into the matching Steam shortcuts. That way more prefixes can be removed safely.
- **Select All in Filter** and **Deselect All in Filter** tick or untick everything in the current group. Right-click an item for **Open folder** or **Backup saves (.zip)**.
- **1-Click Safe Clean** removes only items in the current group that are verified as safe. It skips inspection-only items and prefixes whose saves haven't been checked.
- **Delete Selected** removes the items you ticked. If one of them is a prefix with unchecked saves, it asks you to pick **Backup saves (.zip) & Delete** or **Delete anyway**.

Right before deleting, DeckInstall checks each item again while holding file locks (`cleanup.lock` and the Steam transaction lock).

## 6. Remove DeckInstall from this PC

This opens a dialog where you choose what to remove: managed runtimes, caches, logs, settings and Flatpak Steam overrides. For changes that needed root, such as installed system packages or the `/etc/apparmor.d/bwrap` profile, it shows the exact commands to undo them. Those commands were recorded in `system-changes.json`. The AppImage file stays, so delete it yourself when you're done.

Your games and saves are never deleted.
