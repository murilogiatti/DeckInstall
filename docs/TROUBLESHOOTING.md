# Troubleshooting & Diagnostics

Quick fixes for the most common issues on desktop Linux and SteamOS.

## 1. Run `--doctor` First

DeckInstall includes a built-in diagnostic command that inspects your OS, FUSE, GPU, `bwrap` user namespaces, Steam installations, runtimes, libraries, and helper tools:

```bash
./DeckInstall-*-x86_64.AppImage --doctor
```

To share a report in a GitHub issue **without leaking personal data** (masks your home folder, username, hostname, media volume labels, and Steam account names):

```bash
./DeckInstall-*-x86_64.AppImage --doctor --share
```

Or click **Settings → System → Copy diagnostics** inside the app.

Exit codes: `0` all fine, `1` warnings, `2` failures.

## 2. The AppImage Does Not Open (FUSE Error)

If you see an error mentioning `fuse` or `fusermount`:

- **Install FUSE 3:**
  - Ubuntu / Debian: `sudo apt install fuse3`
  - Fedora: `sudo dnf install fuse3`
  - Arch / Manjaro: `sudo pacman -S fuse3`
- **Or run without FUSE:**
  ```bash
  ./DeckInstall-*-x86_64.AppImage --appimage-extract-and-run
  ```

## 3. Flatpak Steam Cannot See Your Game Library

Flatpak Steam runs in a sandbox and may not have permission to read `~/DeckInstall` or an external disk.

- DeckInstall detects this automatically and offers to grant access via `flatpak override --user`.
- Every override is recorded in `system-changes.json` and automatically undone if you ever remove DeckInstall.
- *Note:* **Snap Steam** is not supported and is flagged by `--doctor`.

## 4. Multiple Steam Installations

If you have both native and Flatpak Steam installed, DeckInstall uses whichever one is currently running, or the first one with a logged-in user. To force a specific Steam root:

```bash
DECKINSTALL_STEAM_ROOT=~/.var/app/com.valvesoftware.Steam/.local/share/Steam ./DeckInstall-*-x86_64.AppImage
```

## 5. `umu-run` Fails With User Namespace / `bwrap` Error

On Ubuntu 24.04+ and some hardened distros, AppArmor restricts unprivileged user namespaces needed by `bwrap` (used by `umu-run` and the Steam Linux Runtime).

- Run `--doctor` to confirm the `sandbox / userns` check.
- DeckInstall shows a guided fix dialog when this restriction is detected (adds a dedicated `/etc/apparmor.d/bwrap` profile and records the exact undo command in `system-changes.json`; as a manual alternative, `sysctl kernel.apparmor_restrict_unprivileged_userns=0` also lifts the restriction).

## 6. A Game Fails to Start or Closes Immediately

1. Open **Library → Configure Game → View Last Execution Log…**.
   - **Standalone games** keep the last 5 rotating runs in `~/.local/share/DeckInstall/logs/<game id>/run.log` with start time and exit code.
   - **Steam-mode games** write their latest launch log to `~/.local/share/DeckInstall/logs/<game name>.log`.
2. Try **Use previous version** in **Configure Game** if the issue started after a Proton update.
3. For hybrid laptops, verify the GPU/PRIME setting in **Configure Game**.

## 7. Interrupted Move or Adoption Warning at Startup

If power was lost or the app was force-closed while moving or adopting a game:
- DeckInstall **never deletes ambiguous copies** automatically.
- At the next startup, a warning bar tells you the affected destination folder (and source folder for moves) plus the journal path (`~/.local/state/DeckInstall/relocations/` or `adoptions/`).
- Check your folders (if the target disk was unplugged, mount it first and restart DeckInstall). Once you have verified your files, remove the journal file shown in the message.

## 8. Disabling Background Update Checks

DeckInstall checks for updates at most once per day and never downloads anything automatically. To turn off background checks:
- Uncheck **Check once a day when DeckInstall opens** in the **Updates** card on the **Settings** page, or
- Set `DECKINSTALL_NO_UPDATE_CHECK=1`.

## 9. Clean Removal

Open **Settings → Remove DeckInstall from this PC** to remove managed runtimes, caches, settings, and Flatpak overrides automatically; for root-level changes (installed system packages or the AppArmor profile), it lists the exact undo commands from `system-changes.json`. Your **games and saves are never touched**.
