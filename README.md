<picture>
  <source media="(prefers-color-scheme: light)" srcset="assets/brand/banner-light.svg">
  <img alt="home2play — Your Windows games, at home on Linux." src="assets/brand/banner-dark.svg">
</picture>

# DeckInstall

DeckInstall is a Qt6 app that installs, runs and maintains Windows games on desktop Linux and SteamOS. It works on the Steam Deck, Steam Machines and regular Linux PCs.

Every game runs in one of two modes:

- In Steam mode, DeckInstall installs the game, links its Wine prefix and adds a Steam shortcut. Steam then runs the game with its own Proton and overlay.
- In Standalone mode, DeckInstall runs the game itself with `umu-run` and UMU-Proton. You start it from the Library, the application menu or the desktop. Steam is not needed.

You can switch a game to the other mode at any time in **Configure**.

**Current version:** `0.51.0`

## Screenshots

| Library (List view) | Library (Covers view) |
|---|---|
| ![DeckInstall Library list view](docs/screenshots/library_list.png) | ![DeckInstall Library covers view](docs/screenshots/library_grid.png) |

| Install game | LAN / Tailscale Save Sync |
|---|---|
| ![DeckInstall Install game tab](docs/screenshots/install_game.png) | ![DeckInstall Save Sync review after a LAN exchange](docs/screenshots/lan_step5_pc_review.png) |

| Saves | Settings (Updates and Components) |
|---|---|
| ![DeckInstall Saves tab](docs/screenshots/saves.png) | ![DeckInstall Settings tab](docs/screenshots/settings.png) |

| Configure a game | Adopt games from other launchers |
|---|---|
| ![DeckInstall Configure Game dialog](docs/screenshots/configure_game.png) | ![DeckInstall Adopt games wizard](docs/screenshots/adopt_games.png) |

