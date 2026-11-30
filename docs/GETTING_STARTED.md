# Getting started

This guide shows you how to download DeckInstall, pick a mode and set up your first game.

## 1. Download and run the AppImage

1. Download the latest `DeckInstall-<version>-x86_64.AppImage` from [GitHub Releases](https://github.com/murilogiatti/DeckInstall/releases).
2. Make it executable and start it:

```bash
chmod +x DeckInstall-*-x86_64.AppImage
./DeckInstall-*-x86_64.AppImage
```

> On SteamOS, put the AppImage in `~/Applications/`. To open it from Gaming Mode, add it to Steam as a non-Steam game. DeckInstall scales itself to 125% in Gaming Mode. Steam shortcut changes made in Gaming Mode wait until you close Steam or switch to Desktop Mode.
>
> If the AppImage complains about `fuse` or `fusermount`, see [Troubleshooting](TROUBLESHOOTING.md#2-the-appimage-does-not-open-fuse-error).

## 2. Steam mode or Standalone mode

Each game runs in one of two modes:

| Mode | Use it for | How the game runs |
|---|---|---|
| Steam mode | SteamOS and the Steam Deck (where it's the only option), and desktop users who start games from Steam | DeckInstall installs the game, links its Wine prefix (`compatdata`) and adds a Steam shortcut. Steam runs it with its own Proton and overlay. |
| Standalone mode | Desktop Linux without Steam, or games you want to keep outside Steam | DeckInstall runs the game itself with `umu-run` and UMU-Proton. You start it from the Library, the application menu or the desktop. |

Which modes you see depends on your system:

- SteamOS only offers Steam mode.
- A PC without Steam only offers Standalone mode.
- On desktop Linux with Steam installed, you get both. You can move any game to the other mode later in **Library → Configure Game**.

## 3. Install your first game

Open the **Install game** tab. It has three steps.

1. Pick the source. This can be a game folder you already extracted or a Windows `setup.exe` or `.msi` installer (Inno Setup, NSIS, GOG offline installer, FitGirl or DODI repack). You can also drag it onto the page.
   - Extract `.zip`, `.rar` and `.7z` archives with your file manager first.
   - DeckInstall looks for games in your home folder and on mounted disks. Use **Scan Folders…** to change where it looks.
2. Pick the disk. Choose your internal library (`~/DeckInstall`) or a mounted microSD card or USB disk (`<disk>/DeckInstall`).
   - On `exFAT` or `NTFS` disks, game files go on the external disk and the Wine prefix stays on internal Linux storage.
3. Check the executable, Proton version and options, then click **Install**.
   - If DeckInstall already has a save snapshot or Ludusavi backup for the game, it asks whether to restore it. *No* is the default.

## 4. Adopt games you already have

If you installed games with Heroic, Lutris, Bottles, Hydra, UMU, old Steam shortcuts, or just have loose folders, you can bring them into DeckInstall:

1. Go to **Install game → Adopt games…**.
2. Check the list of games it found and choose a destination library.
3. DeckInstall takes a save snapshot, writes a recovery journal and then moves the game and its prefix into your library. It does not make a copy. If a prefix is shared with other games or launchers, it stays where it is and only the saves are copied.

## 5. Using the Library

- Press `Ctrl+F` to search by name. The filter buttons (`All`, `Steam`, `Standalone`, `External`, `★`) narrow the list.
- The buttons at the top right switch between the sortable list and Steam-style covers.
- **Play** and **Stop** work like Steam. Closing DeckInstall never stops a running game.
- **Configure** lets you change Proton, GPU/PRIME offload, FPS cap, shader cache, OptiScaler, Winetricks, helper `.exe` tools and before/after commands. **View Last Execution Log…** is there too.
- **Move to another disk…** sends a game, with its prefix and cache, to a microSD or USB library whenever you like.
