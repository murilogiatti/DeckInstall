# Library and bulk actions

DeckInstall opens on the **Library** tab. It lists three kinds of games:

- games DeckInstall manages, in Steam mode or Standalone mode
- your existing non-Steam shortcuts in Steam
- games it found in other launchers (Heroic, Lutris, Bottles, Hydra or UMU), shown as `External`

The basic flow is simple: select a game, then use the row of buttons below the list.

## 1. List view and Covers view

The **List** and **Covers** buttons at the top right switch between the two views. DeckInstall remembers your choice.

![DeckInstall Library list view](screenshots/library_list.png)

List view is a sortable table. Its columns are:

| Column | Shows |
|---|---|
| Name | The game name. Favorites have a `★`. |
| Source | `Steam`, `Standalone` or the name of the external launcher. |
| Proton / Runner | The Proton build or runner the game uses. |
| Graphics | DirectX 8 to 12, Vulkan, OpenGL, DirectDraw or Glide. DeckInstall reads this from the game files without starting the game. |
| Engine | Unity, Unreal 1 to 5, Godot, RE Engine, Frostbite, Creation, Source 2, RPG Maker and others, with the version when it can find one. |
| Size | Space used on disk. |
| Executable | The file that starts the game. |

Click a column header to sort by it. Hover over a game's name to see how long you've played it, for games started through DeckInstall.

Covers view shows portrait covers from artwork already on disk. Games without a cover get a tile with their initials. Click a cover to select the game for the buttons below. Press `Delete` to start **Uninstall**, the same as in List view.

![DeckInstall Library covers view](screenshots/library_grid.png)

In either view, double-click a game to open **Configure**.

## 2. Search, filters and shortcuts

- `Ctrl+F` searches the Library as you type. It matches name, source, runner, graphics, engine and path. **Clear filters** resets the search and the filter buttons.
- The filter buttons are `All`, `Steam`, `Standalone`, `External` and `★ Favorites`.
- `Ctrl+Tab` and `Ctrl+Shift+Tab` move between **Library**, **Install game**, **Saves** and **Settings**.
- If some games live on a microSD card or USB disk that isn't mounted, a banner above the Library lists them. They come back once you mount the disk.
- **Refresh** scans Steam shortcuts, DeckInstall libraries and external launchers again.

Can't find a game you just copied to a new folder? Add that folder in **Install game > Scan Folders…**. The Library rescans once when you close the dialog.

## 3. Actions for the selected game

All actions for the selected game are in the row of buttons under the list or grid. There are no hidden right-click menus.

| Action | What it does |
|---|---|
| Play / Stop | Starts the game like Steam does. It shows *Loading…* while starting and *Stop* while running. You can run several games at once, and closing DeckInstall never closes a game. If free RAM plus swap is under 8 GiB, it warns you first. *Cancel* is the default. |
| Configure | Opens [Configure Game](CONFIGURE_GAME.md). The header at the top shows the game's **Mode** and **Executable**. Below it you set Proton, GPU, FPS cap, launch options, OptiScaler, files, prefix tools and logs. |
| ★ Favorite | Adds the game to the `★ Favorites` filter, or removes it. |
| Artwork | Downloads covers, hero images and logos from SteamGridDB. You need a SteamGridDB API key in **Settings > Preferences and System**. |
| Move to another disk… | Moves the game to another DeckInstall library on a microSD card or USB disk. The prefix and cache move too if the target filesystem supports Linux permissions. DeckInstall takes a save snapshot first, uses `syncfs` so the data is really written, and keeps a recovery journal in case of a crash. |
| Uninstall | For games DeckInstall manages, it reads the `.deckinstall.json` manifest and lists everything it will remove: game files, prefix, save snapshot, Steam link, menu and desktop shortcuts, artwork, OptiScaler, cache and logs. Each item shows how much space it frees. A prefix shared with another game is never deleted. For plain Steam shortcuts, it removes the shortcut. |

After an uninstall, DeckInstall may offer to review related leftovers. That takes you to **Settings > Cleanup**, where **Open folder** and **Backup saves (.zip)** let you check an item and keep its saves before removing it.

External games get two extra buttons:

- **Add to Steam** creates a Steam shortcut for the game. It warns you if Steam already has a shortcut pointing to it.
- **Import Saves to…** copies saves from the external game's Wine prefix into the prefix of a Steam or Standalone game.

To bring an external game fully under DeckInstall, use **Install game > Adopt games…** instead. See [Installing and adopting games](INSTALL_AND_ADOPT.md#2-adopting-games-you-already-have).

## 4. Changing many games at once

The **All games at once** card below the Library has three tools:

- **Proton of several games…** shows the Proton version of every DeckInstall game and Steam shortcut, and lets you change them all in one go or set them back to **Default**.
- **OptiScaler in several games…** installs, updates or removes OptiScaler in DeckInstall games, Steam shortcuts and Steam library games. It checks compatibility for each game. In Desktop Mode, Steam closes and reopens once. In Gaming Mode, the Steam changes wait until Steam closes.
- **Fetch missing artwork** downloads covers, banners and logos from SteamGridDB for games that don't have them yet.

## 5. Streaming a game to another screen

Games in Steam mode are Steam shortcuts, so Steam Remote Play and Steam Link can stream them like any other Steam game. Start the stream from Steam, not from DeckInstall.

For Standalone games, Sunshine and Moonlight are the usual choice. DeckInstall includes a helper that detects Sunshine (or Apollo) and Moonlight and can add your games to Sunshine's `apps.json` without touching apps you added yourself. It doesn't have a button in v0.44.0 yet. See [Streaming to another screen](../README.md#streaming-to-another-screen) in the main README.
