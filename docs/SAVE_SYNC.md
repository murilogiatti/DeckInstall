# Save sync and backups

Use the **Saves** tab to keep a local copy before making changes, recover an earlier save, or carry your progress to another Linux device. For a portable backup, the **All games at once** section can create or restore a single ZIP.

## Automatic snapshots

![DeckInstall Saves tab](screenshots/saves.png)

DeckInstall can take a save snapshot before operations such as uninstalling, adopting or moving a game. With after-play snapshots enabled, refreshing **Saves** after a recorded game session can also create a copy. Unchanged saves reuse the previous snapshot. To make a copy yourself, select a game and click **Keep a copy now**. Use **Restore a copy...** to return to an earlier save. DeckInstall backs up existing saves before restoring a snapshot.

Under **Automatic copies**, **Snapshots kept per game** defaults to 3 and accepts 1 to 50. DeckInstall counts the newest regular snapshots across both `~/Games/saves/snapshots` and the legacy `~/Backups/DeckInstall/snapshots` folder for each game. Lowering the limit can remove older regular copies immediately. Ludusavi imports and safety copies made before a restore, import or sync pull are kept outside this limit.

For games that store saves under your home directory, DeckInstall restricts backup and restore to recognized save paths. Shell startup files, `.ssh`, autostart entries and executables are blocked.

## Sync saves between devices

Use direct sync when two devices can reach each other on a local network or through Tailscale. A shared folder works well when devices are online at different times and a file sync tool can deliver changes later. Close the game before syncing so its save files are ready to copy.

### Option A. Direct LAN or Tailscale sync

**Sync on LAN…** exchanges save revision ZIPs already published to each device's local LAN replica. The standard Save Sync dialog is where you publish current game saves to that replica and apply incoming versions.

![DeckInstall LAN Save Sync dialog](screenshots/lan_sync.png)

1. On each device with saves you want to share, open **Saves > Sync with a folder...**. Set **Sync folder** to `~/Games/saves/lan_sync_replica`, review the plan and click **Sync Now** to publish its current saves. Repeat this before sharing progress from a later play session.
2. On one device, open **Saves > Sync on LAN…**, choose **Share this device**, and click **Start sharing**. Keep the window open. It shows the host address and port, a six-digit code and a short certificate fingerprint labeled **Device ID**. DeckInstall uses the system's `openssl` to create a temporary certificate. The connection supports TLS 1.3 and allows TLS 1.2 as a fallback.
3. On the other device, open **Saves > Sync on LAN… > Connect to a device**. Select the host from the UDP discovery list or enter the host's `IP:port` directly. For Tailscale, enter the host's Tailscale IPv4 address with the port shown in the sharing window. Enter the six-digit code and click **Connect and sync**.
4. DeckInstall exchanges missing revisions in both directions. In the Save Sync window that opens on the connecting device, check that **Sync folder** points to `~/Games/saves/lan_sync_replica`. Enter that path if a different folder is shown, then click **Reload**, review the plan and click **Sync Now**. If the sharing device also received revisions, stop sharing and review the same replica there through **Sync with a folder...**.
5. For a third device or more, repeat the exchange one pair at a time. A revision can travel through a device that already has it. If you publish a new revision or resolve a conflict after an exchange, connect again to pass that update on.

Five failed pairing attempts lock the sharing session. Click **Stop sharing** and then **Start sharing** to generate a new code. Closing the sharing window also stops the server. For connection problems, see [LAN or Tailscale Save Sync cannot connect](TROUBLESHOOTING.md#lan-or-tailscale-save-sync-cannot-connect).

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
