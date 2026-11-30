# Configure a game and its Wine prefix

Select a game in the **Library** and click **Configure**, or double-click the game. This opens the **Configure Game** dialog.

Click **Apply** to save Proton and launch option changes. The executable picker, mode switch and shortcut controls save through their own actions.

## Switch mode or change the executable

The dialog starts with **Runs with** and **Executable**. The first row shows the game's mode. For a game managed by DeckInstall, it also shows the mode switch when available. The second row shows which file starts the game.

- **Run with Steam…** removes the Standalone menu and desktop launchers, links `compatdata/<appid>` to the existing prefix and adds the Steam shortcut.
- **Run standalone…** removes the Steam shortcut and creates the menu or desktop launchers you choose. DeckInstall keeps the `compatdata` link if another Steam account still uses it.

Your game files, prefix and saves stay in place when you switch modes. In Standalone mode, use **More options > Mode and shortcuts** to show or hide the menu and desktop launchers.

For a managed game, pick another detected `.exe` from **Executable**. DeckInstall saves the choice immediately and automatically queues a shortcut repair when you change the executable from the game's managed Steam shortcut. Close Steam to let DeckInstall apply the queued change. To inspect the game folder, open **More options** and use **Open folder** in **Game files**.

## Proton, GPU and FPS cap

Choose **Default** or pin an installed Proton build. In Steam mode, Default uses Steam's Proton. In Standalone mode, Default follows the newest UMU-Proton. If an update causes trouble, click **Use previous version** under the prefix details when a previous build is available.

On a PC with integrated and dedicated graphics, use the GPU setting to run the game on the dedicated card. DeckInstall sets `__NV_PRIME_RENDER_OFFLOAD` or `DRI_PRIME=1` for PRIME offload.

To limit the frame rate, choose a preset (`30`, `40`, `45`, `60`, `90`, `120`, `144`) or **Other…** for a value from `10` to `500`. When DeckInstall can read the screen's refresh rate, it also offers **Half the refresh rate** and **Match the refresh rate**. Choose **Unlimited** to turn off the cap. DeckInstall applies the cap through `DXVK_CONFIG` (`dxgi.maxFrameRate` / `d3d9.maxFrameRate`), `VKD3D_FRAME_RATE` and MangoHud where available.

## Fixes, OptiScaler and launch options

Expand **More options** to see the game-specific settings.

### Valve and UMU game fixes

DeckInstall reads known fixes from Valve's Proton `default_compat_config` and `umu-protonfixes` by parsing the files as data. If it finds fixes for your game, you can review the environment variables, arguments and DLL rules and enable them individually.

### OptiScaler (DLSS, FSR, XeSS)

OptiScaler works with 64-bit Windows games that ship an upscaler (DLSS, FSR 2 or newer, XeSS or Streamline) and use DirectX 11, DirectX 12, Vulkan or a graphics API DeckInstall couldn't detect. `x86` and `ARM64` executables are not supported.

Choose **Auto** to let DeckInstall pick an upscaler for your GPU, or select FSR 2.1, FSR 2.2, FSR 3.1, XeSS or DLSS. The bulk OptiScaler dialog in the Library uses those same upscaler names when it lists compatibility results.

For frame generation, choose **Auto**, **Upscale only**, **OptiFG** or **Nukems** (DLSSG-to-FSR3). You can also set DXGI GPU spoofing and enable the in-game menu, which opens with `Insert`.

DeckInstall picks a safe proxy DLL (`dxgi.dll` or another) so it doesn't clash with ReShade or OnlineFix. Every install is logged in a journal. DLLs that would be overwritten are backed up as `.deckinstall.bak`, and if something fails the install rolls back. You can remove OptiScaler cleanly at any time.

### Launch options

These controls set options for Proton, DXVK, VKD3D-Proton or launch helpers. Hardware-specific options may be hidden or disabled on your system.

