# Save sync and backups

DeckInstall keeps automatic snapshots of your saves on each device. It can also sync saves between devices, like a Steam Deck and a desktop PC or Steam Machine, using whatever file sync tool you already use.

## 1. Automatic snapshots

![DeckInstall Saves tab](screenshots/saves.png)

DeckInstall takes a save snapshot:

- before **Uninstall**, **Adopt**, **Move to another disk** and **Restore**
- when the **Saves** tab refreshes after you finish playing a managed game

Snapshots are deduplicated, so unchanged saves don't take extra space. You can browse, create and restore them any time in the **Saves** tab. If you already have local saves, a restore takes a new safety snapshot first so you can go back.

> For games that keep saves somewhere under `$HOME`, DeckInstall only touches folders it recognizes as save folders. It always refuses shell files, `.ssh`, autostart entries and executables.

## 2. Syncing saves between devices

You have two ways to sync saves between a Steam Deck, a desktop PC and any other Linux machine:

### Option A: Direct LAN / Tailscale sync (no extra tools)

Open **Saves → Sync on LAN…** on both devices:

![DeckInstall LAN Save Sync dialog](screenshots/lan_sync.png)

1. On one device, open the **Share this device** tab and click **Start sharing**. DeckInstall starts a temporary TLS 1.3 server (using your system's `openssl`), shows a 6-digit code (`XXX-XXX`), the device ID fingerprint, and its LAN and Tailscale `IP:port` addresses. The server stops as soon as you close the window.
2. On the other device, open **Connect to a device**. Devices on the same Wi-Fi show up automatically, or you can type the `IP:port` (including a Tailscale IP) by hand. Enter the 6-digit code and click **Connect and sync**.
3. DeckInstall exchanges missing save revisions directly into a local replica and opens the standard Save Sync review window so you can check the plan and resolve any conflict. Wrong codes are blocked after 5 attempts.

### Option B: Syncing with a shared folder (Syncthing, rclone, rsync, SFTP)

Save Sync also works with a local folder kept in step by your sync tool.

Tools that work:

- Syncthing, the easiest choice for automatic device-to-device sync
- rclone, for example `rclone bisync` over SFTP, Google Drive or Nextcloud
- rsync over SSH
- SFTP mounted as a local folder

### Setup

1. Create a folder that your sync tool shares between your devices, for example `~/Syncthing/DeckInstall-Saves`.
2. On the first device, open **Saves → Sync with a folder…**, pick that folder, check the plan and click **Sync Now**. This sends your saves to the folder.
   - DeckInstall puts a hidden `.deckinstall-sync.json` file in the folder. That's how it tells a real sync folder apart from a drive that isn't mounted.
3. Wait until your sync tool has copied the folder, including `.deckinstall-sync.json`, to the second device. There, open **Saves → Sync with a folder…**, pick the same folder, check the plan and click **Sync Now**. If the second device already has different saves for a game, you get a **Conflict** and choose which one to keep.

### Conflicts and offline play

- Every sync writes a new ZIP to `<game>/revs/<rev_id>.zip`. Existing ZIPs are never changed.
- If you play offline on two devices, both versions are kept. On the next sync you see a **Conflict** with the device, date and size of each version. **Skip** is the default. When you pick one, DeckInstall saves it as a new version that replaces both.
- ZIPs that are only half copied or damaged show as *waiting*. They are never restored.
- If the sync folder is on a microSD card or USB drive that isn't mounted, DeckInstall marks it as **unavailable**. It doesn't create an empty folder in its place.

### Freeing space in the sync folder

DeckInstall never deletes old versions from the sync folder by itself, because a device that's been offline might still need them. When you want the space back, click **Clean up old versions** in the Save Sync dialog. It keeps the latest version of each game, the two versions before it and small history markers.

## 3. Sharing a microSD card between devices

You can move a microSD library between a Steam Deck and another Linux PC or Steam Machine.

- On an ext4 card, both game files and prefixes travel with the card. DeckInstall keeps a separate sync base for each device and uses portable IDs in the manifests, so moving the card doesn't trigger false syncs.
- On an exFAT or NTFS card, game files travel with the card but Wine prefixes stay on each device's internal disk. Use Save Sync to keep saves the same on both.
- If a newer DeckInstall wrote a newer manifest format to the card, an older DeckInstall still shows the game. It opens the manifest read-only and doesn't downgrade it.

## 4. Ludusavi import and export

In the **Saves** tab you can:

- export the selected game's saves in Ludusavi format
- import a Ludusavi backup folder. DeckInstall checks SHA-1 hashes and validates every path. Backups for games you haven't installed yet are kept as snapshots, and DeckInstall offers them when you install those games.
