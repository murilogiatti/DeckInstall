![DeckInstall Banner](assets/hero_banner.jpg)

# DeckInstall

Install, run, and maintain Windows games on **desktop Linux** and **SteamOS** with a single Qt6 app.

Every game uses one clean mode:
- **Steam mode** — DeckInstall installs the game, links its prefix, and adds the Steam shortcut; Steam runs it with its own Proton and overlay.
- **Standalone mode** — DeckInstall runs the game directly via `umu-run` + **UMU-Proton** from the Library, application menu, or desktop, with no Steam required.

**Current version:** `0.43.1`

## Guides

| Guide | What you will learn |
|---|---|
| **[Getting Started](docs/GETTING_STARTED.md)** | Download the AppImage, pick Steam vs Standalone mode, and run your first game. |
| **[Library & Bulk Actions](docs/LIBRARY.md)** | List vs Covers view, columns, search/filters, favorites, Play/Stop, artwork, moving/uninstalling, and bulk Proton/OptiScaler tools. |
| **[Installing & Adopting Games](docs/INSTALL_AND_ADOPT.md)** | The 3-step Install game flow, Scan Folders, supported Windows installers (GOG, repacks, Inno/NSIS/MSI), install options, and Adopt games wizard. |
| **[Configure Game & Prefix Tools](docs/CONFIGURE_GAME.md)** | Proton & rollback, GPU/PRIME, FPS cap, launch options, OptiScaler, mode switching, Winetricks, Wine tools, and Before/After hooks. |
| **[Save Sync & Backups](docs/SAVE_SYNC.md)** | Automatic save snapshots, syncing saves between Steam Deck and PC (Syncthing, rclone, rsync, SFTP), resolving conflicts, shared microSD cards, and Ludusavi. |
| **[Settings, Components & Cleanup](docs/SETTINGS_AND_CLEANUP.md)** | Updates, Components (Proton, `umu-run`, MangoHud, OptiScaler, system tools), Preferences, Cleanup categories & safety rules, and clean removal. |
| **[Troubleshooting & Diagnostics](docs/TROUBLESHOOTING.md)** | `--doctor --share`, FUSE, Flatpak Steam access, `bwrap` user namespaces, run logs, interrupted move/adopt recovery, and disabling update checks. |

## Quick Start (AppImage)