Step-by-step pairing and save sync between a PC and a Steam Deck, with screenshots: [Save sync and backups](docs/SAVE_SYNC.md#option-a-direct-lan-or-tailscale-sync-step-by-step).

## Quick start (AppImage)

1. Download `DeckInstall-<version>-x86_64.AppImage` from [GitHub Releases](https://github.com/murilogiatti/home2play/releases).
2. Open a terminal in the download folder and run (set `VERSION` to the one you downloaded):

```bash
VERSION=0.51.0
chmod +x "DeckInstall-$VERSION-x86_64.AppImage"
"./DeckInstall-$VERSION-x86_64.AppImage" --version
QT_QPA_PLATFORM=offscreen "./DeckInstall-$VERSION-x86_64.AppImage" --smoke-test
"./DeckInstall-$VERSION-x86_64.AppImage"
```

After setting the version, the first command makes the file executable. The next two are optional checks: `--version` prints the version and `--smoke-test` starts the app without a window to confirm it loads. The last command opens DeckInstall.

New to DeckInstall? Read [Getting started](docs/GETTING_STARTED.md) next. It walks you through your first game in a few minutes.

### Verify the download

Releases include `SHA256SUMS`, its Ed25519 signature `SHA256SUMS.sig`, and Sigstore build provenance. New releases also include `release.json` and `release.json.sig`. The signed manifest records the version, filename, architecture, and SHA-256 of each AppImage.

```bash
echo "release ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAICzxaLnAqYnH2TJe2bgkF3G5f4dcXa/Vv1W4XvGGmIrF" > allowed_signers
ssh-keygen -Y verify -f allowed_signers -I release -n deckinstall-release -s SHA256SUMS.sig < SHA256SUMS
sha256sum -c SHA256SUMS
gh attestation verify "DeckInstall-$VERSION-x86_64.AppImage" --repo murilogiatti/home2play
```

If the release includes `release.json`, verify it with the same public key and namespace.

```bash
ssh-keygen -Y verify -f allowed_signers -I release -n deckinstall-release -s release.json.sig < release.json
```

Compare the manifest's version with the release tag (without `v`), and check that the entry for your AppImage matches its architecture and the output of `sha256sum` for that file.

The built-in updater downloads from this repository's GitHub Releases over HTTPS. It accepts tags in `MAJOR.MINOR.PATCH` form with an optional leading `v`. Before replacing the AppImage, it verifies the manifest signature itself (the same check as `ssh-keygen -Y verify`, done with its bundled OpenSSL; `ssh-keygen` is not needed), requires a version that matches the tag and is newer than the running app, and checks the architecture and SHA-256. In-app upgrades are supported from DeckInstall 0.48.0 onward and require both manifest files.

## Guides

| Guide | What it covers |
|---|---|
| [Getting started](docs/GETTING_STARTED.md) | Download the AppImage, pick Steam or Standalone mode, install your first game and find your way around the four tabs. |
| [Library and bulk actions](docs/LIBRARY.md) | List and Covers views, columns, search and filters, favorites, Play/Stop, artwork, moving and uninstalling, and Proton or OptiScaler changes for many games at once. |
| [Installing and adopting games](docs/INSTALL_AND_ADOPT.md) | The 3-step Install game flow, Scan Folders, supported Windows installers (GOG, repacks, Inno/NSIS/MSI), which options a new install inherits, and the Adopt games wizard. |
| [Configure Game and prefix tools](docs/CONFIGURE_GAME.md) | The Mode and Executable header, Proton and rollback, launch options, OptiScaler, switching modes, Winetricks and Wine tools. |
| [Save sync and backups](docs/SAVE_SYNC.md) | Automatic save snapshots, direct LAN or Tailscale sync with saved pairings, folder sync (Syncthing, rclone, rsync, SFTP), conflicts, shared microSD cards and Ludusavi. |
| [Settings, components and cleanup](docs/SETTINGS_AND_CLEANUP.md) | Updates, components (Proton, `umu-run`, MangoHud, OptiScaler, system tools), preferences, cleanup and how to remove DeckInstall. |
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

A new install starts with your general preferences from the last install: MangoHud and shader cache. Per-game compatibility workarounds and DLL overrides are never carried over, so a fix for one game can't break the next one.

New libraries live under `~/home2play` or `<disk>/home2play`, with `Games`, `Prefixes` and `Caches` folders and relative `.deckinstall.json` manifests. Existing `DeckInstall` libraries stay in place and are reused. You can move a microSD card between a Steam Deck and another Linux PC or Steam Machine. On `exFAT` and `NTFS` disks, Wine prefixes stay on internal storage.

You can adopt games from Hydra, Heroic, Lutris, Bottles, UMU, Steam shortcuts or loose folders. DeckInstall takes a save snapshot before the move and keeps a crash journal on disk. Moves between disks flush the target filesystem (`syncfs`) before the source is removed. Uninstall follows the game's manifest and never deletes a prefix that another game also uses.

### Proton, launch options and OptiScaler

UMU-Proton is the default. Builds are verified with SHA-512, and **Use previous version** rolls back in one click. You can also change Proton for many games at once.

The **Configure** dialog opens with a header that shows the game's **Mode** and **Executable**, so you always know how it runs. Below it you'll find Proton, per-game shader cache (on by default), Valve and UMU fixes, OptiScaler, Winetricks (through `umu-run winetricks`), running helper `.exe` files in the prefix and run logs. Standalone games keep their last 5 run logs, with launch option values masked.

OptiScaler adds DLSS, FSR or XeSS to supported games. It rolls back on its own if something fails and avoids proxy DLL clashes. Incompatible games hide the install controls, and already-backed-up upscalers (`.deckinstall.bak`) remain detected.

Edits to Steam's `shortcuts.vdf` and `config.vdf` are locked with `flock`, backed up and protected against duplicates. Whenever Steam is running (in Gaming Mode or Desktop Mode), they wait in a queue on disk and apply once Steam closes.

### Saves and sync

Save snapshots are taken before risky actions and after play sessions. They are deduplicated by content, and a safety snapshot is taken before every restore. During sync restore, `game/` entries are confined to the game's save folders on this device; if any entry falls outside them, the whole backup is rejected and nothing is restored.

There are two ways to keep saves in sync between devices:

- Direct sync with **Saves > Sync on LAN…** over Wi-Fi or Tailscale. Open the window on both devices running the same version of DeckInstall. On one, click **Enable pairing mode**. On the other, enter the address shown and click **Pair device**. Compare the six digits and confirm on both screens. Then choose the saved device and click **Sync**. The connection uses TLS 1.3 and pins both certificates. Use **Edit address** if an IP changes.
- Folder sync with **Saves > Sync with a folder…**. Each revision is stored as its own ZIP under `<game>/revs/`, which works well with Syncthing, rclone, rsync and SFTP.

Either way, sync never overwrites saves you made offline. Conflicts are shown clearly, with *Skip* as the default. Shared microSD cards get a sync base per device, and you can import and export Ludusavi backups. See [Save sync and backups](docs/SAVE_SYNC.md) for step-by-step instructions.

### Streaming to another screen

Steam mode games stream with Steam Remote Play or Steam Link like any other Steam game; Standalone games stream with Sunshine (or Apollo) and Moonlight. See [Game streaming](docs/SETTINGS_AND_CLEANUP.md#game-streaming).

### Settings and maintenance

The **Settings** tab is one scrolling page with Updates, Components, Preferences, System, Cleanup and Remove DeckInstall.

In **Cleanup**, select an item and use the visible **Open folder** button to look at it, or **Backup saves (.zip)** to keep its saves before you remove anything.

`--doctor` checks your OS, NTSync, FUSE, GPU, `bwrap` user namespaces, Steam installs (native and Flatpak), runtimes and libraries. Add `--json` for machine-readable output or `--share` to mask personal data before posting it in an issue.

When the system supports NTSync, **Settings > System** shows its status and offers activation where needed on mutable systems. Proton uses it automatically when it can access `/dev/ntsync`. Use **Disable NTSync** in a game's launch presets to turn it off for that game.

**Settings > Remove DeckInstall from this PC…** removes runtimes, caches and recorded system changes. Your games and saves stay where they are.

## Translating DeckInstall

English (`en`) is the main language. To add a translation:

1. Copy [`src/home2play/locales/en.json`](src/home2play/locales/en.json) to `src/home2play/locales/<locale>.json`, for example `es.json`, `fr.json` or `de.json`.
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

Every push to `main` runs the full test suite on Python 3.10 to 3.13, plus `ruff` and `mypy`. When `VERSION` changes, CI also builds the AppImage with Nuitka (`--require-hashes`), smoke-tests it in Ubuntu 24.04, Fedora and Arch containers, and stores the artifact. Pushing a tag that matches `VERSION` (for example `v0.48.1`) verifies checksums, signs the build provenance with Sigstore and publishes the GitHub Release.

## License

Released under the [MIT License](LICENSE).
