# Troubleshooting

## Run `--doctor` first

Run this command to check your OS, NTSync, FUSE, GPU, `bwrap` user namespaces, Steam installs, runtimes, libraries and helper tools.

```bash
./DeckInstall-*-x86_64.AppImage --doctor
```

Add `--share` before posting the report in a GitHub issue. It masks your home folder, username, hostname, drive labels and Steam account names. In the app, use **Settings > System > Copy diagnostics**.

```bash
./DeckInstall-*-x86_64.AppImage --doctor --share
```

The command returns `0` when the checks pass, `1` for warnings and `2` for failures.

Under `system / ntsync`, `active` means you can read and write `/dev/ntsync`. If you see `available` or `no_access`, check **Settings > System** for **Enable NTSync**.

## The AppImage fails with a FUSE error

If the error mentions `fuse` or `fusermount`, install FUSE 3 with the command for your distribution.

- Ubuntu or Debian uses `sudo apt install fuse3`.
- Fedora uses `sudo dnf install fuse3`.
- Arch or Manjaro uses `sudo pacman -S fuse3`.

You can also run the AppImage without FUSE.

```bash
./DeckInstall-*-x86_64.AppImage --appimage-extract-and-run
```

## Flatpak Steam cannot see your games

Flatpak Steam runs in a sandbox, so it may not be allowed to read `~/DeckInstall` or an external disk.

DeckInstall notices this and offers to give Steam access with `flatpak override --user`. Each override is saved in `system-changes.json` and undone if you remove DeckInstall.

Snap Steam is not supported. `--doctor` flags it.

## DeckInstall is using the wrong Steam installation

If you have both native and Flatpak Steam, DeckInstall uses the one that's running. If neither is running, it uses the first one with a logged-in user. To select the Flatpak installation explicitly, launch DeckInstall with its Steam root.

```bash
DECKINSTALL_STEAM_ROOT=~/.var/app/com.valvesoftware.Steam/.local/share/Steam ./DeckInstall-*-x86_64.AppImage
```

## `umu-run` fails with a user namespace or `bwrap` error

On Ubuntu 24.04 and newer, and on some hardened distros, AppArmor blocks the unprivileged user namespaces that `bwrap` needs. Both `umu-run` and the Steam Linux Runtime use `bwrap`.

Run `--doctor` and look at the `sandbox / userns` check. If DeckInstall detects this block during a launch, follow the fix in the dialog. It adds a dedicated `/etc/apparmor.d/bwrap` profile and records the undo command in `system-changes.json`.

## A game fails to start or closes right away

1. Select the game in **Library**, click **Configure**, then click **View Last Execution Log...**. Managed games keep up to five runs under `~/.local/share/DeckInstall/logs/<game id>/`. `run.log` is the most recent and includes the start time and exit code. A Steam shortcut can also show the older `<game name>.log` file when available.
2. If the problem started after a Proton update, try **Use previous version** in **Configure Game**.
3. On a laptop with two GPUs, open MangoHud (in **Configure Game**) to see which GPU the game runs on. DirectX games use the dedicated GPU on their own.

## LAN or Tailscale Save Sync cannot connect

1. Keep the **Sync saves on local network** window open on the host (**This device (ready to connect)** starts sharing automatically). If the other device cannot find it, click **Scan again**. Discovery uses UDP broadcasts on port `47842`, which a firewall or guest Wi-Fi can block.
2. If the list stays empty, enter the host's `IP:port` from the sharing window. Use the host's Tailscale IPv4 address and the displayed port if both devices are connected through Tailscale. If the manual connection times out, check whether the host firewall allows the connecting device to reach that TCP port.
3. After five wrong codes, click **New code** on the host. Use the new code and the newly displayed address and port.
4. If the 6-digit confirmation numbers on the two screens do not match during the first pairing, click **Cancel** on both devices (do not confirm) and try again. Both devices need DeckInstall 0.48.0 or newer.

If you connect successfully but see no saves, check that the device with the saves published them to its LAN replica and that the review window points to the replica. See [Direct LAN or Tailscale sync](SAVE_SYNC.md#option-a-direct-lan-or-tailscale-sync).

## Moonlight connects but the Wayland stream is blank

1. On the Linux host, open Sunshine's **Troubleshooting** tab and check the log for a display capture or KMS permission error.
2. For KMS capture on Wayland, install the native Sunshine package for your distribution. The Sunshine AppImage lacks KMS support. See [Sunshine's Linux package instructions](https://docs.lizardbyte.dev/projects/sunshine/latest/md_docs_2getting__started.html#appimage).
3. If your native Sunshine build reports that KMS needs `cap_sys_admin`, follow the KMS setup for that build. For releases that require manual setup, Sunshine documents `sudo setcap cap_sys_admin+p "$(readlink -f "$(command -v sunshine)")"` on the installed native binary. Restart Sunshine in your Wayland session and try the Desktop stream in Moonlight again. See [Sunshine's KMS setup instructions for builds that require `setcap`](https://docs.lizardbyte.dev/projects/sunshine/v2025.922.195653/md_docs_2getting__started.html#kms-capture).

## A move or adoption was interrupted

After an interrupted move or adoption, a warning bar shows the destination folder, the source folder for a move, and the journal under `~/.local/state/DeckInstall/relocations/` or `adoptions/`. DeckInstall keeps both copies when it cannot tell which one is complete.

Check both folders. If the target disk was unplugged, mount it and restart DeckInstall first. Once your files look right, delete the journal file named in the warning.

## Turn off automatic update checks

Untick **Check once a day when DeckInstall opens** in **Settings > Updates**, or set `DECKINSTALL_NO_UPDATE_CHECK=1`. You can still use **Check now** to check manually.

## Remove DeckInstall

Open **Settings > Remove DeckInstall from this PC** and choose what to remove. For recorded changes that need root to undo, the dialog shows the commands saved in `system-changes.json`. Your games and saves stay on disk. See [Remove DeckInstall from this PC](SETTINGS_AND_CLEANUP.md#remove-deckinstall-from-this-pc).
