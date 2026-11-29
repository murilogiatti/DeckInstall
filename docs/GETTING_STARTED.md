# Getting Started with DeckInstall

This guide walks you through downloading DeckInstall, choosing the right mode for your system, and installing or adopting your first game.

## 1. Download & Run the AppImage

1. Download the latest `DeckInstall-<version>-x86_64.AppImage` from [GitHub Releases](https://github.com/murilogiatti/DeckInstall/releases).
2. Make it executable and launch it:

```bash
chmod +x DeckInstall-*-x86_64.AppImage
./DeckInstall-*-x86_64.AppImage
```

> **Tip:** On SteamOS, put the AppImage in `~/Applications/` and add it to Steam as a non-Steam game if you want to open it from Gaming Mode (DeckInstall scales to 125% automatically in Gaming Mode). To apply queued Steam shortcut edits, close Steam or switch to **Desktop Mode**.
> If the AppImage complains about `fuse` / `fusermount`, see [Troubleshooting](TROUBLESHOOTING.md#2-the-appimage-does-not-open-fuse-error).

## 2. Steam Mode vs Standalone Mode

DeckInstall lets each game run in one of two modes:

| Mode | Best for | How the game runs |
|---|---|---|
| **Steam mode** | **SteamOS / Steam Deck** (required) and desktop users who launch games from Steam | DeckInstall installs the game, links its Wine prefix (`compatdata`), and adds a Steam shortcut. Steam runs it with its own Proton and overlay. |
| **Standalone mode** | **Desktop Linux** without Steam (or games you want outside Steam) | DeckInstall runs the game directly via `umu-run` + **UMU-Proton** from the Library, application menu, or desktop. |

- On **SteamOS**, only **Steam mode** is offered.
- On a PC **without Steam**, only **Standalone mode** is offered.
- On desktop Linux with Steam installed, you can switch any game between modes later in **Library → Configure Game**.

## 3. Install Your First Game

Open the **Install game** tab (steps 1–2–3):

1. **Pick the source:** Select an already-extracted game folder, a Windows `setup.exe` / `.msi` installer (Inno Setup, NSIS, GOG offline installer, FitGirl/DODI repack), or drag and drop it onto the page.
   - *Note:* Extract `.zip`, `.rar`, or `.7z` archives first with your file manager.
   - DeckInstall automatically detects games in your home folder and mounted disks; use **Scan Folders…** to customize scanned paths.
2. **Choose the destination disk:** Pick your internal library (`~/DeckInstall`) or a mounted microSD/USB disk (`<disk>/DeckInstall`).
   - On `exFAT` or `NTFS` disks, game files stay on the external disk while the Wine prefix is kept safely on internal Linux storage.
3. **Review and install:** Confirm the detected executable, Proton version, and options, then click **Install**.
   - If DeckInstall already has a save snapshot or Ludusavi backup for that game, it will offer to restore it (*No* is the safe default).

## 4. Adopt Games Already on Your PC or Deck

Already have games installed via **Heroic**, **Lutris**, **Bottles**, **Hydra**, **UMU**, old Steam shortcuts, or loose folders?

1. Go to **Install game → Adopt games…**.
2. Review the detected games and choose the destination library.
3. DeckInstall takes a save snapshot first, records a recovery journal, and **moves** (does not duplicate) the game and prefix into your library. Prefixes shared with other games or launchers are kept in place and only their saves are copied.

## 5. Everyday Controls in the Library

- **Search:** Press `Ctrl+F` to filter by name; use the pills (`All`, `Steam`, `Standalone`, `External`, `★`) to narrow the view.
- **List / Cover Grid:** Switch between the detailed sortable table and Steam-style covers at the top right.
- **Play / Stop:** Works like Steam — closing DeckInstall never stops a running game.
- **Configure Game:** Change Proton, GPU/PRIME offload, FPS cap, shader cache, OptiScaler, Winetricks, helper `.exe` tools, Before/After commands, or click **View Last Execution Log…**.
- **Move to another disk:** Send a game (and its prefix/cache) to a microSD or USB library at any time.
