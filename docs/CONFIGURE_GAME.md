# Configuring Games, Launch Options & Prefix Tools

Select any game in the **Library** and click **Configure** (or double-click it) to open the unified **Configure Game** dialog. Changes to Proton, launch options, and shortcuts are previewed before clicking **Apply** (switching the game executable saves immediately upon selection).

## 1. Proton, GPU & Frame Cap

- **Proton:** Choose **Default** (Steam's Proton in Steam mode; newest UMU-Proton in Standalone mode) or pin a specific installed Proton build.
  - **Use previous version:** Available for managed games with a recorded previous Proton build for one-click rollback.
  - Default Standalone games automatically follow UMU-Proton updates while keeping their previous build recorded for rollback.
- **GPU / PRIME offload:** On hybrid systems (e.g. AMD/Intel iGPU + dedicated NVIDIA or Radeon GPU), toggle dedicated GPU offload (`__NV_PRIME_RENDER_OFFLOAD` / `DRI_PRIME=1`).
- **FPS cap:** Choose **Off**, **Half the screen**, **Same as the screen**, fixed presets (`30`, `40`, `45`, `60`, `90`, `120`, `144`), or **Other…** (custom `10`–`500` FPS). Applied via `DXVK_CONFIG` (`dxgi.maxFrameRate` / `d3d9.maxFrameRate`), `VKD3D_FRAME_RATE`, and MangoHud where available.

## 2. More Options — Fixes, OptiScaler & Launch Options

### Valve & UMU Game Fixes
When a game matches Valve's Proton `default_compat_config` or `umu-protonfixes` (read statically via AST, never executed), DeckInstall lists applicable environment, argument, and DLL fixes you can toggle on.

### OptiScaler (DLSS / FSR / XeSS)
Available for 64-bit Windows games (`x86` and `ARM64` executables are rejected) that ship an upscaler (DLSS, FSR 2+, XeSS, or Streamline) and run on DirectX 11/12, Vulkan, or an undetermined graphics API:
- **Upscaler:** Auto (recommended for your GPU), NVIDIA DLSS, AMD FSR 2.1 / 2.2 / 3.1, or Intel XeSS.
- **Proxy DLL:** Automatically selects a safe proxy (`dxgi.dll`, etc.) to avoid clashes with ReShade or OnlineFix.
- **Frame Generation:** Auto, Upscale only, OptiFG, or Nukems (DLSSG-to-FSR3).
- **GPU Spoofing (DXGI)** and **Enable in-game overlay menu (`Insert` key)**.
- **Safe Install / Remove:** Installations are journaled, back up conflicting DLLs as `.deckinstall.bak`, roll back automatically on error, and can be cleanly removed at any time.

### Launch Options Exposed in Configure Game
Every toggle maps to options read by UMU-Proton 11 / DXVK / VKD3D-Proton (hardware-specific options are hidden or greyed out with a reason when they do not apply to your GPU):

| UI Option | Variable / Config | When to use |
|---|---|---|
| **System performance mode** | `gamemoderun` | Requests CPU performance governor and I/O priority while playing (requires `gamemoderun`). |
| **Show FPS and hardware use** *(Standalone only)* | `MANGOHUD=1` | MangoHud overlay with detail level (`Default (MangoHud.conf)` or `1`–`4`) and screen position (6 corners/edges). Steam mode uses Steam's built-in overlay. |
| **Shader cache for this game** *(on by default)* | `PROTON_LOCAL_SHADER_CACHE=1` | Keeps shaders separated per game to reduce stutter; turning it off writes `=0`. |
| **OpenGL instead of Vulkan** | `PROTON_USE_WINED3D=1` | Fallback for older DirectX games or GPUs without Vulkan support. |
| **Turn off fast sync (fsync)** | `PROTON_NO_FSYNC=1` | Workaround if a game hangs or crashes with futex sync. |
| **Turn off kernel sync (NTSYNC)** | `PROTON_NO_NTSYNC=1` | Fallback on kernels with NTSYNC if a game misbehaves. |
| **DirectX 8 via Vulkan** | `PROTON_DXVK_D3D8=1` | Routes DirectX 8 through DXVK instead of WineD3D. |
| **Hide DirectX 11** | `PROTON_NO_D3D11=1` | Forces games with broken DX11 paths to fall back to DX9/DX10. |
| **Fix memory crashes** | `PROTON_HEAP_DELAY_FREE=1` | Fixes use-after-free crashes in older Windows games. |
| **Old OpenGL games** | `PROTON_OLD_GL_STRING=1` | Workaround for legacy OpenGL games that crash on long extension lists. |
| **Sharp pixel scaling** | `WINE_FULLSCREEN_INTEGER_SCALING=1` | Crisp pixel-art scaling for low-resolution fullscreen games. |
| **Turn off the controller helper (Xalia)** | `PROTON_USE_XALIA=0` | Turn off if Xalia interferes with a game's native gamepad handling. |
| **Turn off NVIDIA features (NVAPI)** *(NVIDIA)* | `PROTON_DISABLE_NVAPI=1` | Fixes crashes or broken features tied to NVAPI. |
| **Show the NVIDIA card as AMD** *(NVIDIA)* | `PROTON_HIDE_NVIDIA_GPU=1` | Reports the GPU as AMD when a game has NVIDIA-specific bugs. |
| **Show the Intel card as AMD** *(Intel)* | `DXVK_CONFIG=dxgi.customVendorId=1002` | Workaround for games that misdetect Intel Arc/Xe GPUs. |
| **Faster DirectX 12 on NVIDIA (experimental)** *(NVIDIA 595+)* | `VKD3D_CONFIG=descriptor_heap` | Enables VKD3D-Proton descriptor heap path on NVIDIA driver 595+. |
| **Use the game's own `dxgi.dll`** | `WINEDLLOVERRIDES=dxgi=n,b` | Loads a `dxgi.dll` shipped in the game folder (ReShade, wrappers, mods). |
| **DLL overrides** | `WINEDLLOVERRIDES` | Custom native/builtin DLL override rules. |
| **Write a detailed log** | `UMU_LOG=1` `PROTON_LOG=1` | Generates verbose UMU/Proton logs for troubleshooting. |
| **Final launch line** | Raw launch options | Edit the final launch line directly. |

*(Obsolete GE-Proton variables not read by UMU-Proton 11 are automatically dropped when rewriting launchers, keeping a `.prev` copy when updating outdated launchers.)*

## 3. Game Files, Mode Switching & Shortcuts

- **Executable:** Switch which `.exe` launches the game, or open the game folder in your file manager.
- **Switch mode (Run with Steam… / Run standalone…):** Moves a managed game between Steam mode and Standalone mode without moving or deleting game files, prefix, or saves.
  - Moving to **Steam mode** removes Standalone menu/desktop launchers, links `compatdata/<appid>` to the existing prefix, and adds the Steam shortcut.
  - Moving to **Standalone mode** removes your Steam shortcut (preserving `compatdata` if another Steam account still uses it) and creates the chosen menu/desktop launchers.
- **Shortcuts:** Toggle application menu and desktop launchers for Standalone games.

## 4. Wine Prefix & Tools

- **Install Dependencies (winetricks)…** — Runs UMU-Proton's bundled `winetricks` inside `umu-run winetricks` (same Steam Runtime container as the game), skipping verbs already installed in the prefix. If the selected Proton does not bundle Winetricks, the button is disabled with guidance to select UMU-Proton first.
- **Run `.exe` in Prefix…** — Launches `.exe` or `.msi` tools (patches, trainers, mod managers, redistributables) inside the game's Wine prefix.
- **Wine tools:** Open `winecfg`, `regedit`, `taskmgr`, or change the prefix's Windows version (`win10`, `win11`, `win7`, etc.).
- **Move Compatdata to microSD… / Restore Compatdata to Internal Storage…** — Available for unmanaged Steam shortcuts to move their `compatdata` folder to/from microSD.
- **Commands before/after the game…** — Run custom shell commands before a Standalone game starts or after it exits (for example, switching display profiles or syncing external mod tools).
- **View Last Execution Log…** — Opens the game's execution log (last 5 rotating `run.log` files for managed games; legacy `<name>.log` when present for Steam shortcuts).
