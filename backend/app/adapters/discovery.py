"""Local CLI Executable Auto-Discovery (Cross-Platform, Zero Hardcoded Personal Paths).

Resolves explicitly configured paths first, then checks PATH (`shutil.which`),
and for canonical default CLI names (`codex`, `agy`, `kimi`, `dsh`) searches
standard user-local installation locations (e.g. `%LOCALAPPDATA%\\agy\\bin`,
`~/.codex/.sandbox-bin`, VS Code ChatGPT extension bundle, `~/.local/bin`, `%APPDATA%\\npm`).

Strictly read-only filesystem lookup: never downloads, installs, or modifies host state.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

_DEFAULT_NAMES_BY_AGENT: dict[str, set[str]] = {
    "codex": {"codex", "codex.exe", "codex.cmd"},
    "antigravity": {"agy", "agy.exe", "agy.cmd"},
    "kimi": {"kimi", "kimi.exe", "kimi.cmd"},
    "deepseek": {"dsh", "dsh.exe", "deepseek", "deepseek.exe"},
}


def _candidate_paths_for_agent(agent_id: str) -> list[Path]:
    home = Path.home()
    local_app = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local")))
    roaming_app = Path(os.environ.get("APPDATA", str(home / "AppData" / "Roaming")))
    cands: list[Path] = []

    if agent_id == "antigravity":
        cands.extend([
            local_app / "agy" / "bin" / "agy.exe",
            local_app / "agy" / "bin" / "agy.cmd",
            local_app / "agy" / "bin" / "agy",
            home / ".local" / "bin" / "agy.exe",
            home / ".local" / "bin" / "agy",
            roaming_app / "npm" / "agy.cmd",
            Path("/usr/local/bin/agy"),
        ])
    elif agent_id == "codex":
        cands.extend([
            home / ".codex" / ".sandbox-bin" / "codex.exe",
            home / ".codex" / ".sandbox-bin" / "codex",
            home / ".codex" / "plugins" / ".plugin-appserver" / "codex.exe",
            home / ".codex" / "plugins" / ".plugin-appserver" / "codex",
            roaming_app / "npm" / "codex.cmd",
            home / ".local" / "bin" / "codex.exe",
            home / ".local" / "bin" / "codex",
            Path("/usr/local/bin/codex"),
        ])
        vscode_exts = home / ".vscode" / "extensions"
        if vscode_exts.exists():
            # Sort newest version first
            ext_bins = sorted(
                vscode_exts.glob("openai.chatgpt-*/bin/windows-x86_64/codex.exe"),
                reverse=True,
            )
            cands.extend(ext_bins)
            ext_bins_unix = sorted(
                vscode_exts.glob("openai.chatgpt-*/bin/*/codex"),
                reverse=True,
            )
            cands.extend(ext_bins_unix)
    elif agent_id == "kimi":
        cands.extend([
            home / ".local" / "bin" / "kimi.exe",
            home / ".local" / "bin" / "kimi",
            roaming_app / "npm" / "kimi.cmd",
            Path("/usr/local/bin/kimi"),
        ])
    elif agent_id == "deepseek":
        cands.extend([
            home / ".local" / "bin" / "dsh.exe",
            home / ".local" / "bin" / "dsh",
            roaming_app / "npm" / "dsh.cmd",
        ])

    return cands


def resolve_agent_executable(agent_id: str, configured_executable: str | None) -> str | None:
    """Resolve an agent's executable path without overriding explicit custom or nonexistent test binaries."""
    exe = (configured_executable or "").strip()

    if exe:
        p = Path(exe)
        if p.is_absolute():
            return str(p) if p.exists() else None
        found_on_path = shutil.which(exe)
        if found_on_path:
            return found_on_path
        # Only search standard user install directories if `exe` is a canonical default name for this agent!
        allowed_defaults = _DEFAULT_NAMES_BY_AGENT.get(agent_id, set())
        if exe.lower() not in allowed_defaults:
            return None
    else:
        # Empty executable (e.g. unconfigured deepseek) -> don't silently invent for deepseek unless auto_discover called
        if agent_id not in {"codex", "antigravity", "kimi"}:
            return None

    for cand in _candidate_paths_for_agent(agent_id):
        try:
            if cand.exists() and cand.is_file():
                return str(cand)
        except OSError:
            continue
    return None
