"""
Titan(0) Cross-Platform Native Desktop Launcher
Runs on Windows (Edge WebView2 + WSL2 Debian backend) and native Linux
(QtWebEngine / WebKitGTK + local Python backend), applying TitanNull.png to
the main window and all torn-out panel windows.
"""

from pathlib import Path
import ctypes
import importlib.util
import os
import platform
import subprocess
import sys
import time
import urllib.request

try:
    import webview
except ImportError:
    print("Missing 'pywebview'. Install via: pip install pywebview (or pywebview[qt] on Linux)")
    sys.exit(1)

STUDIO_URL = os.getenv("TITAN_URL", "http://127.0.0.1:8420")
PROJECT_ROOT = Path(__file__).resolve().parent.parent
ICON_PATH = PROJECT_ROOT / "TitanNull.png"
WSL_PROJECT_PATH = os.getenv("TITAN_WSL_PATH", "/mnt/d/project/TitanNull")
IS_WINDOWS = platform.system() == "Windows"

_MAIN_WINDOW = None
_PANEL_WINDOWS: dict[str, webview.Window] = {}


def _set_windows_app_id() -> None:
    """Separate Titan(0) taskbar grouping from generic python.exe processes."""
    if not IS_WINDOWS:
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("DeadProxy.TitanNull.Studio")
    except Exception:
        pass


def _apply_win_icon(win) -> None:
    """Apply TitanNull.png onto a Windows WinForms pywebview window handle."""
    if not IS_WINDOWS or not ICON_PATH.is_file():
        return
    try:
        import clr

        clr.AddReference("System")
        clr.AddReference("System.Drawing")
        from System import Action
        from System.Drawing import Bitmap, Icon

        form = getattr(win, "native", None)
        if form is None:
            return

        def _set_icon() -> None:
            orig = Bitmap(str(ICON_PATH))
            scaled = Bitmap(orig, 64, 64)
            hicon = scaled.GetHicon()
            form.Icon = Icon.FromHandle(hicon)
            scaled.Dispose()
            orig.Dispose()

        if form.InvokeRequired:
            form.BeginInvoke(Action(_set_icon))
        else:
            _set_icon()
    except Exception:
        pass


def _server_alive() -> bool:
    try:
        with urllib.request.urlopen(f"{STUDIO_URL}/api/health", timeout=1.0) as resp:
            return resp.status == 200
    except Exception:
        return False


def _start_backend() -> tuple[subprocess.Popen | None, bool]:
    if _server_alive():
        return None, False

    if IS_WINDOWS:
        print("[Titan(0)] Starting WSL Debian backend...")
        cmd = [
            "wsl.exe",
            "-d",
            "Debian",
            "--",
            "bash",
            "-lc",
            f"cd {WSL_PROJECT_PATH} && [ -x bin/titannull-core ] || make core && .venv/bin/python -m engine.server",
        ]
        proc = subprocess.Popen(cmd, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    else:
        print("[Titan(0)] Starting native Linux backend...")
        core_bin = PROJECT_ROOT / "bin" / "titannull-core"
        if not core_bin.exists():
            subprocess.run(["make", "core"], cwd=str(PROJECT_ROOT), check=False)

        venv_py = PROJECT_ROOT / ".venv" / "bin" / "python"
        py_exec = str(venv_py) if venv_py.exists() else sys.executable
        proc = subprocess.Popen([py_exec, "-m", "engine.server"], cwd=str(PROJECT_ROOT))

    for _ in range(40):
        if _server_alive():
            return proc, True
        if proc.poll() is not None:
            break
        time.sleep(0.25)

    print("[Titan(0)] Warning: Backend did not respond in time. Opening window anyway.")
    return proc, True


def _stop_backend(proc: subprocess.Popen | None, started_by_us: bool) -> None:
    if not started_by_us:
        return
    if IS_WINDOWS:
        subprocess.run(
            ["wsl.exe", "-d", "Debian", "--", "pkill", "-f", "engine.server"],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
    if proc is not None and proc.poll() is None:
        proc.terminate()


def _pick_gui_backend() -> str | None:
    override = os.getenv("TITAN_GUI")
    if override:
        return override
    if IS_WINDOWS:
        return "edgechromium"
    if platform.system() == "Linux":
        for mod in ("PySide6", "PyQt6", "PyQt5"):
            if importlib.util.find_spec(mod) is not None:
                return "qt"
        return "gtk"
    return None


def _on_child_closed(panel_id: str) -> None:
    _PANEL_WINDOWS.pop(panel_id, None)
    if _MAIN_WINDOW is not None:
        try:
            _MAIN_WINDOW.evaluate_js(
                f"window.dispatchEvent(new CustomEvent('titan:child-closed', {{detail: '{panel_id}'}}));"
            )
        except Exception:
            pass


class DesktopBridge:
    """Stateless JS-to-Native window bridge exposed as window.pywebview.api."""

    def is_native_app(self) -> bool:
        return True

    def open_panel_window(
        self,
        panel_id: str,
        title: str,
        rel_url: str,
        x: int,
        y: int,
        w: int,
        h: int,
    ) -> bool:
        full_url = f"{STUDIO_URL}{rel_url}"
        existing = _PANEL_WINDOWS.get(panel_id)
        if existing is not None:
            try:
                existing.resize(max(240, int(w)), max(180, int(h)))
                try:
                    existing.move(int(x), int(y))
                except Exception:
                    pass
                existing.show()
                return True
            except Exception:
                _PANEL_WINDOWS.pop(panel_id, None)

        win = webview.create_window(
            title,
            full_url,
            x=int(x),
            y=int(y),
            width=max(240, int(w)),
            height=max(180, int(h)),
            background_color="#14161b",
            js_api=self,
        )
        win.events.shown += lambda *_, target=win: _apply_win_icon(target)
        win.events.closed += lambda pid=panel_id: _on_child_closed(pid)
        _PANEL_WINDOWS[panel_id] = win
        return True

    def hide_panel_window(self, panel_id: str) -> bool:
        win = _PANEL_WINDOWS.get(panel_id)
        if win is not None:
            win.hide()
            return True
        return False

    def show_panel_window(self, panel_id: str, x: int, y: int, w: int, h: int) -> bool:
        win = _PANEL_WINDOWS.get(panel_id)
        if win is not None:
            win.resize(max(240, int(w)), max(180, int(h)))
            try:
                win.move(int(x), int(y))
            except Exception:
                pass
            win.show()
            return True
        return False

    def close_panel_window(self, panel_id: str) -> bool:
        win = _PANEL_WINDOWS.pop(panel_id, None)
        if win is not None:
            win.destroy()
            return True
        return False


def main() -> None:
    global _MAIN_WINDOW
    _set_windows_app_id()
    backend_proc, started_by_us = _start_backend()
    bridge = DesktopBridge()

    _MAIN_WINDOW = webview.create_window(
        "Titan(0)",
        STUDIO_URL,
        width=1440,
        height=880,
        min_size=(820, 520),
        background_color="#14161b",
        js_api=bridge,
    )
    _MAIN_WINDOW.events.shown += lambda *_: _apply_win_icon(_MAIN_WINDOW)

    start_kwargs = {"gui": _pick_gui_backend(), "debug": False}
    if not IS_WINDOWS and ICON_PATH.is_file():
        start_kwargs["icon"] = str(ICON_PATH)

    try:
        webview.start(**start_kwargs)
    finally:
        for win in list(_PANEL_WINDOWS.values()):
            try:
                win.destroy()
            except Exception:
                pass
        _stop_backend(backend_proc, started_by_us)


if __name__ == "__main__":
    main()