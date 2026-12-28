"""AIRVA — Native Windows Desktop Application Launcher (v0.2.0).

Agents Independently Reproduce & Verify Analyses.
Native Edge WebView2 desktop shell featuring:
- User data physically separated from installation dir (%LOCALAPPDATA%\\AIRVA\\)
- Clean real workspace cold start (zero fake projects) + isolated Demo workspace
- Per-user Win32 single-instance lock bringing existing window to front on second launch
- Pre-paint dark/light/system theme initialization (zero dark-start white flash)
- System tray (pystray) with close-vs-quit lifecycle (keeps running when tasks/approvals active)
- Configurable Windows tray notifications (no sensitive body/paths by default)
- Native Windows Folder Picker, Save As dialogs, clipboard, DWM titlebar sync, custom .ico
- Graceful diagnostic error dialog (never blank white screen)
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wintypes
import hashlib
import json
import os
import secrets
import socket
import sys
import threading
import time
import traceback
import urllib.request
from pathlib import Path
from typing import Any

import uvicorn
import webview

# Support both source execution and PyInstaller frozen bundle
if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    BUNDLE_ROOT = Path(sys._MEIPASS)
else:
    BUNDLE_ROOT = Path(__file__).resolve().parent.parent
    BACKEND_DIR = BUNDLE_ROOT / "backend"
    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))


def find_free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def show_diagnostic_error(title: str, message: str, log_dir: Path | None = None) -> None:
    diag_id = secrets.token_hex(4).upper()
    full_msg = f"{message}\n\n诊断编号：AIRVA-{diag_id}"
    if log_dir:
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            log_file = log_dir / "diagnostics.log"
            with log_file.open("a", encoding="utf-8") as fh:
                fh.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] AIRVA-{diag_id} {title}\n{message}\n")
            full_msg += f"\n日志路径：{log_file}"
        except Exception:
            pass
    if sys.platform == "win32":
        try:
            ctypes.windll.user32.MessageBoxW(0, full_msg, title, 0x10)
            return
        except Exception:
            pass
    print(f"[{title}] {full_msg}", file=sys.stderr)


def detect_windows_prefers_dark() -> bool:
    if sys.platform != "win32":
        return True
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return int(val) == 0
    except Exception:
        return True


def read_persisted_theme_is_dark(db_path: Path) -> bool:
    """Read saved theme preference from SQLite BEFORE creating WebView2 to prevent white flash."""
    try:
        if db_path.exists():
            import sqlite3

            conn = sqlite3.connect(str(db_path), timeout=2.0)
            row = conn.execute("SELECT value_json FROM ui_state WHERE key = 'workspace_view'").fetchone()
            conn.close()
            if row:
                data = json.loads(row[0])
                pref = data.get("theme", "dark")
                if pref == "light":
                    return False
                if pref == "dark":
                    return True
                if pref == "system":
                    return detect_windows_prefers_dark()
    except Exception:
        pass
    return True  # Default executive dark theme


def set_windows_clipboard_text(text: str) -> bool:
    if sys.platform != "win32":
        return False
    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32

    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.CloseClipboard.restype = wintypes.BOOL

    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]

    data = (text + "\0").encode("utf-16-le")
    if not user32.OpenClipboard(None):
        return False
    try:
        user32.EmptyClipboard()
        hglobal = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not hglobal:
            return False
        ptr = kernel32.GlobalLock(hglobal)
        if not ptr:
            return False
        try:
            ctypes.memmove(ptr, data, len(data))
        finally:
            kernel32.GlobalUnlock(hglobal)
        user32.SetClipboardData(CF_UNICODETEXT, hglobal)
        return True
    finally:
        user32.CloseClipboard()


def _find_window_hwnd(title_substring: str, include_hidden: bool = False) -> int | None:
    if sys.platform != "win32":
        return None
    user32 = ctypes.windll.user32
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def enum_proc(hwnd: int, _lparam: int) -> bool:
        if include_hidden or user32.IsWindowVisible(hwnd):
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                if title_substring in buf.value:
                    found.append(hwnd)
        return True

    user32.EnumWindows(enum_proc, 0)
    return found[0] if found else None


def bring_window_to_front(title_substring: str) -> bool:
    if sys.platform != "win32":
        return False
    hwnd = _find_window_hwnd(title_substring, include_hidden=True)
    if not hwnd:
        return False
    user32 = ctypes.windll.user32
    SW_RESTORE = 9
    user32.ShowWindow(hwnd, SW_RESTORE)
    user32.SetForegroundWindow(hwnd)
    return True


def apply_windows_titlebar_theme(title_substring: str, dark: bool) -> bool:
    if sys.platform != "win32":
        return False
    hwnd = _find_window_hwnd(title_substring, include_hidden=True)
    if not hwnd:
        return False
    value = ctypes.c_int(1 if dark else 0)
    dwmapi = ctypes.windll.dwmapi
    user32 = ctypes.windll.user32
    applied = False
    for attr in (20, 19):
        hr = dwmapi.DwmSetWindowAttribute(
            wintypes.HWND(hwnd),
            ctypes.c_uint(attr),
            ctypes.byref(value),
            ctypes.sizeof(value),
        )
        if hr == 0:
            applied = True
            break
    if applied:
        SWP_FLAGS = 0x0001 | 0x0002 | 0x0004 | 0x0020
        user32.SetWindowPos(wintypes.HWND(hwnd), None, 0, 0, 0, 0, SWP_FLAGS)
    return applied


def apply_windows_app_icon(title_substring: str, ico_path: Path) -> bool:
    if sys.platform != "win32" or not ico_path.exists():
        return False
    hwnd = _find_window_hwnd(title_substring, include_hidden=True)
    if not hwnd:
        return False
    user32 = ctypes.windll.user32
    IMAGE_ICON = 1
    LR_LOADFROMFILE = 0x0010
    LR_DEFAULTSIZE = 0x0040
    WM_SETICON = 0x0080
    hicon_big = user32.LoadImageW(None, str(ico_path), IMAGE_ICON, 48, 48, LR_LOADFROMFILE | LR_DEFAULTSIZE)
    hicon_small = user32.LoadImageW(None, str(ico_path), IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
    if hicon_big:
        user32.SendMessageW(hwnd, WM_SETICON, 1, hicon_big)
    if hicon_small:
        user32.SendMessageW(hwnd, WM_SETICON, 0, hicon_small)
    return bool(hicon_big or hicon_small)


def capture_window_screenshot(title_substring: str, out_path: Path) -> bool:
    if sys.platform != "win32":
        return False
    from PIL import Image

    hwnd = _find_window_hwnd(title_substring)
    if not hwnd:
        return False

    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return False
    width = max(1, rect.right - rect.left)
    height = max(1, rect.bottom - rect.top)

    hwnd_dc = user32.GetWindowDC(hwnd)
    mfc_dc = gdi32.CreateCompatibleDC(hwnd_dc)
    bitmap = gdi32.CreateCompatibleBitmap(hwnd_dc, width, height)
    old_obj = gdi32.SelectObject(mfc_dc, bitmap)

    try:
        ok = user32.PrintWindow(hwnd, mfc_dc, 2)
        if not ok:
            ok = user32.PrintWindow(hwnd, mfc_dc, 0)

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [
                ("biSize", wintypes.DWORD),
                ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD),
            ]

        bmi = BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.biWidth = width
        bmi.biHeight = -height
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = 0

        buf = ctypes.create_string_buffer(width * height * 4)
        gdi32.GetDIBits(mfc_dc, bitmap, 0, height, buf, ctypes.byref(bmi), 0)
        img = Image.frombuffer("RGBA", (width, height), buf, "raw", "BGRA", 0, 1).convert("RGB")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        img.save(out_path, format="PNG")
        return bool(ok)
    finally:
        gdi32.SelectObject(mfc_dc, old_obj)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(mfc_dc)
        user32.ReleaseDC(hwnd, hwnd_dc)


class SingleInstanceGuard:
    """Per-user Win32 Named Mutex + loopback wake helper (T21)."""

    def __init__(self, data_root: Path) -> None:
        self._data_root = data_root.resolve()
        self._wake_file = self._data_root / "instance_wake.json"
        digest = hashlib.sha256(str(self._data_root).lower().encode("utf-8")).hexdigest()[:12]
        self._mutex_name = f"Local\\AIRVA_Desktop_SingleInstance_{digest}"
        self._handle: int | None = None

    def try_acquire(self) -> bool:
        if sys.platform != "win32":
            return True
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        handle = kernel32.CreateMutexW(None, False, self._mutex_name)
        err = kernel32.GetLastError()
        ERROR_ALREADY_EXISTS = 183
        if err == ERROR_ALREADY_EXISTS:
            if handle:
                kernel32.CloseHandle(handle)
            return False
        self._handle = handle
        return True

    def write_wake_info(self, port: int, wake_token: str) -> None:
        self._data_root.mkdir(parents=True, exist_ok=True)
        self._wake_file.write_text(
            json.dumps({"port": port, "wake_token": wake_token, "pid": os.getpid()}),
            encoding="utf-8",
        )

    def wake_existing_instance(self, title_substring: str) -> bool:
        # Try loopback wake endpoint first (handles hidden-in-tray window reliably!)
        try:
            if self._wake_file.exists():
                info = json.loads(self._wake_file.read_text(encoding="utf-8"))
                port = int(info["port"])
                tok = str(info["wake_token"])
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/__airva_wake",
                    data=json.dumps({"wake_token": tok}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=2.0) as resp:
                    if resp.status == 200:
                        return True
        except Exception:
            pass
        return bring_window_to_front(title_substring)

    def release(self) -> None:
        try:
            if self._wake_file.exists():
                self._wake_file.unlink(missing_ok=True)
        except Exception:
            pass
        if sys.platform == "win32" and self._handle:
            ctypes.windll.kernel32.CloseHandle(self._handle)
            self._handle = None


class DesktopApi:
    """Native OS bridge exposed to the desktop UI via window.pywebview.api."""

    def __init__(
        self,
        fastapi_app_or_state: Any,
        port: int,
        session_token: str,
        window_title: str,
        tray_holder: dict[str, Any] | None = None,
    ) -> None:
        self._app_or_state = fastapi_app_or_state
        self._port = port
        self._session_token = session_token
        self._window_title = window_title
        self._tray_holder = tray_holder if tray_holder is not None else {}
        self._window: webview.Window | None = None
        self._latest_target: dict[str, Any] | None = None
        self._notification_targets: list[dict[str, Any]] = []

    @property
    def _state(self) -> Any:
        return getattr(self._app_or_state, "state", self._app_or_state)

    def attach_window(self, window: webview.Window) -> None:
        self._window = window

    def get_info(self) -> dict[str, Any]:
        from app.config import APP_VERSION

        return {
            "isDesktop": True,
            "shell": "pywebview-edgechromium",
            "platform": sys.platform,
            "appVersion": APP_VERSION,
            "apiBaseUrl": f"http://127.0.0.1:{self._port}",
            "sessionToken": self._session_token,
            "dataDir": str(self._state.paths.base_dir),
        }

    def set_theme(self, theme: str) -> dict[str, Any]:
        is_dark = detect_windows_prefers_dark() if theme == "system" else (theme == "dark")
        applied = apply_windows_titlebar_theme(self._window_title, is_dark)
        return {"ok": True, "theme": "dark" if is_dark else "light", "titlebarSynced": applied}

    def copy_text(self, text: str) -> dict[str, Any]:
        ok = set_windows_clipboard_text(str(text or ""))
        return {"ok": ok}

    def pick_directory(self, title: str = "选择本地科研项目目录") -> dict[str, Any]:
        if not self._window:
            return {"ok": False, "canceled": True}
        folder_dialog = getattr(getattr(webview, "FileDialog", None), "FOLDER", getattr(webview, "FOLDER_DIALOG", 30))
        result = self._window.create_file_dialog(folder_dialog)
        if not result:
            return {"ok": False, "canceled": True}
        chosen = result[0] if isinstance(result, (list, tuple)) else str(result)
        return {"ok": True, "path": str(chosen)}

    def notify(self, title: str, body: str, target_json: str = "") -> dict[str, Any]:
        notif_id = f"notif_{secrets.token_hex(4)}"
        parsed_target: dict[str, Any] | None = None
        if target_json:
            try:
                parsed = json.loads(target_json)
                if isinstance(parsed, dict):
                    parsed_target = {**parsed, "notification_id": notif_id, "title": (str(title) or "AIRVA")[:60]}
                    self._latest_target = parsed_target
                    self._notification_targets.append(parsed_target)
                    # Keep bounded FIFO history (last 20) so older notifications A remain clickable even after B arrives
                    if len(self._notification_targets) > 20:
                        self._notification_targets = self._notification_targets[-20:]
                    self._tray_holder["latest_target"] = parsed_target
                    self._tray_holder["notification_targets"] = list(self._notification_targets)
            except Exception:
                pass
        tray = self._tray_holder.get("icon")
        if tray is not None:
            try:
                # Safe non-sensitive notification (no private file paths or body leaks; never steals focus)
                safe_title = (str(title) or "AIRVA")[:60]
                safe_body = (str(body) or "有新的待处理事项")[:120]
                tray.notify(safe_body, safe_title)
                return {"ok": True, "notificationId": notif_id, "hasTarget": bool(parsed_target)}
            except Exception:
                pass
        return {"ok": False, "notificationId": notif_id, "hasTarget": bool(parsed_target)}

    def list_notifications(self) -> list[dict[str, Any]]:
        return list(self._notification_targets)

    def navigate_to_notification(self, notification_id: str) -> bool:
        found = next((t for t in self._notification_targets if t.get("notification_id") == notification_id), None)
        if not found:
            return False
        return self.navigate_to_target(found)

    def navigate_to_target(self, target: dict[str, Any] | None = None) -> bool:
        chosen = target or self._latest_target or self._tray_holder.get("latest_target")
        if not chosen or not self._window:
            return False
        try:
            payload = json.dumps(chosen, ensure_ascii=False)
            self._window.evaluate_js(
                f"window.__airvaNavigateTarget && window.__airvaNavigateTarget({payload})"
            )
            return True
        except Exception:
            return False

    def save_revision_image(self, revision_id: str, suggested_name: str = "") -> dict[str, Any]:
        from app.services.review_engine import ActionError

        try:
            raw_bytes, _media_type, default_name = self._state.engine.get_revision_content_bytes(revision_id)
        except ActionError as exc:
            return {"ok": False, "detail": exc.message}

        if not self._window:
            return {"ok": False, "detail": "桌面窗口未就绪"}

        save_dialog = getattr(getattr(webview, "FileDialog", None), "SAVE", getattr(webview, "SAVE_DIALOG", 20))
        result = self._window.create_file_dialog(
            save_dialog,
            save_filename=suggested_name or default_name,
            file_types=("PNG 图像 (*.png)",),
        )
        if not result:
            return {"ok": False, "canceled": True}
        target_path = Path(result[0] if isinstance(result, (list, tuple)) else str(result))
        target_path.write_bytes(raw_bytes)
        return {"ok": True, "filePath": str(target_path), "bytes": len(raw_bytes)}

    def save_export_file(self, filename: str, content: str) -> dict[str, Any]:
        if not self._window:
            return {"ok": False, "detail": "桌面窗口未就绪"}
        save_dialog = getattr(getattr(webview, "FileDialog", None), "SAVE", getattr(webview, "SAVE_DIALOG", 20))
        ext = Path(filename or "export.md").suffix.lstrip(".") or "md"
        result = self._window.create_file_dialog(
            save_dialog,
            save_filename=filename or "audit_export.md",
            file_types=(f"{ext.upper()} 文件 (*.{ext})", "所有文件 (*.*)"),
        )
        if not result:
            return {"ok": False, "canceled": True}
        target_path = Path(result[0] if isinstance(result, (list, tuple)) else str(result))
        target_path.write_text(str(content or ""), encoding="utf-8")
        return {"ok": True, "filePath": str(target_path)}

    def open_exports_dir(self) -> dict[str, Any]:
        exports_dir = self._state.paths.exports_dir
        exports_dir.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(str(exports_dir))  # noqa: S606
        return {"ok": True, "path": str(exports_dir)}


def load_window_geometry(state_file: Path) -> dict[str, Any]:
    try:
        if state_file.exists():
            d = json.loads(state_file.read_text(encoding="utf-8"))
            return {
                "width": max(960, min(2200, int(d.get("width", 1366)))),
                "height": max(660, min(1400, int(d.get("height", 820)))),
                "x": int(d["x"]) if isinstance(d.get("x"), (int, float)) else None,
                "y": int(d["y"]) if isinstance(d.get("y"), (int, float)) else None,
            }
    except Exception:
        pass
    return {"width": 1366, "height": 820, "x": None, "y": None}


def save_window_geometry(window: webview.Window, state_file: Path) -> None:
    try:
        state_file.parent.mkdir(parents=True, exist_ok=True)
        state_file.write_text(
            json.dumps(
                {"width": window.width, "height": window.height, "x": window.x, "y": window.y},
                indent=2,
            ),
            encoding="utf-8",
        )
    except Exception:
        pass


def start_system_tray(
    ico_path: Path,
    png_path: Path,
    on_show: Any,
    on_open_latest_target: Any,
    on_open_notification_by_id: Any,
    on_quit: Any,
    tray_holder: dict[str, Any],
) -> None:
    """Start Windows system tray icon on a background daemon thread (T21 & T22)."""
    try:
        import pystray
        from PIL import Image

        img_src = png_path if png_path.exists() else ico_path
        image = Image.open(img_src) if img_src.exists() else Image.new("RGBA", (32, 32), (241, 188, 89, 255))

        def _recent_notification_items():
            targets = list(tray_holder.get("notification_targets") or [])[-5:]
            if not targets:
                return [pystray.MenuItem("暂无待处理通知", lambda _i, _m: None, enabled=False)]
            items = []
            for idx, tgt in enumerate(reversed(targets), start=1):
                nid = str(tgt.get("notification_id") or "")
                label = f"{idx}. {tgt.get('title') or '待处理事项'}"
                items.append(
                    pystray.MenuItem(
                        label,
                        lambda _icon, _item, target_nid=nid: on_open_notification_by_id(target_nid),
                    )
                )
            return items

        menu = pystray.Menu(
            pystray.MenuItem("显示 AIRVA", lambda _icon, _item: on_show(), default=True),
            pystray.MenuItem("查看最新待处理", lambda _icon, _item: on_open_latest_target()),
            pystray.MenuItem("待处理通知队列", pystray.Menu(lambda: _recent_notification_items())),
            pystray.MenuItem("退出 AIRVA", lambda _icon, _item: on_quit()),
        )
        icon = pystray.Icon("AIRVA", image, "AIRVA · 智能体独立复现与核验分析", menu)
        tray_holder["icon"] = icon
        t = threading.Thread(target=icon.run, name="airva-tray", daemon=True)
        t.start()
    except Exception:
        pass


def run_desktop_smoke(
    window: webview.Window,
    title_substring: str,
    capture_dir: Path | None,
    result_holder: dict[str, Any],
) -> None:
    """Comprehensive Round 2 Desktop Verification across Dark/Light/Narrow + T26/T27/T29/T30."""
    report: dict[str, Any] = {"passed": True, "checks": [], "screenshots": [], "errors": []}

    def js(code: str) -> Any:
        return window.evaluate_js(code)

    def record(name: str, ok: bool, detail: Any) -> None:
        report["checks"].append({"name": name, "ok": bool(ok), "detail": detail})
        if not ok:
            report["passed"] = False

    def snap(name: str) -> None:
        if not capture_dir:
            return
        time.sleep(0.45)
        out = capture_dir / f"{name}.png"
        if capture_window_screenshot(title_substring, out):
            report["screenshots"].append(str(out))

    try:
        # Wait for React UI mount
        for _ in range(60):
            ready = js("Boolean(document.querySelector('[data-testid=\"main-nav-rail\"]'))")
            if ready:
                break
            time.sleep(0.2)

        js("window.__smokeErrors = []; window.addEventListener('error', e => window.__smokeErrors.push(e.message));")

        # 1. Clean Real Cold Start + Zero Fake Projects + Zero Glassmorphism + Dark Default (#141414)
        cold = js("""(() => {
            const sheets = Array.from(document.styleSheets);
            let glassRules = 0;
            for (const s of sheets) {
                try {
                    for (const r of Array.from(s.cssRules || [])) {
                        const t = r.cssText || '';
                        if (t.includes('backdrop-filter') && !t.includes('none')) glassRules++;
                    }
                } catch (e) {}
            }
            return {
                isDesktop: Boolean(window.pywebview && window.pywebview.api),
                cleanOnboarding: Boolean(document.querySelector('[data-testid="clean-onboarding"]')),
                theme: document.documentElement.getAttribute('data-theme'),
                bodyBg: getComputedStyle(document.body).backgroundColor,
                railBg: getComputedStyle(document.querySelector('[data-testid="main-nav-rail"]')).backgroundColor,
                glassRules,
                noTopbarModelDup: !Boolean(document.querySelector('[data-testid="topbar-model-trigger"]')),
            };
        })()""")
        record(
            "R2_01_clean_cold_start_and_solid_dark_tokens",
            bool(
                cold
                and cold["isDesktop"]
                and cold["cleanOnboarding"]
                and cold["theme"] == "dark"
                and cold["bodyBg"] == "rgb(20, 20, 20)"
                and cold["railBg"] == "rgb(16, 16, 16)"
                and cold["glassRules"] == 0
                and cold["noTopbarModelDup"]
            ),
            cold,
        )
        snap("01_clean_cold_start_dark")

        # 2. Switch to Isolated Demo Workspace -> Capture Overview (Dark)
        js("document.querySelector('[data-testid=\"onboarding-enter-demo-btn\"]')?.click()")
        time.sleep(0.8)
        js("document.querySelector('[data-testid=\"nav-overview\"]')?.click()")
        time.sleep(0.45)
        ov = js("""(() => ({
            hasOverview: Boolean(document.querySelector('[data-testid="overview-view"]')),
            kpiCount: document.querySelectorAll('.summary-kpi-card').length,
            hasPending: Boolean(document.querySelector('[data-testid="overview-pending-section"]')),
            bodyText: document.body.innerText.slice(0, 220),
        }))()""")
        record(
            "R2_02_demo_overview_dark",
            bool(ov and ov["hasOverview"] and ov["kpiCount"] == 2 and ov["hasPending"]),
            ov,
        )
        snap("02_overview_dark")

        # 3. Main Conversation T29 End-to-End (Goal -> Auto-Fix 2500->2000 -> Unified Delivery, 0 subsession, 0 relay)
        js("document.querySelector('[data-testid=\"rail-project-proj-demo-01\"]')?.click()")
        time.sleep(0.45)
        js("document.querySelector('[data-testid=\"task-tab-dispatch\"]')?.click()")
        time.sleep(0.4)
        js("document.querySelector('[data-testid=\"quick-goal-t29\"]')?.click()")
        time.sleep(2.4)  # allow earlier workspace-switch toast to clear before screenshot
        t29 = js("""(() => {
            const text = document.body.innerText;
            const delivery = document.querySelector('[data-testid^="delivery-card-"]');
            const trace = document.querySelector('[data-testid^="correction-trace-"]');
            const hasComposerModel = Boolean(document.querySelector('[data-testid="composer-model-trigger"]'));
            const hasKatex = document.querySelectorAll('.katex').length > 0;
            const noHypeWord = !text.includes('可直接用于组会');
            const traceCollapsed = Boolean(trace && !trace.open);
            const noDupPillInDelivery = delivery ? delivery.querySelectorAll('.pill-pass').length === 0 : false;
            return {
                hasDelivery: Boolean(delivery),
                hasComposerModel,
                hasKatex,
                noHypeWord,
                traceCollapsed,
                noDupPillInDelivery,
            };
        })()""")
        record(
            "R2_03_t29_main_dispatch_dark",
            bool(
                t29
                and t29["hasDelivery"]
                and t29["hasComposerModel"]
                and t29["hasKatex"]
                and t29["noHypeWord"]
                and t29["traceCollapsed"]
                and t29["noDupPillInDelivery"]
            ),
            t29,
        )
        snap("03_main_dispatch_dark")

        # 3b. Expand dispatch tree -> verify hierarchical revision branch + convergence hint
        js("document.querySelector('[data-testid^=\"toggle-steps-\"]')?.click()")
        time.sleep(0.35)
        js("document.querySelector('.dispatch-scroll')?.scrollTo(0, 0)")
        time.sleep(0.25)
        tree_chk = js("""(() => ({
            hasTree: Boolean(document.querySelector('.flow-tree-container')),
            hasRevisionBranch: Boolean(document.querySelector('.flow-branch-box')),
            hasMergeHint: Boolean(document.querySelector('.flow-merge-hint')),
        }))()""")
        record(
            "R2_03b_dispatch_flow_tree_branch",
            bool(tree_chk and tree_chk["hasTree"] and tree_chk["hasRevisionBranch"] and tree_chk["hasMergeHint"]),
            tree_chk,
        )
        snap("03b_main_dispatch_tree_dark")
        js("document.querySelector('[data-testid^=\"toggle-steps-\"]')?.click()")
        time.sleep(0.2)

        # 4. Open Unified Inbox -> Capture Approval Detail (Dark) & approve allow_once
        js("document.querySelector('[data-testid=\"nav-inbox\"]')?.click()")
        time.sleep(0.5)
        inb = js("""(() => {
            const jsonDet = document.querySelector('[data-testid="inbox-evidence-json-disclosure"]');
            return {
                hasInbox: Boolean(document.querySelector('[data-testid="inbox-view"]')),
                hasDetail: Boolean(document.querySelector('[data-testid="inbox-detail-pane"]')),
                hasBoundaryNotice: document.body.innerText.includes('执行授权边界'),
                rawJsonCollapsed: !jsonDet || !jsonDet.open,
            };
        })()""")
        record(
            "R2_04_inbox_approval_detail_dark",
            bool(inb and inb["hasInbox"] and inb["hasDetail"] and inb["hasBoundaryNotice"] and inb["rawJsonCollapsed"]),
            inb,
        )
        snap("04_inbox_approval_dark")

        # 5. Open Figure Review Results (Dark) -> verify white-paper plot + P1 cross-figure linkage
        js("document.querySelector('[data-testid=\"rail-project-proj-demo-01\"]')?.click()")
        time.sleep(0.4)
        js("document.querySelector('[data-testid=\"task-tab-results\"]')?.click()")
        time.sleep(0.55)
        js("document.querySelector('[data-testid=\"anchor-pin-pmt_1\"]')?.click()")
        time.sleep(0.35)
        res_dark = js("""(() => {
            const frame = document.querySelector('.figure-content-frame');
            const img = document.querySelector('.figure-img');
            const tag = document.querySelector('.anchor-pin-tag');
            let tagOverlapsOtherPin = false;
            if (tag) {
                const tr = tag.getBoundingClientRect();
                for (const pin of Array.from(document.querySelectorAll('.anchor-pin:not(.selected)'))) {
                    const pr = pin.getBoundingClientRect();
                    const overlaps = !(tr.right < pr.left || tr.left > pr.right || tr.bottom < pr.top || tr.top > pr.bottom);
                    if (overlaps) tagOverlapsOtherPin = true;
                }
            }
            return {
                hasResults: Boolean(document.querySelector('[data-testid="results-workspace"]')),
                frameBg: frame ? getComputedStyle(frame).backgroundColor : '',
                imgLoaded: Boolean(img && img.complete && img.naturalWidth > 0),
                hasKatex: document.querySelectorAll('.katex').length > 0,
                p1Selected: document.querySelector('[data-testid="data-row-pmt_1"]')?.classList.contains('selected-row') || false,
                tagPresent: Boolean(tag),
                tagOverlapsOtherPin,
            };
        })()""")
        record(
            "R2_05_results_figure_review_dark",
            bool(
                res_dark
                and res_dark["hasResults"]
                and res_dark["frameBg"] == "rgb(255, 255, 255)"
                and res_dark["imgLoaded"]
                and res_dark["hasKatex"]
                and res_dark["p1Selected"]
                and res_dark["tagPresent"]
                and not res_dark["tagOverlapsOtherPin"]
            ),
            res_dark,
        )
        snap("05_results_figure_dark")

        # 6. Research Records & Dependency Impact Graph (T25)
        js("document.querySelector('[data-testid=\"nav-records\"]')?.click()")
        time.sleep(0.5)
        rec_chk = js("""(() => ({
            hasRecords: Boolean(document.querySelector('[data-testid="records-view"]')),
            hasImpact: Boolean(document.querySelector('[data-testid="record-impact-card"]')),
            textOk: document.body.innerText.includes('依赖影响链'),
        }))()""")
        record("R2_06_records_impact_dark", bool(rec_chk and rec_chk["hasRecords"] and rec_chk["hasImpact"]), rec_chk)
        snap("06_records_impact_dark")

        # 7. Light Mode Verification across the 4 key pages (Overview, Main Dispatch, Inbox, Results)
        js("document.querySelector('[data-testid=\"theme-toggle-btn\"]')?.click()")
        time.sleep(0.45)
        light_tok = js("""(() => ({
            theme: document.documentElement.getAttribute('data-theme'),
            bodyBg: getComputedStyle(document.body).backgroundColor,
            railBg: getComputedStyle(document.querySelector('[data-testid="main-nav-rail"]')).backgroundColor,
        }))()""")
        record(
            "R2_07_light_theme_tokens",
            bool(
                light_tok
                and light_tok["theme"] == "light"
                and light_tok["bodyBg"] == "rgb(255, 255, 255)"
                and light_tok["railBg"] == "rgb(244, 244, 243)"
            ),
            light_tok,
        )

        js("document.querySelector('[data-testid=\"nav-overview\"]')?.click()")
        time.sleep(0.4)
        snap("07_overview_light")

        js("document.querySelector('[data-testid=\"rail-project-proj-demo-01\"]')?.click()")
        time.sleep(0.35)
        js("document.querySelector('[data-testid=\"task-tab-dispatch\"]')?.click()")
        time.sleep(0.4)
        snap("08_main_dispatch_light")

        js("document.querySelector('[data-testid=\"nav-inbox\"]')?.click()")
        time.sleep(0.4)
        snap("09_inbox_approval_light")

        js("document.querySelector('[data-testid=\"rail-project-proj-demo-01\"]')?.click()")
        time.sleep(0.35)
        js("document.querySelector('[data-testid=\"task-tab-results\"]')?.click()")
        time.sleep(0.45)
        snap("10_results_figure_light")

        # 7b. 6-language UI switch (zh-CN / en / fr / ja / it / de) while sidebar is visible
        i18n_res = js("""(() => {
            const sel = document.querySelector('[data-testid="rail-language-select"]');
            if (!sel) return { ok: false, reason: 'missing_select' };
            return { ok: true, optionCount: sel.options.length, codes: Array.from(sel.options).map(o => o.value) };
        })()""")
        lang_ok = bool(i18n_res and i18n_res.get("ok") and i18n_res.get("optionCount") == 6)
        if lang_ok:
            js("""(() => {
                const sel = document.querySelector('[data-testid="rail-language-select"]');
                const setter = Object.getOwnPropertyDescriptor(window.HTMLSelectElement.prototype, 'value').set;
                setter.call(sel, 'en');
                sel.dispatchEvent(new Event('change', { bubbles: true }));
            })()""")
            time.sleep(0.25)
            en_txt = js("document.querySelector('[data-testid=\"nav-overview\"]')?.innerText || ''")
            js("""(() => {
                const sel = document.querySelector('[data-testid="rail-language-select"]');
                const setter = Object.getOwnPropertyDescriptor(window.HTMLSelectElement.prototype, 'value').set;
                setter.call(sel, 'ja');
                sel.dispatchEvent(new Event('change', { bubbles: true }));
            })()""")
            time.sleep(0.25)
            ja_txt = js("document.querySelector('[data-testid=\"nav-overview\"]')?.innerText || ''")
            js("""(() => {
                const sel = document.querySelector('[data-testid="rail-language-select"]');
                const setter = Object.getOwnPropertyDescriptor(window.HTMLSelectElement.prototype, 'value').set;
                setter.call(sel, 'zh-CN');
                sel.dispatchEvent(new Event('change', { bubbles: true }));
            })()""")
            time.sleep(0.2)
            i18n_detail = {
                "optionCount": i18n_res.get("optionCount"),
                "codes": i18n_res.get("codes"),
                "enLabel": en_txt,
                "jaLabel": ja_txt,
            }
            lang_ok = (en_txt.strip() == "Overview") and (ja_txt.strip() == "概要")
        else:
            i18n_detail = i18n_res
        record("R2_10_i18n_six_languages", bool(lang_ok), i18n_detail)

        # 8. Narrow Window (960x700) Verification — BOTH rails collapse & full scientific figure visible above the fold!
        window.resize(960, 700)
        time.sleep(0.55)
        js("document.querySelector('[data-testid=\"theme-toggle-btn\"]')?.click()")  # back to dark
        time.sleep(0.45)
        narrow = js("""(() => {
            const img = document.querySelector('.figure-img');
            const rect = img ? img.getBoundingClientRect() : null;
            const visTop = rect ? Math.max(0, rect.top) : 0;
            const visBottom = rect ? Math.min(window.innerHeight, rect.bottom) : 0;
            const visibleHeight = Math.max(0, visBottom - visTop);
            return {
                width: window.innerWidth,
                height: window.innerHeight,
                railHidden: !Boolean(document.querySelector('[data-testid="main-nav-rail"]')),
                inspectorCollapsed: !Boolean(document.querySelector('.right-inspector')),
                hasInspectorToggleBtn: Boolean(document.querySelector('[data-testid="toggle-inspector-drawer-btn"]')),
                noHorizOverflow: document.documentElement.scrollWidth <= window.innerWidth + 2,
                imgTop: rect ? Math.round(rect.top) : -1,
                imgWidth: rect ? Math.round(rect.width) : 0,
                imgVisibleHeight: Math.round(visibleHeight),
                imgBottomFitsViewport: Boolean(rect && rect.bottom <= window.innerHeight - 30),
            };
        })()""")
        record(
            "R2_08_narrow_window_layout",
            bool(
                narrow
                and narrow["railHidden"]
                and narrow["inspectorCollapsed"]
                and narrow["hasInspectorToggleBtn"]
                and narrow["noHorizOverflow"]
                and narrow["imgTop"] >= 0
                and narrow["imgTop"] < narrow["height"] * 0.45
                and narrow["imgVisibleHeight"] >= 220
                and narrow["imgWidth"] >= 460
                and narrow["imgBottomFitsViewport"]
            ),
            narrow,
        )
        snap("11_narrow_960_dark")

        # 9. Notification deep-link navigation (T22)
        js("window.__airvaNavigateTarget && window.__airvaNavigateTarget({ view: 'inbox' })")
        time.sleep(0.35)
        dl = js("Boolean(document.querySelector('[data-testid=\"inbox-view\"]'))")
        record("R2_09_notification_deeplink", bool(dl), {"navigatedToInbox": bool(dl)})

        errs = js("window.__smokeErrors || []")
        if errs:
            report["errors"] = errs
            report["passed"] = False
    except Exception as exc:
        report["passed"] = False
        report["fatalError"] = repr(exc)

    result_holder["report"] = report
    if capture_dir:
        capture_dir.mkdir(parents=True, exist_ok=True)
        (capture_dir / "desktop_smoke_report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    try:
        print(json.dumps(report, ensure_ascii=True, indent=2), flush=True)
    except Exception:
        pass
    window.destroy()


def main() -> int:
    parser = argparse.ArgumentParser(description="AIRVA — Agents Independently Reproduce & Verify Analyses")
    parser.add_argument("--smoke-test", action="store_true", help="Run automated desktop verification and exit")
    parser.add_argument("--capture-dir", type=str, default=None, help="Directory to save desktop screenshots")
    parser.add_argument("--runtime-dir", type=str, default=None, help="Override user data directory")
    parser.add_argument("--demo", action="store_true", help="Start directly in isolated offline demo workspace")
    parser.add_argument("--allow-multiple", action="store_true", help="Bypass single-instance lock (for tests)")
    args = parser.parse_args()

    session_token = secrets.token_urlsafe(24)
    os.environ["WORKBENCH_SESSION_TOKEN"] = session_token
    if args.runtime_dir:
        os.environ["WORKBENCH_RUNTIME_DIR"] = str(Path(args.runtime_dir).resolve())

    from app.config import FRONTEND_DIST_DIR, RuntimePaths
    from app.main import create_app

    base_paths = RuntimePaths()
    base_paths.ensure_dirs()
    logs_dir = base_paths.logs_dir

    if not (FRONTEND_DIST_DIR / "index.html").exists():
        show_diagnostic_error(
            "AIRVA 启动失败",
            f"未找到前端静态资源：{FRONTEND_DIST_DIR / 'index.html'}\n请重新安装 AIRVA 或先构建前端资源。",
            logs_dir,
        )
        return 1

    window_title = "AIRVA · 智能体独立复现与核验分析"
    instance_guard = SingleInstanceGuard(base_paths.base_dir)
    if not args.smoke_test and not args.allow_multiple:
        if not instance_guard.try_acquire():
            instance_guard.wake_existing_instance(window_title)
            return 0

    try:
        fastapi_app = create_app(runtime_paths=base_paths, seed=bool(args.demo))
    except Exception as exc:
        instance_guard.release()
        show_diagnostic_error("AIRVA 数据初始化失败", f"无法打开本地工作区数据库：\n{exc}\n{traceback.format_exc(limit=3)}", logs_dir)
        return 1

    # Add internal loopback wake endpoint for single-instance focus restoration
    wake_token = secrets.token_urlsafe(16)
    window_holder: dict[str, webview.Window | None] = {"window": None}
    tray_holder: dict[str, Any] = {"icon": None}
    force_quit_flag = {"quit": False}

    def restore_window() -> None:
        win = window_holder.get("window")
        if win is not None:
            try:
                win.show()
                win.restore()
            except Exception:
                pass
        bring_window_to_front(window_title)

    from fastapi import Request
    from fastapi.responses import JSONResponse

    @fastapi_app.post("/__airva_wake")
    async def airva_wake(request: Request):
        body = await request.json()
        if body.get("wake_token") != wake_token:
            return JSONResponse(status_code=403, content={"ok": False})
        threading.Thread(target=restore_window, daemon=True).start()
        return {"ok": True}

    port = find_free_loopback_port()
    instance_guard.write_wake_info(port, wake_token)

    uvi_config = uvicorn.Config(
        fastapi_app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        access_log=False,
    )
    server = uvicorn.Server(uvi_config)
    server_thread = threading.Thread(target=server.run, name="airva-local-api", daemon=True)
    server_thread.start()

    deadline = time.time() + 10.0
    while not server.started and time.time() < deadline:
        time.sleep(0.05)

    if not server.started:
        instance_guard.release()
        show_diagnostic_error("AIRVA 本地服务启动失败", f"本地回环端口 127.0.0.1:{port} 未能就绪。", logs_dir)
        return 1

    geom_file = base_paths.window_state_path
    geom = load_window_geometry(geom_file)
    start_dark = read_persisted_theme_is_dark(fastapi_app.state.paths.db_path)

    ico_path = BUNDLE_ROOT / "desktop" / "assets" / "AIRVA.ico"
    png_path = BUNDLE_ROOT / "desktop" / "assets" / "AIRVA.png"

    js_api = DesktopApi(fastapi_app, port, session_token, window_title, tray_holder)
    window = webview.create_window(
        title=window_title,
        url=f"http://127.0.0.1:{port}/",
        js_api=js_api,
        width=geom["width"],
        height=geom["height"],
        x=geom["x"],
        y=geom["y"],
        min_size=(760, 560),
        resizable=True,
        background_color="#141414" if start_dark else "#FFFFFF",
    )
    window_holder["window"] = window
    js_api.attach_window(window)

    def explicit_quit() -> None:
        force_quit_flag["quit"] = True
        save_window_geometry(window, geom_file)
        try:
            window.destroy()
        except Exception:
            pass

    def on_shown() -> None:
        apply_windows_titlebar_theme(window_title, start_dark)
        apply_windows_app_icon(window_title, ico_path)

    def on_closing() -> bool:
        save_window_geometry(window, geom_file)
        if args.smoke_test or force_quit_flag["quit"]:
            return True
        # Check lifecycle status: keep running in tray if tasks or approvals are active (T21)
        try:
            db = fastapi_app.state.db
            with db.readonly() as conn:
                act = conn.execute(
                    "SELECT COUNT(*) AS c FROM dispatches WHERE status IN ('running', 'awaiting_decision')"
                ).fetchone()["c"]
                pend = conn.execute(
                    "SELECT COUNT(*) AS c FROM approvals WHERE status = 'pending'"
                ).fetchone()["c"]
                ui_row = conn.execute("SELECT value_json FROM ui_state WHERE key = 'workspace_view'").fetchone()
                cb = json.loads(ui_row["value_json"]).get("close_behavior", "tray_when_active") if ui_row else "tray_when_active"
            if act > 0 or pend > 0 or cb == "always_tray":
                window.hide()
                tray = tray_holder.get("icon")
                if tray is not None:
                    try:
                        tray.notify("后台任务或待审批事项将继续运行，右键托盘可完全退出。", "AIRVA 已最小化到托盘")
                    except Exception:
                        pass
                return False
        except Exception:
            pass
        return True

    window.events.shown += on_shown
    window.events.closing += on_closing

    def open_latest_target() -> None:
        restore_window()
        js_api.navigate_to_target()

    def open_notification_by_id(nid: str) -> None:
        restore_window()
        js_api.navigate_to_notification(nid)

    if not args.smoke_test:
        start_system_tray(
            ico_path, png_path, restore_window, open_latest_target, open_notification_by_id, explicit_quit, tray_holder
        )

    smoke_holder: dict[str, Any] = {}
    try:
        if args.smoke_test:
            cap_dir = Path(args.capture_dir).resolve() if args.capture_dir else None

            def start_smoke() -> None:
                apply_windows_titlebar_theme(window_title, start_dark)
                apply_windows_app_icon(window_title, ico_path)
                run_desktop_smoke(window, window_title, cap_dir, smoke_holder)

            webview.start(start_smoke, gui="edgechromium", debug=False)
        else:
            webview.start(gui="edgechromium", debug=False)
    except Exception as exc:
        show_diagnostic_error(
            "AIRVA 桌面界面运行异常",
            f"WebView2 桌面外壳未能启动（请确认系统已安装 Microsoft Edge WebView2 Runtime）：\n{exc}",
            logs_dir,
        )
        return 1
    finally:
        tray = tray_holder.get("icon")
        if tray is not None:
            try:
                tray.stop()
            except Exception:
                pass
        server.should_exit = True
        server_thread.join(timeout=2.5)
        instance_guard.release()

    if args.smoke_test:
        rep = smoke_holder.get("report", {})
        return 0 if rep.get("passed") else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
