# Getting started

This guide takes you from download to your first running game. It takes about five minutes, plus the time your game needs to copy or install.

## 1. Download and run the AppImage

1. Download the latest `home2play-<version>-x86_64.AppImage` from [GitHub Releases](https://github.com/murilogiatti/home2play/releases).
2. Open a terminal in the download folder, make the file executable and start it:

```bash
chmod +x home2play-*-x86_64.AppImage
./home2play-*-x86_64.AppImage
```

You only need `chmod` once. After that you can double-click the AppImage in your file manager. home2play updates itself from the **Updates** card in **Settings**, so you don't have to download new versions by hand.

> home2play is a desktop app: open it on the Linux desktop (on a Steam Deck, in Desktop Mode) and use it full screen. Gaming Mode (Gamescope), Big Picture and similar are not supported. The games you install still play from Gaming Mode through Steam.
>
> On SteamOS, put the AppImage in `~/Applications/`. Steam shortcut changes made while Steam is running wait in a queue until you close Steam.
>
> If the AppImage complains about `fuse` or `fusermount`, see the FUSE section in [Troubleshooting](TROUBLESHOOTING.md).

## 2. Steam mode or Standalone mode

Each game runs in one of two modes:

| Mode | Use it for | How the game runs |
|---|---|---|
| Steam mode | SteamOS and the Steam Deck (where it's the only option), and desktop users who start games from Steam | home2play installs the game, links its Wine prefix (`compatdata`) and adds a Steam shortcut. Steam runs it with its own Proton and overlay. |
| Standalone mode | Desktop Linux without Steam, or games you want to keep outside Steam | home2play runs the game itself with `umu-run` and UMU-Proton. You start it from the Library, the application menu or the desktop. |

Which modes you see depends on your system:

- SteamOS only offers Steam mode.
- A PC without Steam only offers Standalone mode.
- On desktop Linux with Steam installed, you get both.

Not sure which to pick? If you play with a controller from the couch or want the Steam overlay, choose Steam mode. If you don't use Steam, choose Standalone mode. You can switch any game later: the **Runs with** row sits at the top of **Library > Configure**.

## 3. Install your first game

Open the **Install game** tab. It has three steps.

![The Install game tab with a game selected](screenshots/install_game.png)

1. Pick the source. This can be a game folder you already extracted or a Windows `setup.exe` or `.msi` installer (Inno Setup, NSIS, GOG offline installer, FitGirl or DODI repack). Click it in the list, click **Browse…**, or drag it onto the page.
   - Extract `.zip`, `.rar` and `.7z` archives with your file manager first.
   - home2play looks for games in your Downloads folder, `~/Games` and the folders you add in **Scan Folders…**, where you can also add a microSD card or USB disk. The list refreshes once when you close that dialog.
2. Check the game. Make sure the name and executable are right. If home2play picked the wrong `.exe`, click **Pick an executable…**.
3. Choose where and how it runs. Pick the mode and the disk: your internal library (`~/home2play`) or a mounted microSD card or USB disk (`<disk>/home2play`). Existing `~/DeckInstall` libraries continue to work. Then click **Install**.
   - On `exFAT` or `NTFS` disks, game files go on the external disk and the Wine prefix stays on internal Linux storage.
   - From your second install on, home2play reuses your general preferences from last time (MangoHud and shader cache). It never copies one game's compatibility fixes or DLL overrides to another.
   - If home2play already has a save snapshot or Ludusavi backup for the game, it asks whether to restore it. *No* is the default.

![Step 3: where and how the game runs](screenshots/install_step3.png)

When the install finishes, the game appears in the **Library**. Select it and click **Play**.

For more detail on each step and on supported installers, see [Installing and adopting games](INSTALL_AND_ADOPT.md).

## 4. Adopt games you already have

If you installed games with Heroic, Lutris, Bottles, Hydra, UMU, old Steam shortcuts, or just have loose folders, you can bring them into home2play:

![The Adopt games wizard](screenshots/adopt_games.png)

1. Go to **Install game > Adopt games…**.
2. Check the list of games it found and choose a destination library.
3. Click **Adopt *N* game(s)**. home2play takes a save snapshot, writes a recovery journal and then moves the game and its prefix into your library. It does not make a copy. If a prefix is shared with other games or launchers, it stays where it is and only the saves are copied.

## 5. A quick tour of the four tabs

### Library

![The Library tab](screenshots/library_list.png)

- Press `Ctrl+F` to search by name. The filter buttons (`All`, `Steam`, `Standalone`, `External`, `★ Favorites`) narrow the list.
- The **List** and **Covers** buttons at the top right switch between the sortable list and Steam-style covers.
- **Play** and **Stop** work like Steam. Closing home2play never stops a running game.
- **Configure** opens with the game’s **Runs with** and **Executable** at the top. Below them you can change Proton, shader cache, OptiScaler, Winetricks and helper `.exe` tools. **View Last Execution Log…** is there too.
- **Move to another disk…** sends a game, with its prefix and cache, to a microSD or USB library whenever you like.

More in [Library and bulk actions](LIBRARY.md).

### Install game

Installs new games and adopts existing ones, as described above.

### Saves

home2play keeps save snapshots on its own, before risky actions and after you play. To sync saves with another PC or Steam Deck, the quickest way is **Sync on LAN…**:

1. Open **Saves > Sync on LAN…** on both devices. Both must run the same version of home2play.
2. On the receiving device, click **Enable pairing mode** and note the address shown under **This device**.
3. On the other device, enter that address and click **Pair device**.
4. Compare the six digits on both screens. Click **The codes match** on both if they match, or **Cancel** if they differ.
5. Select the device under **Saved devices** and click **Sync**. Review the plan and click **Sync Now**. In a conflict, pick which device's save to keep.

There's an illustrated [step-by-step guide](SAVE_SYNC.md#option-a-direct-lan-or-tailscale-sync-step-by-step).

The connection is encrypted with TLS 1.3 and needs no extra software. If you'd rather sync through Syncthing, rclone, rsync or SFTP, use **Sync with a folder…**. More in [Save sync and backups](SAVE_SYNC.md).

### Settings

In Cleanup, the **Open folder** and **Backup saves (.zip)** buttons let you inspect an item and keep its saves before you remove anything. More in [Settings, components and cleanup](SETTINGS_AND_CLEANUP.md).

## 6. If something goes wrong

Run the built-in checkup and read what it reports:

```bash
./home2play-*-x86_64.AppImage --doctor
```

Add `--share` to mask personal data before you paste the output into an issue. Then see [Troubleshooting](TROUBLESHOOTING.md).
