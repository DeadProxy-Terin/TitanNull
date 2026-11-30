"""
Titan(0) Cross-Platform Native Desktop Launcher
PyInstaller-compatible desktop shell for Windows (Edge WebView2 + WSL2 Debian)
and native Linux (QtWebEngine / WebKitGTK), with automatic path discovery and
bundled TitanNull.png window/taskbar icons.
"""

from pathlib import Path
import ctypes
import importlib.util
import os
import platform
import shlex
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
IS_WINDOWS = platform.system() == "Windows"

_MAIN_WINDOW = None
_PANEL_WINDOWS: dict[str, webview.Window] = {}


def _resolve_project_root() -> Path:
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        for candidate in (exe_dir, exe_dir.parent, Path.cwd()):
            if (candidate / "engine" / "server.py").is_file():
                return candidate
        return exe_dir
    return Path(__file__).resolve().parent.parent


def _resolve_resource(filename: str, project_root: Path) -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        bundled = Path(sys._MEIPASS) / filename
        if bundled.exists():
            return bundled
    return project_root / filename


PROJECT_ROOT = _resolve_project_root()
ICON_PATH = _resolve_resource("TitanNull.png", PROJECT_ROOT)


def _win_to_wsl_path(win_path: Path) -> str | None:
    drive = win_path.drive.rstrip(":").lower()
    if len(drive) != 1 or not drive.isalpha():
        return None
    posix_tail = win_path.as_posix().split(":", 1)[1]
    return f"/mnt/{drive}{posix_tail}"


def _build_wsl_command() -> list[str]:
    candidates: list[str] = []
    env_override = os.getenv("TITAN_WSL_PATH", "").strip()
    if env_override:
        candidates.append(env_override)

    exe_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else PROJECT_ROOT
    for p in (PROJECT_ROOT, exe_dir, exe_dir.parent, Path.cwd()):
        if (p / "engine" / "server.py").is_file():
            mnt = _win_to_wsl_path(p)
            if mnt and mnt not in candidates:
                candidates.append(mnt)

    for fallback in ("$HOME/TitanNull", "/mnt/d/project/TitanNull"):
        if fallback not in candidates:
            candidates.append(fallback)

    quoted_dirs = " ".join(
        f'"{d}"' if d.startswith("$") else shlex.quote(d) for d in candidates
    )
    bash_script = (
        f"for d in {quoted_dirs}; do "
        'if [ -f "$d/engine/server.py" ]; then '
        'cd "$d"; '
        '[ -x bin/titannull-core ] || make core; '
        'if [ -x .venv/bin/python ]; then exec .venv/bin/python -m engine.server; '
        "else exec python3 -m engine.server; fi; "
        "fi; done; exit 1"
    )
    return ["wsl.exe", "-d", os.getenv("TITAN_WSL_DISTRO", "Debian"), "--", "bash", "-lc", bash_script]


def _set_windows_app_id() -> None:
    if not IS_WINDOWS:
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("DeadProxy.TitanNull.Studio")
    except Exception:
        pass


def _apply_win_icon(win) -> None:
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


def _start_backend() -> tuple[subprocess.Popen | None, bool, bool]:
    if _server_alive():
        return None, False, True

    if IS_WINDOWS:
        cmd = _build_wsl_command()
        proc = subprocess.Popen(cmd, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    else:
        core_bin = PROJECT_ROOT / "bin" / "titannull-core"
        if not core_bin.exists() and (PROJECT_ROOT / "Makefile").is_file():
            subprocess.run(["make", "core"], cwd=str(PROJECT_ROOT), check=False)

        venv_py = PROJECT_ROOT / ".venv" / "bin" / "python"
        py_exec = str(venv_py) if venv_py.exists() else sys.executable
        proc = subprocess.Popen([py_exec, "-m", "engine.server"], cwd=str(PROJECT_ROOT))

    for _ in range(40):
        if _server_alive():
            return proc, True, True
        if proc.poll() is not None:
            break
        time.sleep(0.25)

    return proc, True, False


def _stop_backend(proc: subprocess.Popen | None, started_by_us: bool) -> None:
    if not started_by_us:
        return
    if IS_WINDOWS:
        subprocess.run(
            ["wsl.exe", "-d", os.getenv("TITAN_WSL_DISTRO", "Debian"), "--", "pkill", "-f", "engine.server"],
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


OFFLINE_HTML = f"""<!DOCTYPE html>
<html><body style="margin:0;background:#14161b;color:#d8dee9;font-family:monospace;display:flex;align-items:center;justify-content:center;height:100vh;">
  <div style="max-width:520px;padding:24px;background:#1b1e24;border:1px solid #373d4b;border-radius:4px;">
    <h2 style="margin-top:0;color:#5b8ec9;">Titan(0) Backend Offline</h2>
    <p style="color:#929cad;line-height:1.5;">Could not connect to <code>{STUDIO_URL}</code>.</p>
    <p style="color:#929cad;line-height:1.5;">Ensure your WSL Debian (or Linux) environment has TitanNull built (<code>make core &amp;&amp; make vendor</code>) or start <code>make run</code> manually, then click Retry.</p>
    <button onclick="window.location.href='{STUDIO_URL}'" style="padding:7px 14px;background:#2b4464;color:#e6edf7;border:1px solid #466c9c;border-radius:3px;cursor:pointer;">Retry Connection</button>
  </div>
</body></html>"""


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
    backend_proc, started_by_us, is_ready = _start_backend()
    bridge = DesktopBridge()

    window_kwargs = {
        "width": 1440,
        "height": 880,
        "min_size": (820, 520),
        "background_color": "#14161b",
        "js_api": bridge,
    }
    if is_ready:
        _MAIN_WINDOW = webview.create_window("Titan(0)", url=STUDIO_URL, **window_kwargs)
    else:
        _MAIN_WINDOW = webview.create_window("Titan(0)", html=OFFLINE_HTML, **window_kwargs)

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
