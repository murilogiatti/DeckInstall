"""Steam launch option parsing, formatting, and presets."""

from __future__ import annotations

import re
import shlex
from collections.abc import Collection, Sequence


def _raw_shell_tokens(s: str) -> list[str]:
    """Split shell string on unquoted whitespace while keeping quotes and escapes intact."""
    tokens: list[str] = []
    cur: list[str] = []
    in_sq = False
    in_dq = False
    escape = False
    for ch in s:
        if escape:
            cur.append(ch)
            escape = False
            continue
        if ch == "\\" and not in_sq:
            cur.append(ch)
            escape = True
            continue
        if ch == "'" and not in_dq:
            in_sq = not in_sq
            cur.append(ch)
            continue
        if ch == '"' and not in_sq:
            in_dq = not in_dq
            cur.append(ch)
            continue
        if not in_sq and not in_dq and ch.isspace():
            if cur:
                tokens.append("".join(cur))
                cur.clear()
            continue
        cur.append(ch)
    if in_sq or in_dq or escape:
        raise ValueError("No closing quotation")
    if cur:
        tokens.append("".join(cur))
    return tokens


_PRESET_ENV_KEYS = (
    "MANGOHUD",
    "MANGOHUD_CONFIG",
    "PROTON_USE_WINED3D",
    "PROTON_NO_ESYNC",
    "PROTON_NO_FSYNC",
    "PROTON_DLSS_UPGRADE",
    "PROTON_ENABLE_NVAPI",
    "DXVK_ENABLE_NVAPI",
    "__NV_PRIME_RENDER_OFFLOAD",
    "__GLX_VENDOR_LIBRARY_NAME",
    "__VK_LAYER_NV_optimus",
    "DRI_PRIME",
    "PROTON_ENABLE_WAYLAND",
    "UMU_LOG",
    "PROTON_LOG",
    "WINEDLLOVERRIDES",
)
_SHELL_OPS = {"&&", "||", ";", "|", ">", ">>", "<", "2>&1", "1>&2", "%command%"}
_SAFE_UNQUOTED_DOLLAR_RE = re.compile(
    r"^[\w./:=+-]*\$(?:[A-Za-z_][A-Za-z0-9_]*|\{[A-Za-z_][A-Za-z0-9_]*\})[\w./:=+-]*$"
)


def _validate_launch_options(launch_options: str) -> None:
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in launch_options):
        raise ValueError("Launch options cannot contain control characters or newlines.")


def _is_env_assignment(tok: str) -> bool:
    if "=" not in tok or tok.startswith("-"):
        return False
    k, _ = tok.split("=", 1)
    return bool(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k))


def _is_clean_single_quoted(s: str) -> bool:
    return len(s) >= 2 and s[0] == "'" and s[-1] == "'" and "'" not in s[1:-1]


def _is_clean_double_quoted(s: str) -> bool:
    return (
        len(s) >= 2
        and s[0] == '"'
        and s[-1] == '"'
        and not any(ch in s[1:-1] for ch in ('"', "$", "`", "\\"))
    )


def _is_whole_quoted(s: str) -> bool:
    """Return True if s is a single complete '...' or "..." quoted string.

    Double-quoted strings allow safe variable references ($VAR / ${VAR}) and escaped quotes,
    but reject command substitution ($(...), $((...)), `...`) so untrusted/imported options
    cannot bypass shell quoting.
    """
    if len(s) < 2:
        return False
    if s[0] == "'" and s[-1] == "'":
        return "'" not in s[1:-1]
    if s[0] == '"' and s[-1] == '"':
        i = 1
        end = len(s) - 1
        while i < end:
            ch = s[i]
            if ch == "\\":
                i += 2
                continue
            if ch in ('"', "`"):
                return False
            if ch == "$" and i + 1 < end and s[i + 1] == "(":
                return False
            i += 1
        return i == end
    return False


def _is_balanced_shell_quoted(s: str) -> bool:
    if _is_whole_quoted(s):
        return True
    if "=" in s:
        head, _, val = s.partition("=")
        if (
            head.startswith("-")
            and not any(ch in head for ch in ("$", "`", ";", "|", "&", "<", ">", "(", ")", "\n", "\r"))
            and _is_whole_quoted(val)
        ):
            return True
    return False


