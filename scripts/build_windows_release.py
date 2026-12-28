"""Build standalone Windows release artifacts for AIRVA v0.2.0:

1. release/AIRVA/AIRVA.exe           (PyInstaller onedir — double-click native desktop app)
2. release/AIRVA-Setup-0.2.0.exe     (Per-user Windows installer with Start Menu & Uninstall)
3. release/RELEASE_MANIFEST.json     (SHA-256 checksums, sizes, build environment metadata)

All artifacts are self-contained and require NO Python, Node, .venv, or source tree on target machines.
"""

from __future__ import annotations

import hashlib
import json
import platform
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
FRONTEND_DIST = REPO_ROOT / "frontend" / "dist"
RELEASE_DIR = REPO_ROOT / "release"
BUILD_DIR = REPO_ROOT / "build"
ASSETS_DIR = REPO_ROOT / "desktop" / "assets"
APP_VERSION = "0.2.0"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_version_info(path: Path, description: str, internal_name: str, orig_filename: str) -> None:
    content = f"""VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=(0, 2, 0, 0),
    prodvers=(0, 2, 0, 0),
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable(
        '040904B0',
        [
          StringStruct('CompanyName', 'AIRVA Open Source'),
          StringStruct('FileDescription', '{description}'),
          StringStruct('FileVersion', '{APP_VERSION}.0'),
          StringStruct('InternalName', '{internal_name}'),
          StringStruct('OriginalFilename', '{orig_filename}'),
          StringStruct('ProductName', 'AIRVA'),
          StringStruct('ProductVersion', '{APP_VERSION}'),
        ]
      )
    ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def run(cmd: list[str], cwd: Path = REPO_ROOT) -> None:
    print(f"[build] {' '.join(cmd)}", flush=True)
    subprocess.run(cmd, cwd=str(cwd), check=True)


def main() -> int:
    python_exe = sys.executable
    pyinstaller_exe = Path(python_exe).parent / "pyinstaller.exe"
    if not pyinstaller_exe.exists():
        raise RuntimeError(f"未找到 PyInstaller：{pyinstaller_exe}")

    # 1. Ensure icon & frontend build exist
    run([python_exe, str(REPO_ROOT / "scripts" / "generate_app_icon.py")])
    if not (FRONTEND_DIST / "index.html").exists():
        raise RuntimeError("未找到 frontend/dist/index.html，请先运行 npm run build。")

    ico_path = ASSETS_DIR / "AIRVA.ico"
    RELEASE_DIR.mkdir(parents=True, exist_ok=True)
    BUILD_DIR.mkdir(parents=True, exist_ok=True)

    app_ver_file = BUILD_DIR / "airva_version_info.txt"
    write_version_info(
        app_ver_file,
        "AIRVA - Agents Independently Reproduce & Verify Analyses",
        "AIRVA",
        "AIRVA.exe",
    )

    # 2. Build standalone AIRVA.exe (onedir)
    app_dist_dir = RELEASE_DIR / "AIRVA"
    if app_dist_dir.exists():
        shutil.rmtree(app_dist_dir)

    pyinstaller_cmd = [
        str(pyinstaller_exe),
        "--noconfirm",
        "--clean",
        "--onedir",
        "--windowed",
        "--name", "AIRVA",
        "--icon", str(ico_path),
        "--version-file", str(app_ver_file),
        "--distpath", str(RELEASE_DIR),
        "--workpath", str(BUILD_DIR / "pyinstaller_app"),
        "--specpath", str(BUILD_DIR),
        "--paths", str(BACKEND_DIR),
        "--add-data", f"{FRONTEND_DIST};frontend/dist",
        "--add-data", f"{REPO_ROOT / 'data' / 'synthetic'};data/synthetic",
        "--add-data", f"{REPO_ROOT / 'config' / 'agents.template.json'};config",
        "--add-data", f"{ASSETS_DIR};desktop/assets",
        # FastAPI / Uvicorn / WebView2 / Tray hidden imports
        "--hidden-import", "uvicorn.logging",
        "--hidden-import", "uvicorn.loops",
        "--hidden-import", "uvicorn.loops.auto",
        "--hidden-import", "uvicorn.protocols",
        "--hidden-import", "uvicorn.protocols.http",
        "--hidden-import", "uvicorn.protocols.http.auto",
        "--hidden-import", "uvicorn.protocols.websockets",
        "--hidden-import", "uvicorn.protocols.websockets.auto",
        "--hidden-import", "uvicorn.lifespan",
        "--hidden-import", "uvicorn.lifespan.on",
        "--hidden-import", "webview.platforms.edgechromium",
        "--hidden-import", "webview.platforms.winforms",
        "--hidden-import", "pystray._win32",
        "--hidden-import", "PIL._tkinter_finder",
        "--collect-submodules", "app",
        str(REPO_ROOT / "desktop" / "launcher.py"),
    ]
    run(pyinstaller_cmd)

    airva_exe = app_dist_dir / "AIRVA.exe"
    if not airva_exe.exists():
        raise RuntimeError(f"打包失败：未生成 {airva_exe}")

    # 3. Create zip payload for per-user Windows Installer
    payload_zip = BUILD_DIR / "AIRVA-payload.zip"
    if payload_zip.exists():
        payload_zip.unlink()
    print(f"[build] Compressing {app_dist_dir} -> {payload_zip}", flush=True)
    with zipfile.ZipFile(payload_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for file_path in sorted(app_dist_dir.rglob("*")):
            if file_path.is_file():
                zf.write(file_path, file_path.relative_to(app_dist_dir))

    # 4. Build per-user Windows installer AIRVA-Setup-0.2.0.exe
    setup_ver_file = BUILD_DIR / "setup_version_info.txt"
    write_version_info(
        setup_ver_file,
        f"AIRVA {APP_VERSION} Per-User Windows Installer",
        "AIRVA-Setup",
        f"AIRVA-Setup-{APP_VERSION}.exe",
    )

    installer_name = f"AIRVA-Setup-{APP_VERSION}"
    setup_cmd = [
        str(pyinstaller_exe),
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        "--name", installer_name,
        "--icon", str(ico_path),
        "--version-file", str(setup_ver_file),
        "--distpath", str(RELEASE_DIR),
        "--workpath", str(BUILD_DIR / "pyinstaller_setup"),
        "--specpath", str(BUILD_DIR),
        "--add-data", f"{payload_zip};.",
        str(REPO_ROOT / "desktop" / "installer.py"),
    ]
    run(setup_cmd)

    setup_exe = RELEASE_DIR / f"{installer_name}.exe"
    if not setup_exe.exists():
        raise RuntimeError(f"安装包构建失败：未生成 {setup_exe}")

    # 5. Write release manifest
    manifest = {
        "app_name": "AIRVA",
        "app_version": APP_VERSION,
        "signed": False,
        "signing_note": "未购买商业代码签名证书；Windows SmartScreen 首次运行可能提示未知发布者，属正常开源未签名包行为。",
        "platform": platform.platform(),
        "python_version": platform.python_version(),
        "artifacts": {
            "standalone_dir": str(app_dist_dir),
            "standalone_exe": {
                "path": str(airva_exe),
                "size_bytes": airva_exe.stat().st_size,
                "sha256": sha256_file(airva_exe),
            },
            "installer_exe": {
                "path": str(setup_exe),
                "size_bytes": setup_exe.stat().st_size,
                "sha256": sha256_file(setup_exe),
            },
        },
    }
    manifest_path = RELEASE_DIR / "RELEASE_MANIFEST.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[build] SUCCESS! Manifest written to {manifest_path}", flush=True)
    print(json.dumps(manifest, ensure_ascii=False, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
