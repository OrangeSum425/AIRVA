"""Security, path containment, content-addressed snapshots, and redaction utilities.

Implements Section 3 requirements:
- Resource-ID resolution strictly inside authorized project directories.
- Windows junction, symlink, and directory traversal defense.
- Content-addressed read-only snapshot storage with SHA-256 verification.
- Scrubbing of internal chain-of-thought fields, credentials, and raw image bytes.
- Loopback Host / Origin / local session checks.
"""

from __future__ import annotations

import hashlib
import os
import re
import stat
from pathlib import Path
from typing import Any


class PathSecurityError(ValueError):
    """Raised when a path escapes authorized boundaries or traverses a link/junction."""


FORBIDDEN_REASONING_KEYS = {
    "thinking",
    "thought",
    "thoughts",
    "reasoning",
    "reasoning_content",
    "chain_of_thought",
    "internal_monologue",
    "raw_protocol_stream",
    "image_bytes",
    "base64_image",
}

SECRET_PATTERNS = [
    re.compile(r"(?i)(sk-[a-zA-Z0-9_-]{12,})"),
    re.compile(r"(?i)(api[_-]?key\s*[:=]\s*['\"]?)([^\s'\";,]+)"),
    re.compile(r"(?i)(bearer\s+)([a-zA-Z0-9._\-]{12,})"),
    re.compile(r"(?i)(token\s*[:=]\s*['\"]?)([^\s'\";,]{10,})"),
    re.compile(r"(?i)(password\s*[:=]\s*['\"]?)([^\s'\";,]+)"),
]


def _is_link_or_junction(path: Path) -> bool:
    """Detect POSIX symlinks and Windows symlinks / NTFS junctions."""
    try:
        if path.is_symlink():
            return True
        if hasattr(path, "is_junction") and path.is_junction():
            return True
        st = os.lstat(path)
        # Windows reparse point attribute (covers junctions & symlinks)
        file_attrs = getattr(st, "st_file_attributes", 0)
        if file_attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400):
            return True
    except OSError:
        return False
    return False


def resolve_authorized_path(authorized_root: Path, relative_ref: str) -> Path:
    """Resolve relative_ref strictly inside authorized_root, rejecting traversal, links, and junctions."""
    if not relative_ref or not isinstance(relative_ref, str):
        raise PathSecurityError("资源相对路径不能为空")

    cleaned = relative_ref.strip()
    if cleaned.startswith(("\\\\", "//", "/", "\\")) or ":" in cleaned:
        raise PathSecurityError(f"禁止使用绝对路径、驱动器路径或 UNC 路径: {relative_ref}")

    parts = Path(cleaned).parts
    if any(part in ("..", "") for part in parts):
        raise PathSecurityError(f"检测到目录穿越片段: {relative_ref}")

    root_real = Path(os.path.realpath(authorized_root))
    if not root_real.exists():
        raise PathSecurityError("项目授权目录不存在")

    # Walk each path component from root to catch intermediate symlinks or Windows junctions.
    current = root_real
    for part in parts:
        current = current / part
        if current.exists() and _is_link_or_junction(current):
            raise PathSecurityError(f"检测到符号链接或 Windows 联接点，已拒绝访问: {part}")

    target_real = Path(os.path.realpath(current))
    try:
        target_real.relative_to(root_real)
    except ValueError as exc:
        raise PathSecurityError("解析后的路径超出项目授权目录范围") from exc

    return target_real


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


class SnapshotStore:
    """Content-addressed deduplicated read-only snapshot store."""

    def __init__(self, snapshots_dir: Path) -> None:
        self.snapshots_dir = snapshots_dir.resolve()
        self.snapshots_dir.mkdir(parents=True, exist_ok=True)

    def _blob_path(self, digest: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise PathSecurityError("非法内容摘要格式")
        return self.snapshots_dir / digest[:2] / digest

    def put_bytes(self, data: bytes) -> tuple[str, str]:
        """Store bytes deduplicated by SHA-256; returns (sha256, relative_snapshot_key)."""
        digest = sha256_bytes(data)
        target = self._blob_path(digest)
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            tmp_path = target.with_suffix(".tmp")
            tmp_path.write_bytes(data)
            tmp_path.replace(target)
        return digest, f"{digest[:2]}/{digest}"

    def put_file(self, source_path: Path) -> tuple[str, str]:
        return self.put_bytes(source_path.read_bytes())

    def get_verified_bytes(self, expected_sha256: str) -> bytes | None:
        """Read snapshot bytes and verify integrity against expected_sha256."""
        try:
            target = self._blob_path(expected_sha256)
        except PathSecurityError:
            return None
        if not target.exists() or _is_link_or_junction(target):
            return None
        data = target.read_bytes()
        if sha256_bytes(data) != expected_sha256:
            return None
        return data

    def has_snapshot(self, expected_sha256: str) -> bool:
        try:
            target = self._blob_path(expected_sha256)
            return target.exists() and not _is_link_or_junction(target)
        except PathSecurityError:
            return False


def redact_text(text: str) -> str:
    """Redact potential credentials/tokens from logs, errors, and exports."""
    result = text
    for pattern in SECRET_PATTERNS:
        if pattern.groups == 1:
            result = pattern.sub("[REDACTED]", result)
        else:
            result = pattern.sub(r"\1[REDACTED]", result)
    return result


def sanitize_payload(value: Any) -> Any:
    """Recursively strip forbidden CoT/raw-image keys and redact secret-like strings."""
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            key_lower = str(k).lower()
            if key_lower in FORBIDDEN_REASONING_KEYS:
                continue
            cleaned[str(k)] = sanitize_payload(v)
        return cleaned
    if isinstance(value, list):
        return [sanitize_payload(item) for item in value]
    if isinstance(value, bytes):
        return f"<binary:{len(value)}B omitted>"
    if isinstance(value, str):
        if value.startswith("data:image/"):
            return "<inline-image-omitted>"
        return redact_text(value)
    return value


def is_valid_loopback_host(host_header: str | None) -> bool:
    if not host_header:
        return False
    host = host_header.strip().lower()
    # Strip optional port (handle IPv6 [::1]:8765 too)
    if host.startswith("["):
        bare = host.split("]")[0] + "]"
        return bare == "[::1]"
    bare = host.split(":")[0]
    return bare in {"127.0.0.1", "localhost", "testserver"}


def is_valid_loopback_origin(origin_header: str | None) -> bool:
    if not origin_header:
        return True  # Same-origin GETs / non-browser local clients may omit Origin
    origin = origin_header.strip().lower()
    return origin.startswith(
        (
            "http://127.0.0.1",
            "http://localhost",
            "http://[::1]",
            "https://127.0.0.1",
            "https://localhost",
        )
    )