def _format_launch_token(tok: str) -> str:
    if tok in _SHELL_OPS:
        return tok
    if _is_env_assignment(tok):
        k, v = tok.split("=", 1)
        if "$" in v and _SAFE_UNQUOTED_DOLLAR_RE.fullmatch(v) and "`" not in v and "$(" not in v:
            return f"{k}={v}"
        if _is_clean_single_quoted(v) or _is_clean_double_quoted(v) or _is_balanced_shell_quoted(v):
            return f"{k}={v}"
        return f"{k}={shlex.quote(v)}"
    for redir in (">>", ">", "<"):
        if tok.startswith(redir) and len(tok) > len(redir):
            rest = tok[len(redir):]
            if _is_clean_single_quoted(rest) or _is_clean_double_quoted(rest) or _is_balanced_shell_quoted(rest):
                return tok
    if "$" in tok and _SAFE_UNQUOTED_DOLLAR_RE.fullmatch(tok) and "`" not in tok and "$(" not in tok:
        return tok
    if _is_clean_single_quoted(tok) or _is_clean_double_quoted(tok) or _is_balanced_shell_quoted(tok):
        return tok
    return shlex.quote(tok)


def _format_winedlloverrides_token(winedlloverrides: str) -> str:
    val = winedlloverrides.strip()
    if not any(ch in val for ch in ('"', "$", "`", "\\")):
        return f'WINEDLLOVERRIDES="{val}"'
    return f"WINEDLLOVERRIDES={shlex.quote(val)}"


def _normalize_dll_name(dll_name: str) -> str:
    norm = dll_name.strip().lstrip("*").lower()
    if norm.endswith(".dll"):
        norm = norm[:-4]
    return norm


def _strip_dll_from_overrides(existing: str, target_norm: str) -> list[str]:
    kept_entries: list[str] = []
    for raw_entry in existing.split(";"):
        entry = raw_entry.strip()
        if not entry:
            continue
        if "=" in entry:
            names_part, mode_part = entry.split("=", 1)
            mode_str: str | None = mode_part.strip()
        else:
            names_part = entry
            mode_str = None
        remaining_names = [
            name.strip()
            for name in names_part.split(",")
            if name.strip() and _normalize_dll_name(name) != target_norm
        ]
        if not remaining_names:
            continue
        names_joined = ",".join(remaining_names)
        kept_entries.append(f"{names_joined}={mode_str}" if mode_str is not None else names_joined)
    return kept_entries


def merge_winedlloverride(existing: str, dll_name: str, mode: str = "n,b") -> str:
    """Merge a DLL override into a WINEDLLOVERRIDES string without clobbering other DLLs."""
    norm = _normalize_dll_name(dll_name)
    if not norm:
        return existing.strip()
    entries = _strip_dll_from_overrides(existing, norm)
    clean_mode = mode.strip()
    entries.append(f"{norm}={clean_mode}" if clean_mode else norm)
    return ";".join(entries)


def remove_winedlloverride(existing: str, dll_name: str) -> str:
    """Remove a DLL override from a WINEDLLOVERRIDES string without clobbering sibling DLLs."""
    norm = _normalize_dll_name(dll_name)
    if not norm:
        return existing.strip()
    return ";".join(_strip_dll_from_overrides(existing, norm))


def _is_managed_mangohud_config(value: str) -> bool:
    cleaned = value.strip("\"'").strip()
    if "preset=" in cleaned or (
        "legacy_layout=0" in cleaned and "horizontal" in cleaned and "hud_compact" in cleaned
    ):
        return True
    parts = [p.strip() for p in cleaned.split(",") if p.strip()]
    managed = ("position=", "fps_limit=", "cpu_text=", "gpu_text=", "gpu_list=")
    return bool(parts) and all(p.startswith(managed) for p in parts)


def _build_mangohud_config_parts(
    mangohud_level: int | None,
    mangohud_position: str,
) -> list[str]:
    """Build managed MANGOHUD_CONFIG key-value parts from level and position."""
    pos = mangohud_position.strip()
    if mangohud_level == 2:
        # One line at the top, like MangoHud's preset 2 (the Steam Deck "horizontal" level) plus temperatures:
        # FPS + frame time graph, GPU and CPU load/temp/watts, VRAM/RAM and battery (hidden without one).
        parts = [
            "legacy_layout=0",
            "horizontal",
            "hud_compact",
            "table_columns=20",
            f"position={pos or 'top-center'}",
            "fps",
            "frametime",
            "frame_timing",
            "gpu_stats",
            "gpu_temp",
            "gpu_power",
            "cpu_stats",
            "cpu_temp",
            "cpu_power",
            "vram",
            "ram",
            "battery",
            "battery_watt",
            "battery_time",
        ]
    elif mangohud_level in (1, 3, 4):
        parts = [f"preset={mangohud_level}"]
        if pos:
            parts.append(f"position={pos}")
    else:
        parts = [f"position={pos}"] if pos else []

    if mangohud_level in (2, 3, 4):
        # Real hardware names instead of the generic "CPU" / "GPU" labels.
        from .hwnames import cpu_short_name, mangohud_gpu_text

        cpu, gpu = cpu_short_name(), mangohud_gpu_text()
        if cpu:
            parts.append(f"cpu_text={cpu}")
        if gpu:
            parts.append(f"gpu_text={gpu}")  # one name per GPU: "RTX-3050+Radeon-Vega" on hybrid laptops

    return parts


