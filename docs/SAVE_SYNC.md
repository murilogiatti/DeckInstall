# Save Sync, Snapshots & Backups

DeckInstall protects your game saves locally with automatic snapshots and lets you sync saves across multiple devices (such as a Steam Deck and a desktop PC or Steam Machine) using any file-sync tool you prefer.

## 1. Automatic Local Snapshots

DeckInstall automatically creates a deduplicated save snapshot:
- Before risky operations (**Uninstall**, **Adopt**, **Move to another disk**, **Restore**);
- When refreshing **Saves** after a managed game finishes a play session.

You can browse, create, and restore snapshots at any time in the **Saves** tab. Whenever existing local saves are present, a restore creates a fresh safety snapshot first so you can roll back.

> **Security guard:** For games that store saves under `$HOME`, DeckInstall only touches recognized game save directories and always refuses shell files, `.ssh`, autostart entries, and executables.

## 2. Save Sync Between Devices

DeckInstall's Save Sync is **folder-based**: point DeckInstall on every device at a local folder, and let your favorite sync tool replicate that folder.

Compatible transports:
- **Syncthing** (recommended for automatic peer-to-peer sync)
- **rclone** (e.g. `rclone bisync` over SFTP, Google Drive, Nextcloud, etc.)
- **rsync** over SSH
- **SFTP** mounted locally

### Setup in 3 Steps

1. Create a shared folder replicated across your devices (for example, `~/Syncthing/DeckInstall-Saves`).
2. On **Device A**, open **Saves → Sync with a folder…**, pick that folder, review the plan, and click **Sync Now** to push your saves.
   - DeckInstall creates the hidden `.deckinstall-sync.json` marker inside the folder so it can tell a real sync folder apart from an unmounted drive.
3. Wait for your sync tool to replicate the folder (including `.deckinstall-sync.json`). On **Device B**, open **Saves → Sync with a folder…**, pick the replicated folder, review the plan, and click **Sync Now** (if Device B already has different local saves, DeckInstall shows a **Conflict** so you can choose which version to keep).

### How Conflicts & Offline Play Work

- Every push writes a new, **immutable ZIP** under `<game>/revs/<rev_id>.zip` and never overwrites an existing revision.
- If you play offline on two devices, both revisions are kept as branches. On the next sync, DeckInstall shows a **Conflict** with each version's device, date, and size (**Skip** is the default). Choosing a version publishes a new revision that supersedes both branches.
- Half-transferred or damaged ZIPs are detected as *waiting* and are **never** restored.
- If the sync folder is on an unmounted SD card or USB drive, DeckInstall reports it as **unavailable** instead of creating an empty folder.

### Freeing Space in the Sync Folder

DeckInstall never deletes old shared revisions automatically (so offline devices never lose history). When you want to reclaim space, click **Clean up old versions** in the Save Sync dialog — it keeps current heads, the two revisions before each head, and lightweight history markers.

## 3. Sharing a microSD Card Between Devices

If you move a microSD library between a Steam Deck and another Linux PC / Steam Machine:
- **ext4 microSD:** Both game files and prefixes travel on the card. DeckInstall stores Save Sync bases **per device** and uses portable manifest UIDs, so moving the card does not cause false pushes or pulls.
- **exFAT / NTFS microSD:** Game files travel on the card while Wine prefixes stay on each device's internal disk. Use **Save Sync** to keep saves synchronized between the two devices.
- **Mixed versions:** If a newer DeckInstall writes a future manifest schema on the card, an older DeckInstall reads it safely in read-only mode without downgrading it or hiding the game.

## 4. Ludusavi Import & Export

In the **Saves** tab you can:
- **Export** any selected game's saves in Ludusavi format;
- **Import** an existing Ludusavi backup folder (with SHA-1 verification and strict path validation). Backups for games that are not installed yet are stored as snapshots and offered automatically when you install those games later.
