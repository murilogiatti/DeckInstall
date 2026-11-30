![DeckInstall Banner](assets/hero_banner.jpg)

# DeckInstall

DeckInstall is a Qt6 app that installs, runs and maintains Windows games on desktop Linux and SteamOS.

Each game runs in one of two modes:

- In Steam mode, DeckInstall installs the game, links its prefix and adds a Steam shortcut. Steam then runs it with its own Proton and overlay.
- In Standalone mode, DeckInstall runs the game itself with `umu-run` and UMU-Proton. You can start it from the Library, the application menu or the desktop. Steam is not needed.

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

## Guides

| Guide | What it covers |
|---|---|
| [Getting started](docs/GETTING_STARTED.md) | Download the AppImage, pick Steam or Standalone mode, and run your first game. |
| [Library and bulk actions](docs/LIBRARY.md) | List and Covers views, columns, search and filters, favorites, Play/Stop, artwork, moving and uninstalling, and Proton or OptiScaler changes for many games at once. |
| [Installing and adopting games](docs/INSTALL_AND_ADOPT.md) | The 3-step Install game flow, Scan Folders, supported Windows installers (GOG, repacks, Inno/NSIS/MSI), install options and the Adopt games wizard. |
| [Configure Game and prefix tools](docs/CONFIGURE_GAME.md) | Proton and rollback, GPU/PRIME, FPS cap, launch options, OptiScaler, switching modes, Winetricks, Wine tools and before/after commands. |
| [Save sync and backups](docs/SAVE_SYNC.md) | Automatic save snapshots, syncing saves between a Steam Deck and a PC (Syncthing, rclone, rsync, SFTP), conflicts, shared microSD cards and Ludusavi. |
| [Settings, components and cleanup](docs/SETTINGS_AND_CLEANUP.md) | Updates, components (Proton, `umu-run`, MangoHud, OptiScaler, system tools), preferences, cleanup and how to remove DeckInstall. |
| [Troubleshooting](docs/TROUBLESHOOTING.md) | `--doctor --share`, FUSE, Flatpak Steam access, `bwrap` user namespaces, run logs, interrupted moves or adoptions, and turning off update checks. |

## Quick start (AppImage)

Download `DeckInstall-0.44.0-x86_64.AppImage` from [GitHub Releases](https://github.com/murilogiatti/DeckInstall/releases), then run:

```bash
chmod +x DeckInstall-0.44.0-x86_64.AppImage
./DeckInstall-0.44.0-x86_64.AppImage --version
QT_QPA_PLATFORM=offscreen ./DeckInstall-0.44.0-x86_64.AppImage --smoke-test
./DeckInstall-0.44.0-x86_64.AppImage
```

### Verify the download

Each release comes with a `SHA256SUMS` file and a Sigstore build provenance. No signing key is stored anywhere.

```bash
sha256sum -c SHA256SUMS
gh attestation verify DeckInstall-0.44.0-x86_64.AppImage --repo murilogiatti/DeckInstall
```

The built-in updater only downloads from this repository's GitHub Releases over HTTPS. It checks the SHA-256 against the GitHub Release digest, or against `SHA256SUMS` if the digest is missing.

## Features

### Library and interface

- The app has four tabs: Library, Install game, Saves and Settings. `Ctrl+Tab` and `Ctrl+Shift+Tab` switch tabs, and `Ctrl+F` jumps to search.
- The Library has a sortable list (size, runner, graphics API, engine, executable) and a Steam-style cover grid. You can filter by source (`All`, `Steam`, `Standalone`, `External`) and mark favorites (`★`).
- On the Steam Deck, Gaming Mode gets 125% scaling automatically. Games you launch don't inherit it. Touch scrolling works, and messages show up as bars that don't block the window.
- Only one DeckInstall window runs at a time. Opening it again brings the existing window to the front.
- The Play button works like Steam's. It shows *Loading…* while the game starts and *Stop* while it runs. Closing DeckInstall never kills a running game. When the user `systemd` manager is available, each game runs in its own scope, so an out-of-memory kill only stops the game.

### Installing, adopting and moving games

- DeckInstall handles extracted folders, GOG offline installers (through `innoextract`), FitGirl and DODI repacks, Inno Setup, NSIS, MSI and InstallShield. Repacks run in a throwaway prefix that only sees three Wine drives: `C:`, the installer folder (`I:`) and the library (`D:`). Only Windows games are supported. Native Linux binaries and installers are not.
- Each disk gets its own library under `~/DeckInstall` or `<disk>/DeckInstall`, with `Games`, `Prefixes` and `Caches` folders and relative `.deckinstall.json` manifests. You can move a microSD card between a Steam Deck and another Linux PC or Steam Machine. On `exFAT` and `NTFS` disks, Wine prefixes stay on internal storage.
- You can adopt games from Hydra, Heroic, Lutris, Bottles, UMU, Steam shortcuts or loose folders. DeckInstall takes a save snapshot before the move and keeps a crash journal on disk.
- Moves between disks flush the target filesystem (`syncfs`) before the source is removed, and a recovery journal is kept. Uninstall follows the game's manifest and never deletes a prefix that another game also uses.

### Proton, launch options and OptiScaler

- UMU-Proton is the default. Builds are verified with SHA-512, and **Use previous version** rolls back in one click. You can also change Proton for many games at once.
- The Configure Game dialog covers Proton, GPU/PRIME offload, FPS cap, per-game shader cache (on by default), Valve and UMU fixes, OptiScaler, Winetricks (through `umu-run winetricks`), running helper `.exe` files in the prefix, before/after commands and run logs. Standalone games keep their last 5 run logs.
- OptiScaler adds DLSS, FSR or XeSS. It rolls back on its own if something fails and avoids proxy DLL clashes.
- Edits to Steam's `shortcuts.vdf` and `config.vdf` are locked with `flock`, backed up and protected against duplicates. In Gaming Mode they wait in a queue on disk and apply once Steam closes.

### Saves, sync and maintenance

- Save snapshots are taken before risky actions and after play sessions. They are deduplicated by content. Paths under `$HOME` are strictly checked, and a safety snapshot is taken before every restore.
- Save Sync stores each revision as its own ZIP under `<game>/revs/`, so it works with Syncthing, rclone, rsync and SFTP. You can also sync directly over your Wi-Fi or Tailscale with **Saves > Sync on LAN…** using TLS 1.3 and a 6-digit code, with no extra tools installed. It never overwrites saves you made offline. Conflicts are shown clearly, with *Skip* as the default. Shared microSD cards get a sync base per device. You can also import and export Ludusavi backups.
- `--doctor` checks your OS, FUSE, GPU, `bwrap` user namespaces, Steam installs (native and Flatpak), runtimes and libraries. Add `--json` for machine-readable output or `--share` to mask personal data.
- **Settings > Remove DeckInstall from this PC** removes runtimes, caches and recorded system changes. Your games and saves stay where they are.

## Translating DeckInstall

English (`en`) is the main language. To add a translation:

1. Copy [`src/deckinstall/locales/en.json`](src/deckinstall/locales/en.json) to `src/deckinstall/locales/<locale>.json`, for example `es.json`, `fr.json` or `de.json`.
2. Translate the values. Keep every `{placeholder}` exactly as it is.
3. DeckInstall finds new `*.json` files in `locales/` and lists them in **Settings > Preferences > Language**.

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
