# Installing & Adopting Games

The **Install game** tab handles both new installations (folders and Windows installers) and adopting existing games from other launchers.

## 1. The 3-Step Install Flow

### Step 1 — Pick the Source
- **Automatic game scan:** By default, DeckInstall scans your home folder (skipping hidden folders, prefixes, caches, and `node_modules`) plus eligible mounted filesystems discovered from `/proc/self/mountinfo` (such as microSD cards and USB disks).
  - Only Windows games are listed (detected via graphics API imports or recognized engines). Tick **Also show other programs found** to list non-game Windows programs/installers.
  - Click **Scan Folders…** to add custom folders, toggle defaults off, or restore defaults.
- **Browse or drag and drop:** Drop a game folder or Windows installer (`.exe` / `.msi`) directly onto the page, or click **Browse…**.
  - *Archives:* Extract `.zip`, `.rar`, or `.7z` archives first with your file manager.
  - *Windows games only:* Native Linux binaries and `.sh` installers are refused with an explanation.
  - When you pick an installer (`.exe` / `.msi`), click **Run Setup / Install** to unpack/run it into the library chosen in Step 3 before finalizing the game entry.

### Supported Windows Installers
| Installer Type | How DeckInstall Handles It |
|---|---|
| **Extracted game folder** | Ranks 32/64-bit `.exe` files (skipping helpers/redistributables), copies or installs in place, and creates the manifest and prefix. |
| **GOG offline installer** | Unpacked directly with `innoextract` when installed (falls back to running via Proton if `innoextract` is missing or fails). Sets `STORE=gog` when product metadata is detected and matches the `umu` `GAMEID` when available (else `umu-default`). |
| **FitGirl / DODI repacks** | Runs with `WINE_LARGE_ADDRESS_AWARE=0` inside a throwaway installer prefix whose Wine drive letters are limited to `C:`, the installer folder (`I:`), and the library (`D:`). Detects `unarc.dll` failures with a clear message. |
| **Inno Setup / NSIS / MSI / InstallShield** | Runs via Proton (Inno Setup receives `/DIR=` pointing at the library; MSI runs via `msiexec`). |

### Step 2 — Game & Warnings
- Confirm or edit the **Game name** and **Executable** (you can switch the detected `.exe` with **Pick an executable…**).
- **Artwork preview:** Automatically previews matching Steam Store artwork when a title or `steam_appid.txt` is matched.
- **Duplicate detection:** If a game with the same folder, Steam AppID, or name is already in your library, DeckInstall warns you and shows the existing destination (*Cancel* is the default; you can still choose to install another copy).
- **Anti-cheat warning:** Warns before installing a game that ships known kernel/Windows anti-cheat files.
- **Pre-existing saves:** If DeckInstall already holds a local save snapshot or imported Ludusavi backup for that title, it offers to restore it after installation (*No* is the default).

### Step 3 — Where and How It Runs
New installs start with a summary of the options you used last time (Proton, GPU/PRIME, FPS cap, and shader cache can also be fine-tuned afterward in **Configure**):
- **Mode:** **Steam mode** (uses Steam's own Proton by default) or **Standalone mode** (uses UMU-Proton by default). SteamOS offers only Steam mode; systems without Steam offer only Standalone mode.
- **Destination library:** Internal (`~/DeckInstall`) or a mounted microSD/USB (`<disk>/DeckInstall`). On `exFAT`/`NTFS`, game files go to the external disk while the Wine prefix stays on internal storage.
- **Install (keep files where they are):** Keeps an extracted folder in place instead of moving/copying it into `Games/`.
- **Shortcuts & Steam reopen:** Steam mode adds a Steam shortcut and offers **Reopen Steam after adding (Steam only)**; Standalone mode offers application menu and/or desktop shortcuts.
- **OnlineFix / Goldberg / CODEX:** Automatically detects and applies required DLL overrides.

## 2. Adopting Existing Games (`Adopt games…`)

Click **Adopt games…** on the **Install game** tab to bring games already installed elsewhere into DeckInstall:
- **Supported sources:** **Hydra** (including games inside `drive_c`), **Heroic**, **Lutris**, **Bottles**, **UMU prefixes**, **Old Steam shortcuts**, and **Loose folders**.
- **Flexible per-game options:** Choose whether to move the game folder or keep it in place (when eligible), whether to move a dedicated prefix or only copy saves (shared/protected prefixes always stay in place and only have saves copied), pick the Proton version, and choose whether to keep or remove an existing Steam shortcut.
- **Safety:** Takes a save snapshot first when a valid prefix exists, writes an on-disk crash journal (`~/.local/state/DeckInstall/adoptions/`), and attempts automatic rollback on error. If power is lost mid-adoption or rollback is incomplete, DeckInstall warns you at the next startup and never deletes ambiguous copies.

## 3. Migrating Legacy `~/Games` Installations

If DeckInstall finds games installed by older versions in the legacy `~/Games` layout, it offers a one-step migration into your current library at startup — taking a save snapshot first and recording a migration journal for rollback on failure.
