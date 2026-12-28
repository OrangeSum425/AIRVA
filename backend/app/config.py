"""Application configuration, user-data directory separation, and packaged resource resolution.

Implements Round 2 Section 3.1:
- Install/resource directory is strictly read-only and separate from mutable user data.
- Default user data directory: %LOCALAPPDATA%\\AIRVA on Windows (never inside source tree when
  launched normally, while tests/dev can override via AIRVA_DATA_DIR, MIRA_DATA_DIR, or WORKBENCH_RUNTIME_DIR).
- Real workspace database (real/airva.db) and offline synthetic demo database (demo/airva.db)
  are physically separated so demo artifacts never contaminate real projects.
"""

from __future__ import annotations

import os
import secrets
import shutil
import sys
from pathlib import Path


def resolve_bundle_root() -> Path:
    """Resolve read-only application assets root (works both from source tree and PyInstaller EXE)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(getattr(sys, "_MEIPASS")).resolve()
    return Path(__file__).resolve().parent.parent.parent


REPO_ROOT = resolve_bundle_root()
DATA_DIR = REPO_ROOT / "data"
SYNTHETIC_DIR = DATA_DIR / "synthetic"
CONFIG_DIR = REPO_ROOT / "config"
FRONTEND_DIST_DIR = REPO_ROOT / "frontend" / "dist"


def resolve_default_data_dir() -> Path:
    """Resolve default mutable user data directory outside install/source tree."""
    override = (
        os.environ.get("AIRVA_DATA_DIR")
        or os.environ.get("MIRA_DATA_DIR")
        or os.environ.get("WORKBENCH_RUNTIME_DIR")
    )
    if override:
        return Path(override).resolve()
    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            return (Path(local_app_data) / "AIRVA").resolve()
    return (Path.home() / ".local" / "share" / "AIRVA").resolve()


DEFAULT_RUNTIME_DIR = resolve_default_data_dir()

HOST = os.environ.get("WORKBENCH_HOST", "127.0.0.1")
PORT = int(os.environ.get("WORKBENCH_PORT", "8765"))
ALLOWED_BIND_HOSTS = {"127.0.0.1", "localhost", "::1"}

LOCAL_SESSION_TOKEN = os.environ.get(
    "WORKBENCH_SESSION_TOKEN", secrets.token_urlsafe(24)
)

APP_VERSION = "0.2.0"
AUDIT_RULES_VERSION = "m1-rules-v2"
DEFAULT_MAX_REVIEW_ROUNDS = 6


class RuntimePaths:
    """Manages separated user-data subdirectories for real workspace and isolated demo workspace."""

    def __init__(self, base_dir: Path | None = None, *, workspace_mode: str = "real") -> None:
        self._explicit_base = base_dir is not None
        self.base_dir = (base_dir or resolve_default_data_dir()).resolve()
        self.workspace_mode = "demo" if workspace_mode == "demo" else "real"
        self.config_dir = self.base_dir / "config"
        self.logs_dir = self.base_dir / "logs"
        self.backups_dir = self.base_dir / "backups"

        # Real vs Demo storage isolated into distinct directories
        scope_dir = self.base_dir / ("demo" if self.workspace_mode == "demo" else "real")
        self.scope_dir = scope_dir
        self.db_path = scope_dir / "airva.db"
        self.snapshots_dir = scope_dir / "snapshots"
        self.exports_dir = scope_dir / "exports"
        self.temp_audit_dir = scope_dir / "isolated_audit_tmp"

        # Also expose sibling paths for mode switching & legacy migration
        self.real_db_path = self.base_dir / "real" / "airva.db"
        self.demo_db_path = self.base_dir / "demo" / "airva.db"
        self.window_state_path = self.config_dir / "window_state.json"
        self.app_prefs_path = self.config_dir / "desktop_prefs.json"

    def for_mode(self, mode: str) -> "RuntimePaths":
        return RuntimePaths(self.base_dir, workspace_mode=mode)

    def ensure_dirs(self) -> None:
        for d in (
            self.base_dir,
            self.config_dir,
            self.logs_dir,
            self.backups_dir,
            self.scope_dir,
            self.snapshots_dir,
            self.exports_dir,
            self.temp_audit_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)
        # Non-destructive one-time carry-over if upgrading from legacy %LOCALAPPDATA%\MIRA\real\mira.db
        if (
            not self._explicit_base
            and self.workspace_mode == "real"
            and not self.real_db_path.exists()
            and self.base_dir.name == "AIRVA"
        ):
            legacy_db = self.base_dir.parent / "MIRA" / "real" / "mira.db"
            if legacy_db.exists():
                try:
                    shutil.copy2(legacy_db, self.real_db_path)
                except OSError:
                    pass
