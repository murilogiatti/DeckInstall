![DeckInstall Banner](assets/hero_banner.jpg)

# DeckInstall

DeckInstall is a Qt6 app that installs, runs and maintains Windows games on desktop Linux and SteamOS. It works on the Steam Deck, Steam Machines and regular Linux PCs.

Every game runs in one of two modes:

- In Steam mode, DeckInstall installs the game, links its Wine prefix and adds a Steam shortcut. Steam then runs the game with its own Proton and overlay.
- In Standalone mode, DeckInstall runs the game itself with `umu-run` and UMU-Proton. You start it from the Library, the application menu or the desktop. Steam is not needed.

You can switch a game to the other mode at any time in **Configure**.

**Current version:** `0.44.0`

## Screenshots

| Library (List view) | Library (Covers view) |
|---|---|
| ![DeckInstall Library list view](docs/screenshots/library_list.png) | ![DeckInstall Library covers view](docs/screenshots/library_grid.png) |

| Install game | LAN / Tailscale Save Sync |
|---|---|
| ![DeckInstall Install game tab](docs/screenshots/install_game.png) | ![DeckInstall LAN Save Sync dialog](docs/screenshots/lan_sync.png) |

| Saves | Settings (Updates and Components) |
|---|---|
| ![DeckInstall Saves tab](docs/screenshots/saves.png) | ![DeckInstall Settings tab](docs/screenshots/settings.png) |

## Quick start (AppImage)

