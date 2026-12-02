# DeckInstall guides

These guides cover DeckInstall 0.46.1. If you're new, start with [Getting started](GETTING_STARTED.md). The other guides follow the app's tabs, so you can jump to the one that matches the screen you're on.

| Guide | Tab | What it covers |
|---|---|---|
| [Getting started](GETTING_STARTED.md) | All | Downloading the AppImage, Steam mode or Standalone mode, your first game, and a short tour of the four tabs. |
| [Library and bulk actions](LIBRARY.md) | Library | List and Covers views, columns, search and filters, favorites, Play/Stop, artwork, moving and uninstalling, and changing Proton, OptiScaler or artwork for many games at once. |
| [Installing and adopting games](INSTALL_AND_ADOPT.md) | Install game | The 3-step Install game flow, Scan Folders, supported Windows installers (GOG, repacks, Inno/NSIS/MSI), which options a new install inherits, the Adopt games wizard and moving old `~/Games` installs. |
| [Configure Game and prefix tools](CONFIGURE_GAME.md) | Library > Configure | The Mode and Executable header, Proton and rollback, GPU/PRIME, launch options, OptiScaler, switching modes, Winetricks, running `.exe` or `.msi` files in the prefix, Wine tools and before/after commands. |
| [Save sync and backups](SAVE_SYNC.md) | Saves | Automatic save snapshots, direct LAN or Tailscale sync (TLS 1.3 with a 6-digit code and mutual 6-digit confirmation on first pairing; devices on 0.45 or older must update to pair), folder sync (Syncthing, rclone, rsync, SFTP), conflicts, shared microSD cards, and Ludusavi import and export. |
| [Settings, components and cleanup](SETTINGS_AND_CLEANUP.md) | Settings | Updates, components (Proton, `umu-run`, MangoHud, OptiScaler, system tools), preferences, system info, cleanup with Open folder and Backup saves, and how to remove DeckInstall. |
| [Troubleshooting](TROUBLESHOOTING.md) | Any | `--doctor --share`, FUSE, Flatpak Steam, `bwrap` user namespaces, run logs, interrupted moves or adoptions, and turning off update checks. |

## Common tasks

- Install a game from a folder or a Windows installer: [Installing and adopting games](INSTALL_AND_ADOPT.md).
- Bring in games from Heroic, Lutris, Bottles, Hydra or UMU: [Adopting games you already have](INSTALL_AND_ADOPT.md#2-adopting-games-you-already-have).
- Fix a game that won't start: [Configure Game and prefix tools](CONFIGURE_GAME.md), then [Troubleshooting](TROUBLESHOOTING.md).
- Move saves between a Steam Deck and a PC: [Save sync and backups](SAVE_SYNC.md).
- Free up disk space: [Settings, components and cleanup](SETTINGS_AND_CLEANUP.md).
- Stream a game to another screen: the streaming section of the [main README](../README.md#streaming-to-another-screen).
