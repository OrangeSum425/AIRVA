"""AIRVA — Per-User Windows Installer & Uninstaller (AIRVA-Setup-0.2.0.exe).

Design goals (Section 3.1–3.2, T20):
- Per-user installation under %LOCALAPPDATA%\\Programs\\AIRVA\\ (no admin UAC required)
- Bundles AIRVA standalone payload (AIRVA.exe + _internal + frontend/dist + synthetic data)
- Creates Start Menu shortcut, optional Desktop shortcut, and HKCU Uninstall registry entry
- Preserves %LOCALAPPDATA%\\AIRVA\\ user data on both upgrade AND uninstall
- Supports interactive GUI and --silent / --uninstall CLI flags for reproducible verification
"""

from __future__ import annotations

import argparse
import ctypes
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

APP_NAME = "AIRVA"
APP_DISPLAY_NAME = "AIRVA · 智能体独立复现与核验分析"
APP_VERSION = "0.2.0"
PUBLISHER = "AIRVA Open Source"
UNINSTALL_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\AIRVA"


def default_install_dir() -> Path:
    local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local_app) / "Programs" / APP_NAME


def user_data_dir() -> Path:
    local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local_app) / APP_NAME


def start_menu_dir() -> Path:
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / APP_NAME


def desktop_shortcut_path() -> Path:
    return Path.home() / "Desktop" / f"{APP_NAME}.lnk"


def payload_zip_path() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "AIRVA-payload.zip"
    return Path(__file__).resolve().parent.parent / "build" / "AIRVA-payload.zip"


def create_windows_shortcut(lnk_path: Path, target_exe: Path, icon_path: Path, description: str) -> None:
    lnk_path.parent.mkdir(parents=True, exist_ok=True)
    ps_script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$s = $ws.CreateShortcut('{str(lnk_path).replace(chr(39), chr(39)*2)}'); "
        f"$s.TargetPath = '{str(target_exe).replace(chr(39), chr(39)*2)}'; "
        f"$s.WorkingDirectory = '{str(target_exe.parent).replace(chr(39), chr(39)*2)}'; "
        f"$s.IconLocation = '{str(icon_path).replace(chr(39), chr(39)*2)},0'; "
        f"$s.Description = '{description.replace(chr(39), chr(39)*2)}'; "
        "$s.Save()"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
        check=True,
        capture_output=True,
        creationflags=0x08000000 if sys.platform == "win32" else 0,
    )


def register_uninstall_entry(install_dir: Path, uninstaller_exe: Path, icon_path: Path, size_kb: int) -> None:
    if sys.platform != "win32":
        return
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_REG_PATH) as key:
        winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, APP_DISPLAY_NAME)
        winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, APP_VERSION)
        winreg.SetValueEx(key, "Publisher", 0, winreg.REG_SZ, PUBLISHER)
        winreg.SetValueEx(key, "InstallLocation", 0, winreg.REG_SZ, str(install_dir))
        winreg.SetValueEx(key, "DisplayIcon", 0, winreg.REG_SZ, str(icon_path))
        winreg.SetValueEx(key, "UninstallString", 0, winreg.REG_SZ, f'"{uninstaller_exe}" --uninstall')
        winreg.SetValueEx(key, "QuietUninstallString", 0, winreg.REG_SZ, f'"{uninstaller_exe}" --uninstall --silent')
        winreg.SetValueEx(key, "EstimatedSize", 0, winreg.REG_DWORD, int(size_kb))
        winreg.SetValueEx(key, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(key, "NoRepair", 0, winreg.REG_DWORD, 1)


def remove_uninstall_entry() -> None:
    if sys.platform != "win32":
        return
    import winreg

    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, UNINSTALL_REG_PATH)
    except FileNotFoundError:
        pass


