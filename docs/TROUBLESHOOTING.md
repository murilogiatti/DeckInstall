# Troubleshooting

Fixes for the most common problems on desktop Linux and SteamOS.

## 1. Run `--doctor` first

DeckInstall has a built-in check that looks at your OS, FUSE, GPU, `bwrap` user namespaces, Steam installs, runtimes, libraries and helper tools:

```bash
./DeckInstall-*-x86_64.AppImage --doctor
```

To post the report in a GitHub issue, add `--share`. It hides your home folder, username, hostname, drive labels and Steam account names.

```bash
./DeckInstall-*-x86_64.AppImage --doctor --share
```

You can also click **Settings → System → Copy diagnostics** in the app.

Exit codes: `0` means all fine, `1` means warnings, `2` means failures.

## 2. The AppImage does not open (FUSE error)

If you see an error about `fuse` or `fusermount`, install FUSE 3:

- Ubuntu / Debian: `sudo apt install fuse3`
- Fedora: `sudo dnf install fuse3`
- Arch / Manjaro: `sudo pacman -S fuse3`

Or run the AppImage without FUSE:

```bash
./DeckInstall-*-x86_64.AppImage --appimage-extract-and-run
```

## 3. Flatpak Steam can't see your games

Flatpak Steam runs in a sandbox, so it may not be allowed to read `~/DeckInstall` or an external disk.

DeckInstall notices this and offers to give Steam access with `flatpak override --user`. Each override is saved in `system-changes.json` and undone if you remove DeckInstall.

Snap Steam is not supported. `--doctor` flags it.

## 4. More than one Steam installed

If you have both native and Flatpak Steam, DeckInstall uses the one that's running. If neither is running, it uses the first one with a logged-in user. To pick one yourself:

```bash
DECKINSTALL_STEAM_ROOT=~/.var/app/com.valvesoftware.Steam/.local/share/Steam ./DeckInstall-*-x86_64.AppImage
```

## 5. `umu-run` fails with a user namespace or `bwrap` error

On Ubuntu 24.04 and newer, and on some hardened distros, AppArmor blocks the unprivileged user namespaces that `bwrap` needs. Both `umu-run` and the Steam Linux Runtime use `bwrap`.

Run `--doctor` and look at the `sandbox / userns` check. When DeckInstall detects this block, it opens a dialog that walks you through the fix. The fix adds a dedicated `/etc/apparmor.d/bwrap` profile and saves the exact undo command in `system-changes.json`. If you'd rather do it by hand, `sysctl kernel.apparmor_restrict_unprivileged_userns=0` also lifts the block.

## 6. A game won't start or closes right away

1. Open **Library → Configure Game → View Last Execution Log…**.
   - Standalone games keep their last 5 runs in `~/.local/share/DeckInstall/logs/<game id>/run.log`, with the start time and exit code.
   - Steam mode games write their latest log to `~/.local/share/DeckInstall/logs/<game name>.log`.
2. If the problem started after a Proton update, try **Use previous version** in **Configure Game**.
3. On a laptop with two GPUs, check the GPU/PRIME setting in **Configure Game**.

## 7. Warning about an interrupted move or adoption

If the power went out or DeckInstall was killed while it was moving or adopting a game, it doesn't guess. It never deletes a copy when it can't tell which one is right.

The next time it starts, a warning bar shows the destination folder, the source folder (for moves) and the journal file in `~/.local/state/DeckInstall/relocations/` or `adoptions/`.

Check both folders. If the target disk was unplugged, mount it and restart DeckInstall first. Once your files look right, delete the journal file named in the warning.

## 8. Turning off update checks

DeckInstall checks for updates at most once a day and never downloads anything on its own. To stop the checks, do one of these:

- Untick **Check once a day when DeckInstall opens** in the Updates section of **Settings**.
- Set `DECKINSTALL_NO_UPDATE_CHECK=1`.

## 9. Removing DeckInstall

Open **Settings → Remove DeckInstall from this PC**. It removes managed runtimes, caches, settings and Flatpak overrides. For changes that needed root (installed system packages or the AppArmor profile), it shows the exact undo commands saved in `system-changes.json`. Your games and saves are not touched.