| Option in the app | Variable or config | When to use it |
|---|---|---|
| System performance mode | `gamemoderun` | Asks for the CPU performance governor and higher I/O priority while you play. Needs `gamemoderun` installed. |
| Show FPS and hardware use *(Standalone only)* | `MANGOHUD=1` | Shows the MangoHud overlay. You can pick the detail level (`Default (MangoHud.conf)` or `1` to `4`) and one of 6 screen positions. Steam mode uses Steam's own overlay instead. |
| Shader cache for this game *(on by default)* | `PROTON_LOCAL_SHADER_CACHE=1` | Keeps this game's shaders separate to cut down on stutter. Turning it off writes `=0`. |
| OpenGL instead of Vulkan | `PROTON_USE_WINED3D=1` | For older DirectX games or GPUs without Vulkan. |
| Turn off fast sync (fsync) | `PROTON_NO_FSYNC=1` | Try this if a game hangs or crashes because of futex sync. |
| Turn off kernel sync (NTSYNC) | `PROTON_NO_NTSYNC=1` | Try this on kernels with NTSYNC if a game misbehaves. |
| DirectX 8 via Vulkan | `PROTON_DXVK_D3D8=1` | Runs DirectX 8 through DXVK instead of WineD3D. |
| Hide DirectX 11 | `PROTON_NO_D3D11=1` | Makes games with a broken DX11 path fall back to DX9 or DX10. |
| Fix memory crashes | `PROTON_HEAP_DELAY_FREE=1` | Fixes use-after-free crashes in older Windows games. |
| Old OpenGL games | `PROTON_OLD_GL_STRING=1` | For old OpenGL games that crash on a long extension list. |
| Sharp pixel scaling | `WINE_FULLSCREEN_INTEGER_SCALING=1` | Keeps pixel art crisp in low-resolution fullscreen games. |
| Turn off the controller helper (Xalia) | `PROTON_USE_XALIA=0` | Use it if Xalia gets in the way of the game's own gamepad support. |
| Turn off NVIDIA features (NVAPI) *(NVIDIA)* | `PROTON_DISABLE_NVAPI=1` | Fixes crashes or broken features tied to NVAPI. |
| Show the NVIDIA card as AMD *(NVIDIA)* | `PROTON_HIDE_NVIDIA_GPU=1` | Reports the GPU as AMD when a game has NVIDIA-specific bugs. |
| Show the Intel card as AMD *(Intel)* | `DXVK_CONFIG=dxgi.customVendorId=1002` | For games that misdetect Intel Arc or Xe GPUs. |
| Faster DirectX 12 on NVIDIA (experimental) *(NVIDIA 595+)* | `VKD3D_CONFIG=descriptor_heap` | Turns on the VKD3D-Proton descriptor heap path on NVIDIA driver 595 and newer. |
| Use the game's own `dxgi.dll` | `WINEDLLOVERRIDES=dxgi=n,b` | Loads a `dxgi.dll` from the game folder, such as ReShade, a wrapper or a mod. |
| DLL overrides | `WINEDLLOVERRIDES` | Your own native/builtin DLL override rules. |
| Write a detailed log | `UMU_LOG=1` `PROTON_LOG=1` | Writes verbose UMU and Proton logs for troubleshooting. |
| Final launch line | Raw launch options | Lets you edit the final launch line by hand. |

When DeckInstall rewrites a launcher, it drops old GE-Proton variables that UMU-Proton 11 no longer reads. When it updates an outdated launcher, it keeps the old one as a `.prev` copy.

### Preferences for the next install

When DeckInstall saves launch preferences in v0.44.0, it remembers only the general settings for the next install. These are system performance mode, MangoHud and its display settings, the FPS cap, the local shader cache and GPU offload. Compatibility workarounds, custom launch text and DLL overrides are excluded from the saved preferences. If you just upgraded and still see a workaround or DLL override from an older version, review the new game's launch options before installing.

## Wine prefix and tools

- **Install Dependencies (winetricks)…** runs the `winetricks` that comes with UMU-Proton through `umu-run winetricks`, inside the same Steam Runtime container as the game. It skips anything already installed in the prefix. If the selected Proton doesn't include Winetricks, the button is greyed out and tells you to select UMU-Proton first.
- **Run `.exe` in Prefix…** starts an `.exe` or `.msi` inside the game's Wine prefix. Use it for patches, trainers, mod managers or redistributables.
- In the Winetricks dialog, the Wine tools open `winecfg`, `regedit` or `taskmgr`, or change the Windows version the prefix reports (`win10`, `win11`, `win7` and others).
- **Move Compatdata to microSD…** and **Restore Compatdata to Internal Storage…** move the `compatdata` folder of a Steam shortcut DeckInstall doesn't manage to or from a microSD card.
- **Commands before/after the game…** runs your own shell commands before a Standalone game starts or after it closes. For example, you could switch display profiles or sync an external mod tool.
- **View Last Execution Log…** opens the game's run log. Managed games keep their last 5 `run.log` files. Steam shortcuts show the older `<name>.log` if there is one.
