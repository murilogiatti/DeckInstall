# Save sync and backups

Use the **Saves** tab to keep a local copy before making changes, recover an earlier save, or carry your progress to another Linux device. For a portable backup, the **All games at once** section can create or restore a single ZIP.

## Automatic snapshots

![DeckInstall Saves tab](screenshots/saves.png)

DeckInstall can take a save snapshot before operations such as uninstalling, adopting or moving a game. With after-play snapshots enabled, refreshing **Saves** after a recorded game session can also create a copy. Unchanged saves reuse the previous snapshot. To make a copy yourself, select a game and click **Keep a copy now**. Use **Restore a copy...** to return to an earlier save. DeckInstall backs up existing saves before restoring a snapshot.

Under **Automatic copies**, **Snapshots kept per game** defaults to 3 and accepts 1 to 50. DeckInstall counts the newest regular snapshots across both `~/Games/saves/snapshots` and the legacy `~/Backups/DeckInstall/snapshots` folder for each game. Lowering the limit can remove older regular copies immediately. Ludusavi imports and safety copies made before a restore, import or sync pull are kept outside this limit.

For games that store saves under your home directory, DeckInstall restricts backup and restore to recognized save paths. Shell startup files, `.ssh`, autostart entries and executables are blocked. During sync restore, `game/` entries are also confined to the game's save folders on this device; if any entry falls outside them, the whole backup is rejected and nothing is restored.

## Sync saves between devices

Use direct sync when two devices can reach each other on a local network or through Tailscale. A shared folder works well when devices are online at different times and a file sync tool can deliver changes later. Close the game before syncing so its save files are ready to copy.

### Option A. Direct LAN or Tailscale sync

**Sync on LAN…** automatically publishes each device's newer local saves into its local LAN replica (`~/Games/saves/lan_sync_replica`) before exchanging revision ZIPs in both directions. It never overwrites local saves automatically; the standard Save Sync review window opens so you can apply incoming versions or resolve conflicts safely.

![DeckInstall LAN Save Sync dialog](screenshots/lan_sync.png)

1. Open **Saves > Sync on LAN…** on both devices. Each device automatically publishes its newer local saves to its replica, starts a temporary encrypted server (TLS 1.3 with TLS 1.2 fallback via your system's `openssl`), and shows its six-digit code, `IP:port` addresses (LAN and Tailscale), and short **Device ID** right at the top.
2. On whichever device you want to connect from, click the other device in the list below (or type its `IP:port` for Tailscale), enter the six-digit code shown at the top of the other screen, and click **Connect and sync**.
3. On the first connection, both screens show the same 6-digit confirmation number (for example `482 915`). Compare them and click **The codes match** on both devices. If the numbers differ, cancel: another device on the network may be intercepting the connection. Only after both confirm do the devices exchange a 256-bit pairing token (stored with `0600` permissions in `~/.config/DeckInstall/lan_trusted_peers.json`) and pin the peer's TLS certificate fingerprint. Future syncs show a **✓ Paired** badge and reconnect with one click without re-entering a code. Use **Forget device** to revoke a saved pairing at any time.
4. DeckInstall exchanges missing revisions in both directions over mutually authenticated TLS and opens the Save Sync review window directly on `~/Games/saves/lan_sync_replica` (without changing your configured shared-folder path). Review the plain-language plan (Receive, Send, Conflict, Up to date) and click **Sync Now** to apply incoming saves (games installed only on the other device stay safely stored in the replica as backups). When you close the LAN Sync window on the receiving device, its Save Sync review opens automatically if it received new revisions.
5. For a third device or more, repeat the exchange one pair at a time. A revision can travel through a device that already has it. If you publish a new revision or resolve a conflict after an exchange, connect again to pass that update on.

Devices running DeckInstall 0.45 or older must be updated to 0.46 before they can pair (the pairing protocol changed). Five failed pairing attempts from the same IP lock code pairing for that host. Click **New code** to generate a fresh code. Closing the window stops the server automatically. For connection problems, see [LAN or Tailscale Save Sync cannot connect](TROUBLESHOOTING.md#lan-or-tailscale-save-sync-cannot-connect).

### Option B. Sync with a shared folder

DeckInstall reads and writes a folder it can access on each device. Syncthing can keep a copy on each device automatically. You can also use `rclone bisync` with a supported remote, such as SFTP, Google Drive or Nextcloud, run `rsync` over SSH in the direction needed to deliver each device's changes, or mount SFTP as a local folder.

1. Create the shared folder, for example `~/Syncthing/DeckInstall-Saves`. If you mount a remote folder or use removable storage, make sure it is mounted before starting.
2. On the first device, open **Saves > Sync with a folder...** and choose the folder. Check the plan and click **Sync Now**. A **PUSH** sends local saves to the folder. DeckInstall creates a hidden `.deckinstall-sync.json` marker when it initializes the folder.
3. Wait for your sync tool to deliver the entire folder, including the hidden marker and the revision ZIPs. On the next device, select its local copy of the folder in **Saves > Sync with a folder...**. Review the plan and click **Sync Now**. A **PULL** restores the shared version on this device.
4. After playing, close the game and sync to the folder again. Let the file sync tool finish before you review or apply changes on the next device.

If a folder you used before is unavailable or loses its marker, check the mount or wait for the marker to arrive. DeckInstall leaves the missing sync folder alone.

### Review conflicts and changes safely

Each new shared revision is stored in its own ZIP at `<game>/revs/<rev_id>.zip`. DeckInstall can keep both versions when you play offline on two devices. The review may also show a conflict on the first sync if both devices already have different saves.

Select a game in the review and click **Preview (Dry-Run)** to inspect the files before applying changes.

- Compare the device, date, size and file count for the shared versions. Use **Keep Local (Push)** to publish the saves on this device, or **Use Remote (Pull)** or the named device option to restore a verified shared version. Resolving several shared versions can publish a new revision that supersedes them in the sync history. A pull makes a safety copy of existing local saves before restoring.
- Choose **Skip**, the default, if you are unsure. Incomplete or damaged ZIPs can appear as waiting and cannot be restored. Give the transfer time to finish, then click **Reload**.
- If the newest shared revisions (the remote heads) change while you are reviewing, click **Reload** and review the new plan before confirming, especially before choosing a conflict winner. A push can stop if it encounters an unexpected shared version, and a pull of a specific version can stop if that version is no longer current.

### Free space in the sync folder

Old shared revisions stay until you choose **Clean up old versions…** and confirm. Cleanup keeps each current revision, two generations of its ancestors, and small history markers for the older ZIPs it removes. A tool that mirrors deletions can remove those ZIPs from the other devices too.

## Share a microSD card between devices

On an ext4 card, the game files and prefixes can travel together. DeckInstall uses portable IDs in the manifests and keeps a separate record of the last sync on each device. On an exFAT or NTFS card, game files can travel with the card and Wine prefixes stay on each device's internal disk. Use Save Sync to carry progress between those prefixes.

If an older DeckInstall opens a card with a newer manifest format, it can show the game and opens the manifest read-only.

## Import or export with Ludusavi

In **Saves**, select a game to export its saves in Ludusavi format, or choose the import action and select a Ludusavi backup folder. DeckInstall checks SHA-1 hashes and validates paths on import. It keeps backups for games you have yet to install as snapshots and offers them during installation.