Download `DeckInstall-0.43.1-x86_64.AppImage` from [GitHub Releases](https://github.com/murilogiatti/DeckInstall/releases):

```bash
chmod +x DeckInstall-0.43.1-x86_64.AppImage
./DeckInstall-0.43.1-x86_64.AppImage --version
QT_QPA_PLATFORM=offscreen ./DeckInstall-0.43.1-x86_64.AppImage --smoke-test
./DeckInstall-0.43.1-x86_64.AppImage
```

### Verify the download

Every release AppImage ships with `SHA256SUMS` and a signed Sigstore build provenance (no stored signing key):

```bash
sha256sum -c SHA256SUMS
gh attestation verify DeckInstall-0.43.1-x86_64.AppImage --repo murilogiatti/DeckInstall
```

The built-in updater only downloads from this repository's GitHub Releases over HTTPS and verifies the SHA-256 against the GitHub Release digest (falling back to `SHA256SUMS`).

## Key Features

### Library & Interface
- **Four focused tabs:** **Library**, **Install game**, **Saves**, and **Settings** (`Ctrl+Tab` / `Ctrl+Shift+Tab` cycle tabs; `Ctrl+F` focuses search).
- **List & Cover Grid views:** Sortable table (size, runner, graphics API, engine, executable) or Steam-style covers, instant source filters (`All`, `Steam`, `Standalone`, `External`), and favorites (`★`).
- **Steam Deck friendly:** Automatic 125% scaling in Gaming Mode (never leaked to child games), kinetic touch scrolling, and non-blocking message bars.
- **Single-instance window:** Launching DeckInstall while it is already open brings the existing window to the front instead of opening a duplicate.
- **Play button like Steam:** Shows *Loading…* while starting and *Stop* while running; closing DeckInstall never kills a running game, and when the user `systemd` manager is available each game runs in its own scope so an OOM kill only stops the game.

### Installing, Adopting & Moving Games
- **Smart Windows installer support:** Handles extracted folders, GOG offline installers (`innoextract`), FitGirl/DODI repacks, Inno Setup, NSIS, MSI, and InstallShield. Repacks run inside a throwaway prefix whose Wine drive letters are limited to `C:`, the installer folder (`I:`), and the library (`D:`). *(Windows games only; native Linux binaries/installers are not supported.)*
- **Portable per-disk libraries:** Stores `Games`, `Prefixes`, and `Caches` under `~/DeckInstall` or `<disk>/DeckInstall` with relative `.deckinstall.json` manifests. Works smoothly when moving a microSD card between a Steam Deck and another Linux PC / Steam Machine; `exFAT`/`NTFS` disks automatically keep Wine prefixes on internal storage.
- **Adopt existing games:** Move games and prefixes from **Hydra**, **Heroic**, **Lutris**, **Bottles**, **UMU**, Steam shortcuts, or loose folders into your library with a pre-move save snapshot and an on-disk crash journal.
- **Move & Uninstall cleanly:** Cross-disk moves flush the target filesystem (`syncfs`) before removing the source and record a recovery journal; Uninstall follows the game manifest and never deletes prefixes shared with other games.

### Proton, Launch Options & OptiScaler
- **UMU-Proton by default:** Downloads verified (SHA-512) UMU-Proton builds, keeps one-click **Use previous version** rollback, and applies bulk Proton changes across games.
- **Configure Game:** One dialog for Proton, GPU/PRIME offload, FPS cap, per-game shader cache (on by default), Valve/UMU fixes, OptiScaler (DLSS/FSR/XeSS with automatic rollback and proxy conflict avoidance), Winetricks (via `umu-run winetricks`), running helper `.exe`s in the prefix, Before/After commands, and execution logs (last 5 rotating runs for Standalone games).
- **Transactional Steam VDF edits:** Locked (`flock`) writes to `shortcuts.vdf` and `config.vdf` with backups, duplicate protection, and an on-disk edit queue in Gaming Mode that applies once Steam closes.

### Saves, Sync & Maintenance
- **Automatic save snapshots:** Taken before risky actions and after play sessions, deduplicated by content, with strict `$HOME` path guards and safety snapshots before every restore.
- **Multi-device Save Sync:** Immutable per-revision ZIPs under `<game>/revs/` compatible with Syncthing, rclone, rsync, and SFTP. Never overwrites offline edits, shows conflicts clearly (*Skip* default), uses per-device sync bases for shared microSD cards, and imports/exports **Ludusavi** backups.
- **Diagnostics & Clean Removal:** `--doctor` (`--json`, `--share` to mask personal data) checks OS, FUSE, GPU, `bwrap` user namespaces, Steam installs (native & Flatpak), runtimes, and libraries. **Settings > Remove DeckInstall from this PC** cleanly removes runtimes, caches, and recorded system changes while leaving games and saves untouched.

## Translating DeckInstall

English (`en`) is the primary language. To add a translation:
1. Copy [`src/deckinstall/locales/en.json`](src/deckinstall/locales/en.json) to `src/deckinstall/locales/<locale>.json` (e.g. `es.json`, `fr.json`, `de.json`).
2. Translate the values while keeping every `{placeholder}` intact.
3. DeckInstall automatically detects new `*.json` files in `locales/` and lists them in **Settings > Preferences > Language**.

## Local Development

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
python main.py
```

Run tests, lint, and type checks:

```bash
QT_QPA_PLATFORM=offscreen PYTHONPATH=src python3 -W error::ResourceWarning -m pytest -q -n auto -W error::ResourceWarning
ruff check .
mypy src
```

## Build AppImage (GitHub Actions)

Every push to `main` runs the full test suite on Python 3.10–3.13 plus `ruff` and `mypy`. When `VERSION` changes, CI also compiles the AppImage with Nuitka (`--require-hashes`), smoke-tests it on Ubuntu 24.04, Fedora, and Arch containers, and stores the artifact. Pushing a tag matching `VERSION` (e.g. `v0.43.1`) verifies checksums, signs build provenance with Sigstore, and publishes the GitHub Release.

## License

Distributed under the [MIT License](LICENSE).