1. Download `DeckInstall-0.44.0-x86_64.AppImage` from [GitHub Releases](https://github.com/murilogiatti/DeckInstall/releases).
2. Open a terminal in the download folder and run:

```bash
chmod +x DeckInstall-0.44.0-x86_64.AppImage
./DeckInstall-0.44.0-x86_64.AppImage --version
QT_QPA_PLATFORM=offscreen ./DeckInstall-0.44.0-x86_64.AppImage --smoke-test
./DeckInstall-0.44.0-x86_64.AppImage
```

The first command makes the file executable. The next two are optional checks: `--version` prints the version and `--smoke-test` starts the app without a window to confirm it loads. The last command opens DeckInstall.

New to DeckInstall? Read [Getting started](docs/GETTING_STARTED.md) next. It walks you through your first game in a few minutes.

### Verify the download

Each release comes with a `SHA256SUMS` file and a Sigstore build provenance. No signing key is stored anywhere.

```bash
sha256sum -c SHA256SUMS
gh attestation verify DeckInstall-0.44.0-x86_64.AppImage --repo murilogiatti/DeckInstall
```

The built-in updater only downloads from this repository's GitHub Releases over HTTPS. It checks the SHA-256 against the GitHub Release digest, or against `SHA256SUMS` if the digest is missing.

## Guides

| Guide | What it covers |
|---|---|
| [Getting started](docs/GETTING_STARTED.md) | Download the AppImage, pick Steam or Standalone mode, install your first game and find your way around the four tabs. |
| [Library and bulk actions](docs/LIBRARY.md) | List and Covers views, columns, search and filters, favorites, Play/Stop, artwork, moving and uninstalling, and Proton or OptiScaler changes for many games at once. |
| [Installing and adopting games](docs/INSTALL_AND_ADOPT.md) | The 3-step Install game flow, Scan Folders, supported Windows installers (GOG, repacks, Inno/NSIS/MSI), which options a new install inherits, and the Adopt games wizard. |
| [Configure Game and prefix tools](docs/CONFIGURE_GAME.md) | The Mode and Executable header, Proton and rollback, GPU/PRIME, FPS cap, launch options, OptiScaler, switching modes, Winetricks, Wine tools and before/after commands. |
| [Save sync and backups](docs/SAVE_SYNC.md) | Automatic save snapshots, direct LAN or Tailscale sync with a 6-digit code, folder sync (Syncthing, rclone, rsync, SFTP), conflicts, shared microSD cards and Ludusavi. |
| [Settings, components and cleanup](docs/SETTINGS_AND_CLEANUP.md) | The Settings jump bar, updates, components (Proton, `umu-run`, MangoHud, OptiScaler, system tools), preferences, cleanup and how to remove DeckInstall. |
| [Troubleshooting](docs/TROUBLESHOOTING.md) | `--doctor --share`, FUSE, Flatpak Steam access, `bwrap` user namespaces, run logs, interrupted moves or adoptions, and turning off update checks. |

## Features

### Library and interface

DeckInstall has four tabs: **Library**, **Install game**, **Saves** and **Settings**. Press `Ctrl+Tab` or `Ctrl+Shift+Tab` to switch tabs, and `Ctrl+F` to jump to search.

The Library shows your games as a sortable list (size, runner, graphics API, engine, executable) or as a Steam-style cover grid. You can filter by source (`All`, `Steam`, `Standalone`, `External`) and mark favorites with `★`. Every action sits in a visible row of buttons, so there are no hidden right-click menus to discover.

The **Play** button works like Steam's. It shows *Loading…* while the game starts and *Stop* while it runs. Closing DeckInstall never kills a running game. When the user `systemd` manager is available, each game runs in its own scope, so an out-of-memory kill only stops the game.

On the Steam Deck, Gaming Mode gets 125% scaling automatically, and the games you launch don't inherit it. Touch scrolling works, and messages show up as bars that don't block the window. Only one DeckInstall window runs at a time. Opening it again brings the existing window to the front.

### Installing, adopting and moving games

DeckInstall handles extracted folders, GOG offline installers (through `innoextract`), FitGirl and DODI repacks, Inno Setup, NSIS, MSI and InstallShield. Repacks run in a throwaway prefix that only sees three Wine drives: `C:`, the installer folder (`I:`) and the library (`D:`). Only Windows games are supported. Native Linux binaries and installers are not.

**Scan Folders…** lets you choose where DeckInstall looks for games. Your changes are saved right away, and the Library rescans once when you close the dialog.

A new install starts with your general preferences from the last install: FPS cap, GameMode, MangoHud, GPU/PRIME and shader cache. Per-game compatibility workarounds and DLL overrides are never carried over, so a fix for one game can't break the next one.

Each disk gets its own library under `~/DeckInstall` or `<disk>/DeckInstall`, with `Games`, `Prefixes` and `Caches` folders and relative `.deckinstall.json` manifests. That means you can move a microSD card between a Steam Deck and another Linux PC or Steam Machine. On `exFAT` and `NTFS` disks, Wine prefixes stay on internal storage.

You can adopt games from Hydra, Heroic, Lutris, Bottles, UMU, Steam shortcuts or loose folders. DeckInstall takes a save snapshot before the move and keeps a crash journal on disk. Moves between disks flush the target filesystem (`syncfs`) before the source is removed. Uninstall follows the game's manifest and never deletes a prefix that another game also uses.

### Proton, launch options and OptiScaler

UMU-Proton is the default. Builds are verified with SHA-512, and **Use previous version** rolls back in one click. You can also change Proton for many games at once.

The **Configure** dialog opens with a header that shows the game's **Mode** and **Executable**, so you always know how it runs. Below it you'll find Proton, GPU/PRIME offload, FPS cap, per-game shader cache (on by default), Valve and UMU fixes, OptiScaler, Winetricks (through `umu-run winetricks`), running helper `.exe` files in the prefix, before/after commands and run logs. Standalone games keep their last 5 run logs.

OptiScaler adds DLSS, FSR or XeSS to supported games. It rolls back on its own if something fails and avoids proxy DLL clashes.

Edits to Steam's `shortcuts.vdf` and `config.vdf` are locked with `flock`, backed up and protected against duplicates. In Gaming Mode they wait in a queue on disk and apply once Steam closes.

### Saves and sync

Save snapshots are taken before risky actions and after play sessions. They are deduplicated by content, paths under `$HOME` are strictly checked, and a safety snapshot is taken before every restore.

There are two ways to keep saves in sync between devices:

- Direct sync with **Saves > Sync on LAN…**. Open the window on both devices, click **Start sharing** on one and **Connect and sync** on the other, then type the 6-digit code. The connection uses TLS 1.3 and works on your Wi-Fi or over Tailscale. Nothing extra needs to be installed, and the temporary server only runs while the window is open.
- Folder sync with **Saves > Sync with a folder…**. Each revision is stored as its own ZIP under `<game>/revs/`, which works well with Syncthing, rclone, rsync and SFTP.

Either way, sync never overwrites saves you made offline. Conflicts are shown clearly, with *Skip* as the default. Shared microSD cards get a sync base per device, and you can import and export Ludusavi backups. See [Save sync and backups](docs/SAVE_SYNC.md) for step-by-step instructions.

### Streaming to another screen

Steam mode games are regular Steam shortcuts, so Steam Remote Play and Steam Link can stream them like any other game in your Steam library.

For Standalone games, or if you prefer Sunshine and Moonlight, DeckInstall includes a streaming helper. It detects Sunshine (or its fork Apollo) and Moonlight, whether they're installed natively or as Flatpaks, and can add your games to Sunshine's `apps.json`. It only changes entries it created itself, keeps all your other Sunshine apps exactly as they are, and saves a backup to `apps.json.bak` before writing. In v0.44.0 the helper is part of the core and doesn't have its own button yet.

### Settings and maintenance

The top of the **Settings** tab has a jump bar with three buttons: **Updates and Components**, **Preferences and System**, and **Cleanup**. Click one to scroll straight to that section.

In **Cleanup**, select an item and use the visible **Open folder** button to look at it, or **Backup saves (.zip)** to keep its saves before you remove anything.

`--doctor` checks your OS, FUSE, GPU, `bwrap` user namespaces, Steam installs (native and Flatpak), runtimes and libraries. Add `--json` for machine-readable output or `--share` to mask personal data before posting it in an issue.

**Settings > Remove DeckInstall from this PC…** removes runtimes, caches and recorded system changes. Your games and saves stay where they are.

## Translating DeckInstall

English (`en`) is the main language. To add a translation:

1. Copy [`src/deckinstall/locales/en.json`](src/deckinstall/locales/en.json) to `src/deckinstall/locales/<locale>.json`, for example `es.json`, `fr.json` or `de.json`.
2. Translate the values. Keep every `{placeholder}` exactly as it is.
3. Restart DeckInstall. It finds new `*.json` files in `locales/` and lists them in **Settings > Preferences > Language**.

## Local development

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
python main.py
```

Run the tests, linter and type checks:

```bash
QT_QPA_PLATFORM=offscreen PYTHONPATH=src python3 -W error::ResourceWarning -m pytest -q -n auto -W error::ResourceWarning
ruff check .
mypy src
```

## Building the AppImage (GitHub Actions)

Every push to `main` runs the full test suite on Python 3.10 to 3.13, plus `ruff` and `mypy`. When `VERSION` changes, CI also builds the AppImage with Nuitka (`--require-hashes`), smoke-tests it in Ubuntu 24.04, Fedora and Arch containers, and stores the artifact. Pushing a tag that matches `VERSION` (for example `v0.44.0`) verifies checksums, signs the build provenance with Sigstore and publishes the GitHub Release.

## License

Released under the [MIT License](LICENSE).