def perform_install(
    install_dir: Path,
    *,
    create_desktop_shortcut: bool = True,
    register_system: bool = True,
    start_menu_root: Path | None = None,
) -> dict[str, str]:
    zip_src = payload_zip_path()
    if not zip_src.exists():
        raise FileNotFoundError(f"未找到安装包载荷文件：{zip_src}")

    install_dir = install_dir.resolve()
    staging_dir = install_dir.parent / f".{install_dir.name}_staging"
    if staging_dir.exists():
        shutil.rmtree(staging_dir, ignore_errors=True)
    staging_dir.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(zip_src, "r") as zf:
        zf.extractall(staging_dir)

    # Replace old binaries cleanly while NEVER touching %LOCALAPPDATA%\AIRVA user data!
    if install_dir.exists():
        backup_old = install_dir.parent / f".{install_dir.name}_prev"
        if backup_old.exists():
            shutil.rmtree(backup_old, ignore_errors=True)
        shutil.move(str(install_dir), str(backup_old))
        try:
            shutil.move(str(staging_dir), str(install_dir))
            shutil.rmtree(backup_old, ignore_errors=True)
        except Exception:
            if not install_dir.exists() and backup_old.exists():
                shutil.move(str(backup_old), str(install_dir))
            raise
    else:
        shutil.move(str(staging_dir), str(install_dir))

    target_exe = install_dir / "AIRVA.exe"
    icon_path = install_dir / "_internal" / "desktop" / "assets" / "AIRVA.ico"
    if not icon_path.exists():
        icon_path = target_exe

    # Copy self as Uninstall-AIRVA.exe when frozen
    uninstaller_exe = install_dir / "Uninstall-AIRVA.exe"
    if getattr(sys, "frozen", False):
        shutil.copy2(sys.executable, uninstaller_exe)

    total_bytes = sum(p.stat().st_size for p in install_dir.rglob("*") if p.is_file())
    size_kb = max(1, total_bytes // 1024)

    sm_dir = start_menu_root or start_menu_dir()
    if register_system:
        create_windows_shortcut(sm_dir / f"{APP_NAME}.lnk", target_exe, icon_path, APP_DISPLAY_NAME)
        if uninstaller_exe.exists():
            create_windows_shortcut(sm_dir / f"卸载 {APP_NAME}.lnk", uninstaller_exe, icon_path, f"卸载 {APP_NAME}")
        if create_desktop_shortcut:
            create_windows_shortcut(desktop_shortcut_path(), target_exe, icon_path, APP_DISPLAY_NAME)
        register_uninstall_entry(install_dir, uninstaller_exe, icon_path, size_kb)

    return {
        "install_dir": str(install_dir),
        "executable": str(target_exe),
        "user_data_dir": str(user_data_dir()),
        "start_menu": str(sm_dir),
    }


def perform_uninstall(
    install_dir: Path,
    *,
    unregister_system: bool = True,
    start_menu_root: Path | None = None,
) -> dict[str, str]:
    install_dir = install_dir.resolve()
    sm_dir = start_menu_root or start_menu_dir()

    if unregister_system:
        remove_uninstall_entry()
        if sm_dir.exists():
            shutil.rmtree(sm_dir, ignore_errors=True)
        desk = desktop_shortcut_path()
        if desk.exists():
            desk.unlink(missing_ok=True)

    # Remove program files; delete everything except our own running exe immediately,
    # then schedule detached cleanup of the remaining exe & empty directory from parent cwd.
    exe_path = Path(sys.executable).resolve() if getattr(sys, "frozen", False) else None
    running_inside = False
    if exe_path is not None:
        try:
            exe_path.relative_to(install_dir)
            running_inside = True
        except ValueError:
            running_inside = False

    if install_dir.exists():
        if running_inside and sys.platform == "win32":
            for child in list(install_dir.iterdir()):
                if exe_path and child.resolve() == exe_path:
                    continue
                if child.is_dir():
                    shutil.rmtree(child, ignore_errors=True)
                else:
                    try:
                        child.unlink(missing_ok=True)
                    except OSError:
                        pass
            cleanup_cmd = f'cmd /c "ping 127.0.0.1 -n 3 >nul & rmdir /s /q ""{install_dir}"""'
            subprocess.Popen(
                cleanup_cmd,
                cwd=str(install_dir.parent),
                creationflags=0x08000000 | 0x00000008,
            )
        else:
            shutil.rmtree(install_dir, ignore_errors=True)

    # STRICT RULE: User data under %LOCALAPPDATA%\AIRVA is NEVER deleted automatically!
    return {
        "removed_install_dir": str(install_dir),
        "preserved_user_data_dir": str(user_data_dir()),
    }


def run_gui(is_uninstall: bool, initial_dir: Path) -> int:
    import tkinter as tk
    from tkinter import filedialog, messagebox

    root = tk.Tk()
    root.title(f"{'卸载' if is_uninstall else '安装'} {APP_DISPLAY_NAME} {APP_VERSION}")
    root.geometry("520x320")
    root.resizable(False, False)
    root.configure(bg="#141414")

    fg_main = "#F1F0EE"
    fg_sub = "#B4B3B0"
    accent = "#F1BC59"
    card_bg = "#1D1D1D"

    tk.Label(
        root,
        text=f"{'卸载' if is_uninstall else '安装'} AIRVA {APP_VERSION}",
        font=("Microsoft YaHei UI", 16, "bold"),
        bg="#141414",
        fg=fg_main,
    ).pack(anchor="w", padx=24, pady=(22, 4))

    subtitle = (
        "仅移除 AIRVA 程序文件与快捷方式；您的项目配置、数据库与历史记录将完整保留。"
        if is_uninstall
        else "单用户安装（无需管理员权限），程序目录与个人数据目录完全分离。"
    )
    tk.Label(
        root,
        text=subtitle,
        font=("Microsoft YaHei UI", 9),
        bg="#141414",
        fg=fg_sub,
        wraplength=472,
        justify="left",
    ).pack(anchor="w", padx=24, pady=(0, 14))

    dir_var = tk.StringVar(value=str(initial_dir))
    desktop_var = tk.BooleanVar(value=True)
    launch_var = tk.BooleanVar(value=True)

    box = tk.Frame(root, bg=card_bg, highlightbackground="#303030", highlightthickness=1)
    box.pack(fill="x", padx=24, pady=4)

    tk.Label(box, text="程序安装目录：", bg=card_bg, fg=fg_sub, font=("Microsoft YaHei UI", 9)).pack(
        anchor="w", padx=12, pady=(10, 2)
    )
    row = tk.Frame(box, bg=card_bg)
    row.pack(fill="x", padx=12, pady=(0, 10))
    entry = tk.Entry(
        row, textvariable=dir_var, bg="#141414", fg=fg_main, insertbackground=fg_main, relief="flat"
    )
    entry.pack(side="left", fill="x", expand=True, ipady=4)

    if not is_uninstall:
        def browse() -> None:
            chosen = filedialog.askdirectory(initialdir=dir_var.get())
            if chosen:
                dir_var.set(str(Path(chosen) / APP_NAME))

        tk.Button(row, text="浏览…", command=browse, bg="#2B2B2B", fg=fg_main, relief="flat", padx=10).pack(
            side="right", padx=(8, 0)
        )
        tk.Checkbutton(
            root,
            text="创建桌面快捷方式（同时创建开始菜单快捷方式与卸载入口）",
            variable=desktop_var,
            bg="#141414",
            fg=fg_main,
            selectcolor="#1D1D1D",
            activebackground="#141414",
            activeforeground=fg_main,
            font=("Microsoft YaHei UI", 9),
        ).pack(anchor="w", padx=24, pady=(10, 2))
        tk.Checkbutton(
            root,
            text="安装完成后立即启动 AIRVA",
            variable=launch_var,
            bg="#141414",
            fg=fg_main,
            selectcolor="#1D1D1D",
            activebackground="#141414",
            activeforeground=fg_main,
            font=("Microsoft YaHei UI", 9),
        ).pack(anchor="w", padx=24, pady=(0, 6))

    tk.Label(
        root,
        text=f"用户数据目录（升级/卸载均保留）：{user_data_dir()}",
        bg="#141414",
        fg=fg_sub,
        font=("Consolas", 8),
    ).pack(anchor="w", padx=24, pady=(4, 12))

    status_var = tk.StringVar(value="")
    tk.Label(root, textvariable=status_var, bg="#141414", fg=accent, font=("Microsoft YaHei UI", 9)).pack(
        anchor="w", padx=24
    )

    btn_row = tk.Frame(root, bg="#141414")
    btn_row.pack(fill="x", padx=24, pady=(10, 16))

    def on_action() -> None:
        try:
            target = Path(dir_var.get().strip())
            if is_uninstall:
                status_var.set("正在卸载程序文件…")
                root.update()
                res = perform_uninstall(target)
                messagebox.showinfo(
                    "卸载完成",
                    f"已移除 AIRVA 程序文件与快捷方式。\n\n已完整保留用户数据目录：\n{res['preserved_user_data_dir']}",
                )
                root.destroy()
            else:
                status_var.set("正在安装 AIRVA，请稍候…")
                root.update()
                res = perform_install(target, create_desktop_shortcut=desktop_var.get())
                if launch_var.get():
                    subprocess.Popen([res["executable"]], cwd=res["install_dir"])
                messagebox.showinfo(
                    "安装完成",
                    f"AIRVA {APP_VERSION} 已安装到：\n{res['install_dir']}\n\n个人数据保存在：\n{res['user_data_dir']}",
                )
                root.destroy()
        except Exception as exc:
            messagebox.showerror("操作失败", str(exc))
            status_var.set(f"错误：{exc}")

    tk.Button(
        btn_row,
        text="确认卸载" if is_uninstall else "立即安装",
        command=on_action,
        bg=accent,
        fg="#141414",
        font=("Microsoft YaHei UI", 10, "bold"),
        relief="flat",
        padx=18,
        pady=6,
    ).pack(side="right")

    tk.Button(
        btn_row,
        text="取消",
        command=root.destroy,
        bg="#2B2B2B",
        fg=fg_main,
        font=("Microsoft YaHei UI", 10),
        relief="flat",
        padx=14,
        pady=6,
    ).pack(side="right", padx=(0, 8))

    root.mainloop()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=f"{APP_NAME} {APP_VERSION} Per-User Windows Installer")
    parser.add_argument("--silent", action="store_true", help="Run silently without GUI")
    parser.add_argument("--uninstall", action="store_true", help="Uninstall AIRVA while preserving user data")
    parser.add_argument("--install-dir", type=str, default=None, help="Target installation directory")
    parser.add_argument("--no-desktop-shortcut", action="store_true", help="Skip creating Desktop shortcut")
    parser.add_argument("--no-register", action="store_true", help="Skip Start Menu/Desktop/Registry writes (for isolated test)")
    args = parser.parse_args()

    target = Path(args.install_dir) if args.install_dir else default_install_dir()
    if args.silent:
        if args.uninstall:
            res = perform_uninstall(target, unregister_system=not args.no_register)
            print(res)
        else:
            res = perform_install(
                target,
                create_desktop_shortcut=not args.no_desktop_shortcut,
                register_system=not args.no_register,
            )
            print(res)
        return 0

    return run_gui(args.uninstall, target)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        if sys.platform == "win32":
            ctypes.windll.user32.MessageBoxW(0, str(exc), f"{APP_NAME} 安装程序错误", 0x10)
        raise
