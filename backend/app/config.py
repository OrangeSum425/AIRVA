"""Application configuration and local paths.

Single-machine, loopback-only defaults. Keeps all mutable runtime state (SQLite DB,
content-addressed snapshots, exports) outside version-controlled source directories.
"""

from __future__ import annotations

import os
import secrets
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DATA_DIR = REPO_ROOT / "data"
SYNTHETIC_DIR = DATA_DIR / "synthetic"
CONFIG_DIR = REPO_ROOT / "config"
FRONTEND_DIST_DIR = REPO_ROOT / "frontend" / "dist"

DEFAULT_RUNTIME_DIR = Path(
    os.environ.get("WORKBENCH_RUNTIME_DIR", str(REPO_ROOT / "runtime"))
).resolve()

HOST = os.environ.get("WORKBENCH_HOST", "127.0.0.1")
PORT = int(os.environ.get("WORKBENCH_PORT", "8765"))

# Only loopback hosts are permitted by design (Section 3).
ALLOWED_BIND_HOSTS = {"127.0.0.1", "localhost", "::1"}

# Session token used for CSRF/Origin/local-session protection.
# Generated freshly per process start (or fixed in tests via env).
LOCAL_SESSION_TOKEN = os.environ.get(
    "WORKBENCH_SESSION_TOKEN", secrets.token_urlsafe(24)
)

AUDIT_RULES_VERSION = "m0-rules-v1"
DEFAULT_MAX_REVIEW_ROUNDS = 6


class RuntimePaths:
    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir = (base_dir or DEFAULT_RUNTIME_DIR).resolve()
        self.db_path = self.base_dir / "workbench.db"
        self.snapshots_dir = self.base_dir / "snapshots"
        self.exports_dir = self.base_dir / "exports"
        self.temp_audit_dir = self.base_dir / "isolated_audit_tmp"

    def ensure_dirs(self) -> None:
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.snapshots_dir.mkdir(parents=True, exist_ok=True)
        self.exports_dir.mkdir(parents=True, exist_ok=True)
        self.temp_audit_dir.mkdir(parents=True, exist_ok=True)
