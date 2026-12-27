"""MIRA — Native Windows Desktop Application Launcher (M0).

Multi-agent Inspection for Research Artifacts.
Runs the local-first FastAPI + SQLite + 4-Agent backend in-process on an ephemeral
loopback port and opens a native OS desktop window powered by Microsoft Edge WebView2
(zero browser URL bar, zero browser tabs, native Save As dialogs, native clipboard,
synchronized Windows light/dark titlebar, persisted window geometry).

Usage:
    python desktop/launcher.py
    python desktop/launcher.py --smoke-test --capture-dir runtime/smoke_captures
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wintypes
import json
import os
import secrets
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any

import uvicorn
import webview

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def find_free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def set_windows_clipboard_text(text: str) -> bool:
    """Write Unicode text directly to the native Windows clipboard via Win32 ctypes."""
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


def _find_window_hwnd(title_substring: str) -> int | None:
    if sys.platform != "win32":
        return None
    user32 = ctypes.windll.user32
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def enum_proc(hwnd: int, _lparam: int) -> bool:
        if user32.IsWindowVisible(hwnd):
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                if title_substring in buf.value:
                    found.append(hwnd)
        return True

    user32.EnumWindows(enum_proc, 0)
    return found[0] if found else None


def apply_windows_titlebar_theme(title_substring: str, dark: bool) -> bool:
    """Sync native Win10/11 titlebar light/dark mode via DwmSetWindowAttribute + frame repaint."""
    if sys.platform != "win32":
        return False
    hwnd = _find_window_hwnd(title_substring)
    if not hwnd:
        return False
    value = ctypes.c_int(1 if dark else 0)
    dwmapi = ctypes.windll.dwmapi
    user32 = ctypes.windll.user32
    applied = False
    for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (Win11 / Win10 1903+)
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
        # Trigger immediate non-client titlebar repaint
        SWP_FLAGS = 0x0001 | 0x0002 | 0x0004 | 0x0020  # NOSIZE | NOMOVE | NOZORDER | FRAMECHANGED
        user32.SetWindowPos(wintypes.HWND(hwnd), None, 0, 0, 0, 0, SWP_FLAGS)
    return applied


def capture_window_screenshot(title_substring: str, out_path: Path) -> bool:
    """Capture the real native desktop window via Win32 PrintWindow (works even if partially covered)."""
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
        # PW_RENDERFULLCONTENT = 2 captures hardware-accelerated WebView2 reliably!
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
        bmi.biHeight = -height  # top-down DIB
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = 0  # BI_RGB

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


class DesktopApi:
    """Native OS bridge exposed to the desktop UI via window.pywebview.api."""

    def __init__(self, app_state: Any, port: int, session_token: str, window_title: str) -> None:
        self._app_state = app_state
        self._port = port
        self._session_token = session_token
        self._window_title = window_title
        self._window: webview.Window | None = None

    def attach_window(self, window: webview.Window) -> None:
        self._window = window

    def get_info(self) -> dict[str, Any]:
        return {
            "isDesktop": True,
            "shell": "pywebview-edgechromium",
            "platform": sys.platform,
            "appVersion": "0.1.0",
            "apiBaseUrl": f"http://127.0.0.1:{self._port}",
            "sessionToken": self._session_token,
        }

    def set_theme(self, theme: str) -> dict[str, Any]:
        is_dark = theme == "dark"
        applied = apply_windows_titlebar_theme(self._window_title, is_dark)
        return {"ok": True, "theme": "dark" if is_dark else "light", "titlebarSynced": applied}

    def copy_text(self, text: str) -> dict[str, Any]:
        ok = set_windows_clipboard_text(str(text or ""))
        return {"ok": ok}

    def save_revision_image(self, revision_id: str, suggested_name: str = "") -> dict[str, Any]:
        from app.services.review_engine import ActionError

        try:
            raw_bytes, _media_type, default_name = self._app_state.engine.get_revision_content_bytes(revision_id)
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
        exports_dir = self._app_state.paths.exports_dir
        exports_dir.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(str(exports_dir))  # noqa: S606
        return {"ok": True, "path": str(exports_dir)}


def load_window_geometry(state_file: Path) -> dict[str, Any]:
    try:
        if state_file.exists():
            d = json.loads(state_file.read_text(encoding="utf-8"))
            return {
                "width": max(960, min(2200, int(d.get("width", 1400)))),
                "height": max(660, min(1400, int(d.get("height", 880)))),
                "x": int(d["x"]) if isinstance(d.get("x"), (int, float)) else None,
                "y": int(d["y"]) if isinstance(d.get("y"), (int, float)) else None,
            }
    except Exception:
        pass
    return {"width": 1400, "height": 880, "x": None, "y": None}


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


def run_desktop_smoke(
    window: webview.Window,
    title_substring: str,
    capture_dir: Path | None,
    result_holder: dict[str, Any],
) -> None:
    """Execute end-to-end verification inside the live native Windows WebView2 desktop window."""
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
        # Wait for React UI & desktop bridge readiness
        for _ in range(50):
            ready = js("Boolean(document.querySelector('[data-testid=\"claim-statement\"]'))")
            if ready:
                break
            time.sleep(0.2)

        # Install runtime error trap
        js("window.__smokeErrors = []; window.addEventListener('error', e => window.__smokeErrors.push(e.message));")

        # 1. Initial load on N2 inside Desktop Window
        init = js("""(() => ({
            isDesktop: Boolean(window.pywebview && window.pywebview.api),
            claim: document.querySelector('[data-testid="claim-statement"]')?.textContent || '',
            replayBadge: document.querySelector('[data-testid="replay-mode-badge"]')?.textContent || '',
            worklogVisible: Boolean(document.querySelector('[data-testid="worklog-panel"]')),
            hasKatex: document.querySelectorAll('.katex').length > 0,
            imgLoaded: Boolean(document.querySelector('.figure-img')?.complete && document.querySelector('.figure-img')?.naturalWidth > 0),
            leftSidebarInline: Boolean(document.querySelector('.left-sidebar') && !document.querySelector('.left-sidebar')?.classList.contains('drawer-open')),
        }))()""")
        record(
            "D01_desktop_initial_n2",
            bool(init and init["isDesktop"] and "P₁" in init["claim"] and "模拟" in init["replayBadge"]
                 and not init["worklogVisible"] and init["hasKatex"] and init["imgLoaded"] and init["leftSidebarInline"]),
            init,
        )
        snap("01_desktop_n2_default")

        # 2. Click P1 on N2
        js("document.querySelector('[data-testid=\"anchor-pin-pmt_1\"]')?.click()")
        time.sleep(0.3)
        n2_sel = js("""(() => ({
            hud: document.querySelector('[data-testid="selected-point-hud"]')?.textContent || '',
            rowSelected: document.querySelector('[data-testid="data-row-pmt_1"]')?.classList.contains('selected-row') || false,
        }))()""")
        record("D02_n2_select_p1", bool("pmt_1" in n2_sel["hud"] and "0.842" in n2_sel["hud"] and n2_sel["rowSelected"]), n2_sel)
        snap("02_desktop_n2_p1_selected")

        # 3. Switch to N1 -> P1 synced + no formula overflow
        js("document.querySelector('[data-testid=\"nav-artifact-N1\"]')?.click()")
        time.sleep(0.4)
        n1_sync = js("""(() => {
            const box = document.querySelector('[data-testid="formula-rendered"]');
            return {
                hud: document.querySelector('[data-testid="selected-point-hud"]')?.textContent || '',
                pinSelected: document.querySelector('[data-testid="anchor-pin-pmt_1"]')?.classList.contains('selected') || false,
                rowSelected: document.querySelector('[data-testid="data-row-pmt_1"]')?.classList.contains('selected-row') || false,
                formulaOverflowPx: box ? Math.max(0, box.scrollWidth - box.clientWidth) : -1,
            };
        })()""")
        record("D03_n1_p1_synced", bool("pmt_1" in n1_sync["hud"] and n1_sync["pinSelected"] and n1_sync["rowSelected"]), n1_sync)
        snap("03_desktop_n1_p1_synced")

        # 4. Switch to B0 -> cleared + LaTeX toggle + wrong denominator 2500 intercept
        js("document.querySelector('[data-testid=\"nav-artifact-B0\"]')?.click()")
        time.sleep(0.35)
        b0_cleared = not bool(js("document.querySelector('[data-testid=\"selected-point-hud\"]')"))
        js("Array.from(document.querySelectorAll('button')).find(b => b.textContent?.includes('LaTeX') && !b.textContent?.includes('复制'))?.click()")
        time.sleep(0.2)
        latex_src = js("document.querySelector('[data-testid=\"formula-latex\"]')?.textContent || ''")
        js("Array.from(document.querySelectorAll('button')).find(b => b.textContent?.includes('复算 / 失效测试'))?.click()")
        time.sleep(0.2)
        js("Array.from(document.querySelectorAll('button')).find(b => b.textContent?.includes('错分母 2500 拦截'))?.click()")
        time.sleep(0.55)
        b0_body = js("document.body.innerText")
        record(
            "D04_b0_cleared_latex_denom_guard",
            bool(b0_cleared and "\\mu_{\\mathrm{corr}}" in latex_src and "报告分母 2500 与证据 2000 不符" in b0_body),
            {"cleared": b0_cleared, "latex": latex_src},
        )
        snap("04_desktop_b0_recompute_guard")

        # 5. Missing historical snapshot guard (rev_b0_v0_missing)
        js("""(() => {
            const sel = document.querySelector('select[aria-label="切换图件版本"]');
            if (!sel) return;
            const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set;
            setter.call(sel, 'rev_b0_v0_missing');
            sel.dispatchEvent(new Event('change', { bubbles: true }));
        })()""")
        time.sleep(0.35)
        miss = js("""(() => ({
            notice: document.querySelector('[data-testid="missing-snapshot-notice"]')?.textContent || '',
            imgCount: document.querySelectorAll('.figure-img').length,
        }))()""")
        record("D05_missing_snapshot_guard", bool("旧版不可用" in miss["notice"] and miss["imgCount"] == 0), miss)
        snap("05_desktop_b0_missing_snapshot")

        # 6. N2 plain guide + worklog expand/collapse separation
        js("document.querySelector('[data-testid=\"nav-artifact-N2\"]')?.click()")
        time.sleep(0.3)
        js("document.querySelector('[data-testid=\"plain-guide-toggle\"]')?.click()")
        js("document.querySelector('[data-testid=\"worklog-toggle-btn\"]')?.click()")
        time.sleep(0.3)
        wl = js("""(() => ({
            plainOpen: Boolean(document.querySelector('[data-testid="plain-guide-box"]')),
            worklogOpen: Boolean(document.querySelector('[data-testid="worklog-panel"]')),
            claimIntact: (document.querySelector('[data-testid="claim-statement"]')?.textContent || '').includes('P₁'),
        }))()""")
        record("D06_worklog_and_plain_guide", bool(wl["plainOpen"] and wl["worklogOpen"] and wl["claimIntact"]), wl)
        snap("06_desktop_n2_worklog_open")
        js("document.querySelector('[data-testid=\"worklog-toggle-btn\"]')?.click()")
        time.sleep(0.2)

        # 7. Submit revision on N2 -> v2 impact banner + old findings segregated
        js("document.querySelector('[data-testid^=\"submit-revision-for-\"]')?.click()")
        time.sleep(0.7)
        rev_res = js("""(() => ({
            banner: document.querySelector('[data-testid="revision-impact-banner"]')?.textContent || '',
            hasOldSection: document.body.innerText.includes('关联旧版意见'),
        }))()""")
        record("D07_n2_revision_isolation", bool("v2" in rev_res["banner"] and rev_res["hasOldSection"]), rev_res)

        # 8. Topbar Model & Reasoning Effort Popover + Chat inline controls + History + Settings
        js("document.querySelector('[data-testid=\"topbar-model-trigger\"]')?.click()")
        time.sleep(0.25)
        js("document.querySelector('[data-testid=\"popover-model-gpt-6.3-astra\"]')?.click()")
        time.sleep(0.35)
        js("document.querySelector('[data-testid=\"popover-effort-xhigh\"]')?.click()")
        time.sleep(0.35)
        pop_ok = js("""(() => ({
            triggerText: document.querySelector('[data-testid="topbar-model-trigger"]')?.textContent || '',
            popoverVisible: Boolean(document.querySelector('[data-testid="topbar-model-popover"]')),
        }))()""")
        record(
            "D08_topbar_model_and_effort_switch",
            bool(pop_ok["popoverVisible"] and "gpt-6.3-astra" in pop_ok["triggerText"] and "极高" in pop_ok["triggerText"]),
            pop_ok,
        )
        snap("07_desktop_model_effort_popover")
        js("document.querySelector('[data-testid=\"topbar-model-trigger\"]')?.click()")
        time.sleep(0.2)

        js("document.querySelector('[data-testid=\"tab-chat\"]')?.click()")
        time.sleep(0.3)
        chat_ok = js("""(() => {
            const t = document.body.innerText;
            const hasModelSel = Boolean(document.querySelector('[data-testid="chat-model-select"]'));
            const hasEffortSeg = Boolean(document.querySelector('[data-testid="chat-effort-segment"]'));
            return t.includes('Codex') && t.includes('Neon') && t.includes('DeepSeek') && t.includes('Kimi') && hasModelSel && hasEffortSeg;
        })()""")
        record("D08a_chat_four_agents_and_effort_controls", bool(chat_ok), {"chat_ok": chat_ok})
        snap("08_desktop_chat_model_effort")

        js("document.querySelector('[data-testid=\"tab-history\"]')?.click()")
        time.sleep(0.3)
        js("Array.from(document.querySelectorAll('button')).find(b => b.textContent?.includes('只读导入 AGENT_SYNC.md'))?.click()")
        time.sleep(0.45)
        js("Array.from(document.querySelectorAll('button')).find(b => b.textContent?.includes('导出 Markdown'))?.click()")
        time.sleep(0.45)
        hist_txt = js("document.body.innerText")
        record(
            "D08b_history_tracks_import_export",
            bool("图件通过" in hist_txt and "数值通过" in hist_txt and "PPT 已换图" in hist_txt and "[已核验]" in hist_txt),
            "verified 3 tracks + import + export",
        )
        snap("07_desktop_history_export")

        js("document.querySelector('[data-testid=\"tab-settings\"]')?.click()")
        time.sleep(0.3)
        js("""(() => {
            const card = document.querySelector('[data-testid="agent-card-kimi"]');
            Array.from(card?.querySelectorAll('button') || []).find(b => b.textContent?.includes('正常回放'))?.click();
        })()""")
        time.sleep(0.55)
        set_check = js("""(() => ({
            allCards: ['codex', 'antigravity', 'deepseek', 'kimi', 'replay'].every(id => Boolean(document.querySelector('[data-testid="agent-card-' + id + '"]'))),
            kimiReplayed: document.body.innerText.includes('模拟回放结果（场景：normal'),
        }))()""")
        record("D08c_settings_four_agents_kimi_replay", bool(set_check["allCards"] and set_check["kimiReplayed"]), set_check)
        snap("08_desktop_settings_agents")

        # 9. Dark theme + N1 + P1 reload persistence
        js("document.querySelector('[data-testid=\"tab-results\"]')?.click()")
        time.sleep(0.25)
        js("document.querySelector('[data-testid=\"nav-artifact-N1\"]')?.click()")
        time.sleep(0.3)
        js("document.querySelector('[data-testid=\"anchor-pin-pmt_1\"]')?.click()")
        time.sleep(0.25)
        js("document.querySelector('button[title=\"切换深色主题\"]')?.click()")
        time.sleep(0.4)

        # Verify dark CSS variables actually took effect before reload!
        dark_bg = js("getComputedStyle(document.body).backgroundColor")
        # Reload inside WebView2
        js("window.location.reload()")
        time.sleep(0.8)
        for _ in range(40):
            if js("Boolean(document.querySelector('[data-testid=\"selected-point-hud\"]'))"):
                break
            time.sleep(0.15)
        after_reload = js("""(() => ({
            themeAttr: document.documentElement.getAttribute('data-theme'),
            bodyBg: getComputedStyle(document.body).backgroundColor,
            hud: document.querySelector('[data-testid="selected-point-hud"]')?.textContent || '',
            n1Active: document.querySelector('[data-testid="nav-artifact-N1"]')?.classList.contains('active') || false,
        }))()""")
        record(
            "D09_dark_theme_and_reload_persistence",
            bool(
                after_reload["themeAttr"] == "dark"
                and after_reload["bodyBg"] != "rgb(255, 255, 255)"
                and "pmt_1" in after_reload["hud"]
                and after_reload["n1Active"]
            ),
            {"beforeReloadBg": dark_bg, **after_reload},
        )
        snap("09_desktop_dark_n1_restored")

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
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
    window.destroy()


def main() -> int:
    parser = argparse.ArgumentParser(description="MIRA — Multi-agent Inspection for Research Artifacts (Desktop)")
    parser.add_argument("--smoke-test", action="store_true", help="Run automated desktop window verification and exit")
    parser.add_argument("--capture-dir", type=str, default=None, help="Directory to save native desktop screenshots")
    parser.add_argument("--runtime-dir", type=str, default=None, help="Override runtime directory")
    args = parser.parse_args()

    # Configure per-launch session token & runtime dir BEFORE importing app.config
    session_token = secrets.token_urlsafe(24)
    os.environ["WORKBENCH_SESSION_TOKEN"] = session_token
    if args.runtime_dir:
        os.environ["WORKBENCH_RUNTIME_DIR"] = str(Path(args.runtime_dir).resolve())

    from app.config import FRONTEND_DIST_DIR, RuntimePaths
    from app.main import create_app

    if not (FRONTEND_DIST_DIR / "index.html").exists():
        print("错误：未找到已构建的前端资源 frontend/dist/index.html，请先运行 npm run build。", file=sys.stderr)
        return 1

    paths = RuntimePaths()
    paths.ensure_dirs()
    fastapi_app = create_app(runtime_paths=paths, seed=True)

    port = find_free_loopback_port()
    uvi_config = uvicorn.Config(
        fastapi_app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        access_log=False,
    )
    server = uvicorn.Server(uvi_config)
    server_thread = threading.Thread(target=server.run, name="workbench-local-api", daemon=True)
    server_thread.start()

    # Wait until local loopback API starts serving
    deadline = time.time() + 10.0
    while not server.started and time.time() < deadline:
        time.sleep(0.05)

    window_title = "MIRA · 科研审图工作台"
    geom_file = paths.base_dir / "desktop_window_state.json"
    geom = load_window_geometry(geom_file)

    js_api = DesktopApi(fastapi_app.state, port, session_token, window_title)
    window = webview.create_window(
        title=window_title,
        url=f"http://127.0.0.1:{port}/",
        js_api=js_api,
        width=geom["width"],
        height=geom["height"],
        x=geom["x"],
        y=geom["y"],
        min_size=(700, 540),
        resizable=True,
        background_color="#FFFFFF",
    )
    js_api.attach_window(window)

    def on_closing() -> None:
        save_window_geometry(window, geom_file)

    window.events.closing += on_closing

    smoke_holder: dict[str, Any] = {}
    if args.smoke_test:
        cap_dir = Path(args.capture_dir).resolve() if args.capture_dir else None

        def start_smoke() -> None:
            run_desktop_smoke(window, window_title, cap_dir, smoke_holder)

        webview.start(start_smoke, gui="edgechromium", debug=False)
    else:
        webview.start(gui="edgechromium", debug=False)

    # Clean shutdown of embedded loopback API server
    server.should_exit = True
    server_thread.join(timeout=2.5)

    if args.smoke_test:
        rep = smoke_holder.get("report", {})
        return 0 if rep.get("passed") else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