_KNOWN_WRAPPERS = frozenset({"gamemoderun", "lsfg-vk", "mangohud", "gamescope"})


def split_at_command(tokens: list[str]) -> tuple[list[str], list[str]]:
    """(before, after) %command%. Without %command%, variables and known wrappers go before it
    and everything else is a game argument after it, wherever it was written."""
    if "%command%" in tokens:
        idx = tokens.index("%command%")
        return tokens[:idx], tokens[idx + 1:]

    def goes_before(tok: str) -> bool:
        return _is_env_assignment(tok) or tok.strip("\"'") in _KNOWN_WRAPPERS

    return [t for t in tokens if goes_before(t)], [t for t in tokens if not goes_before(t)]


def apply_launch_presets(
    launch_options: str,
    gamemode: bool | None = None,
    mangohud: bool = False,
    wined3d: bool = False,
    no_fsync: bool = False,
    winedlloverrides: str | None = None,
    mangohud_level: int | None = None,
    mangohud_position: str = "",
    preserve_mangohud_config: bool = False,
    debug_log: bool = False,
    extra_envs: Sequence[str] = (),
    managed_tokens: Collection[str] = (),
    managed_keys: Collection[str] = (),
) -> str:
    """Toggle common SteamOS/Proton launch presets while preserving existing custom options.

    extra_envs: more preset variables to add; managed_tokens (exact tokens) and managed_keys
    (any value) are the ones the caller manages, removed first so turning one off drops it.
    """
    _validate_launch_options(launch_options)
    if winedlloverrides is not None:
        _validate_launch_options(winedlloverrides)
    try:
        tokens = _raw_shell_tokens(launch_options) if launch_options.strip() else []
    except ValueError:
        tokens = launch_options.split()

    mh_parts = (
        _build_mangohud_config_parts(mangohud_level, mangohud_position)
        if mangohud
        else []
    )

    # Strip existing managed presets
    filtered: list[str] = []
    command_idx = tokens.index("%command%") if "%command%" in tokens else len(tokens)
    for idx, tok in enumerate(tokens):
        if gamemode is not None and tok == "gamemoderun":
            continue
        if idx < command_idx and not mangohud and tok == "mangohud":
            continue
        if _is_env_assignment(tok):
            env_key, env_val = tok.split("=", 1)
            if env_key == "MANGOHUD_CONFIG":
                if not preserve_mangohud_config and (
                    not mangohud
                    or bool(mh_parts)
                    or _is_managed_mangohud_config(env_val)
                ):
                    continue
            elif env_key == "WINEDLLOVERRIDES":
                if winedlloverrides is not None:
                    continue
            elif env_key in _PRESET_ENV_KEYS or env_key in managed_keys or tok in managed_tokens:
                continue
        filtered.append(tok)

    before_raw, after_cmd = split_at_command(filtered)

    env_before = [t for t in before_raw if _is_env_assignment(t)]
    wrappers_before = [t for t in before_raw if not _is_env_assignment(t)]

    preset_envs: list[str] = []
    if mangohud:
        if "mangohud" not in wrappers_before:
            preset_envs.append("MANGOHUD=1")
        if mh_parts and not preserve_mangohud_config:
            preset_envs.append(f"MANGOHUD_CONFIG={','.join(mh_parts)}")
    if wined3d:
        preset_envs.append("PROTON_USE_WINED3D=1")
    if no_fsync:
        preset_envs.append("PROTON_NO_FSYNC=1")
    if debug_log:
        preset_envs.append("UMU_LOG=1")
        preset_envs.append("PROTON_LOG=1")
    preset_envs.extend(extra_envs)
    if winedlloverrides is not None and winedlloverrides.strip():
        preset_envs.append(_format_winedlloverrides_token(winedlloverrides))

    wrappers_out: list[str] = []
    if gamemode:
        wrappers_out.append("gamemoderun")
    wrappers_out.extend(wrappers_before)

    if not env_before and not preset_envs and not wrappers_out and not after_cmd:
        return ""
    final_tokens = env_before + preset_envs + wrappers_out + ["%command%"] + after_cmd
    return " ".join(_format_launch_token(tok) for tok in final_tokens)
