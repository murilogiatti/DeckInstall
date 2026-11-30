# Configure Game and prefix tools

Select a game in the **Library** and click **Configure**, or double-click the game. This opens the **Configure Game** dialog.

Changes to Proton, launch options and shortcuts are shown as a preview, and they only take effect when you click **Apply**. Changing the game's executable is the exception. It saves as soon as you pick the new file.

## 1. Proton, GPU and FPS cap

**Proton.** Choose **Default** or pin a specific Proton build you have installed. In Steam mode, Default means Steam's Proton. In Standalone mode, it means the newest UMU-Proton.

- Standalone games on Default follow UMU-Proton updates on their own. The build they used before is remembered.
- If DeckInstall remembers a previous build, **Use previous version** goes back to it in one click.

**GPU / PRIME offload.** On laptops and PCs with two GPUs (for example an AMD or Intel integrated GPU plus an NVIDIA or Radeon card), you can make the game use the dedicated GPU. This sets `__NV_PRIME_RENDER_OFFLOAD` or `DRI_PRIME=1`.

**FPS cap.** Choose **Off**, **Half the screen**, **Same as the screen**, a preset (`30`, `40`, `45`, `60`, `90`, `120`, `144`) or **Other…** for any value from `10` to `500`. DeckInstall applies the cap through `DXVK_CONFIG` (`dxgi.maxFrameRate` / `d3d9.maxFrameRate`), `VKD3D_FRAME_RATE`, and MangoHud where it's available.

## 2. More options: fixes, OptiScaler and launch options

### Valve and UMU game fixes

Some games have known fixes in Valve's Proton `default_compat_config` or in `umu-protonfixes`. DeckInstall reads those files as data (through the AST) and never runs them. When your game has fixes listed, you see the environment variables, arguments and DLL fixes, and you can turn each one on.

### OptiScaler (DLSS, FSR, XeSS)

OptiScaler works with 64-bit Windows games that ship an upscaler (DLSS, FSR 2 or newer, XeSS or Streamline) and use DirectX 11, DirectX 12, Vulkan or a graphics API DeckInstall couldn't detect. `x86` and `ARM64` executables are not supported.

You can set:

- the upscaler: Auto (picks the best one for your GPU), NVIDIA DLSS, AMD FSR 2.1, 2.2 or 3.1, or Intel XeSS
- frame generation: Auto, Upscale only, OptiFG or Nukems (DLSSG-to-FSR3)
- GPU spoofing (DXGI)
- the in-game overlay menu, opened with the `Insert` key

DeckInstall picks a safe proxy DLL (`dxgi.dll` or another) so it doesn't clash with ReShade or OnlineFix. Every install is logged in a journal. DLLs that would be overwritten are backed up as `.deckinstall.bak`, and if something fails the install rolls back. You can remove OptiScaler cleanly at any time.

### Launch options

Each switch below sets an option that UMU-Proton 11, DXVK or VKD3D-Proton reads. Options that only work on certain hardware are hidden or greyed out, with a note explaining why, when they don't apply to your GPU.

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

## 3. Game files, modes and shortcuts

**Executable.** Pick which `.exe` starts the game, or open the game folder in your file manager.

**Switching modes.** **Run with Steam…** and **Run standalone…** move a managed game between Steam mode and Standalone mode. Game files, prefix and saves stay where they are.

- Going to Steam mode removes the Standalone menu and desktop launchers, links `compatdata/<appid>` to the existing prefix and adds the Steam shortcut.
- Going to Standalone mode removes your Steam shortcut and creates the menu and desktop launchers you picked. If another Steam account still uses the `compatdata`, it is kept.

**Shortcuts.** For Standalone games, turn the application menu and desktop launchers on or off.

## 4. Wine prefix and tools

- **Install Dependencies (winetricks)…** runs the `winetricks` that comes with UMU-Proton through `umu-run winetricks`, inside the same Steam Runtime container as the game. It skips anything already installed in the prefix. If the selected Proton doesn't include Winetricks, the button is greyed out and tells you to select UMU-Proton first.
- **Run `.exe` in Prefix…** starts an `.exe` or `.msi` inside the game's Wine prefix. Use it for patches, trainers, mod managers or redistributables.
- The Wine tools open `winecfg`, `regedit` or `taskmgr`, or change the Windows version the prefix reports (`win10`, `win11`, `win7` and others).
- **Move Compatdata to microSD…** and **Restore Compatdata to Internal Storage…** move the `compatdata` folder of a Steam shortcut DeckInstall doesn't manage to or from a microSD card.
- **Commands before/after the game…** runs your own shell commands before a Standalone game starts or after it closes. For example, you could switch display profiles or sync an external mod tool.
- **View Last Execution Log…** opens the game's run log. Managed games keep their last 5 `run.log` files. Steam shortcuts show the older `<name>.log` if there is one.
