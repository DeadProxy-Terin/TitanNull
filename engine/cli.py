"""
Titan(0) Command-Line Entrypoint (`titan`)
Launches the native desktop window (with automatic local server management),
headless web server mode (--web), browser mode (--browser), or diagnostics (--check).
"""

from pathlib import Path
import argparse
import importlib.util
import os
import platform
import shutil
import subprocess
import sys
import time
import urllib.request
import webbrowser

VERSION = "0.2.0"


def _server_alive(url: str) -> bool:
    try:
        with urllib.request.urlopen(f"{url}/api/health", timeout=1.0) as resp:
            return resp.status == 200
    except Exception:
        return False


def _run_diagnostics() -> int:
    from engine.config import settings

    checks = [
        ("titannull-core", settings.core_binary.is_file()),
        ("web_dir", (settings.web_dir / "index.html").is_file()),
        ("pywebview", importlib.util.find_spec("webview") is not None),
        ("PySide6 / Qt", importlib.util.find_spec("PySide6") is not None),
        ("nmap", shutil.which("nmap") is not None),
        ("ffmpeg", shutil.which("ffmpeg") is not None),
        ("clang++", shutil.which("clang++") is not None),
    ]

    print(f"TitanNull (Titan(0)) v{VERSION}")
    print(f"  share_dir   : {settings.share_dir}")
    print(f"  core_binary : {settings.core_binary}")
    print(f"  bus_dir     : {settings.bus_dir}")
    print(f"  custom_dir  : {settings.user_custom_plugins_dir}")
    print("\nDependencies:")
    for label, ok in checks:
        mark = "OK  " if ok else "MISS"
        print(f"  [{mark}] {label}")
    return 0


def _launch_headless(host: str, port: int) -> int:
    import uvicorn

    print(f"[Titan(0)] Serving headless on http://{host}:{port}")
    uvicorn.run("engine.server:app", host=host, port=port, reload=False, log_level="info")
    return 0


def _launch_desktop(host: str, port: int, open_browser_only: bool) -> int:
    url = f"http://{host}:{port}"
    has_display = bool(os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY") or platform.system() == "Windows")
    has_webview = importlib.util.find_spec("webview") is not None

    if not open_browser_only and (not has_display or not has_webview):
        if not has_display:
            print("[Titan(0)] No graphical display detected; switching to --web mode.")
        elif not has_webview:
            print("[Titan(0)] pywebview not installed; opening in browser/headless mode.")
            open_browser_only = True

    if not open_browser_only and has_display and has_webview:
        # Delegate cleanly to launcher/titan_desktop.py or inline desktop window
        os.environ["TITAN_URL"] = url
        server_proc = None
        if not _server_alive(url):
            server_proc = subprocess.Popen(
                [sys.executable, "-m", "engine.server"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            for _ in range(40):
                if _server_alive(url):
                    break
                time.sleep(0.2)

        try:
            from engine.config import settings
            import webview

            panel_windows: dict[str, webview.Window] = {}
            main_win_ref: list[webview.Window] = []

            class Bridge:
                def is_native_app(self) -> bool:
                    return True

                def open_panel_window(self, panel_id: str, title: str, rel_url: str, x: int, y: int, w: int, h: int) -> bool:
                    existing = panel_windows.get(panel_id)
                    if existing is not None:
                        try:
                            existing.resize(max(240, int(w)), max(180, int(h)))
                            existing.show()
                            return True
                        except Exception:
                            panel_windows.pop(panel_id, None)

                    win = webview.create_window(
                        title,
                        f"{url}{rel_url}",
                        x=int(x),
                        y=int(y),
                        width=max(240, int(w)),
                        height=max(180, int(h)),
                        background_color="#14161b",
                        js_api=self,
                    )
                    win.events.closed += lambda pid=panel_id: _notify_closed(pid)
                    panel_windows[panel_id] = win
                    return True

                def hide_panel_window(self, panel_id: str) -> bool:
                    win = panel_windows.get(panel_id)
                    if win is not None:
                        win.hide()
                        return True
                    return False

                def show_panel_window(self, panel_id: str, x: int, y: int, w: int, h: int) -> bool:
                    win = panel_windows.get(panel_id)
                    if win is not None:
                        win.resize(max(240, int(w)), max(180, int(h)))
                        win.show()
                        return True
                    return False

                def close_panel_window(self, panel_id: str) -> bool:
                    win = panel_windows.pop(panel_id, None)
                    if win is not None:
                        win.destroy()
                        return True
                    return False

            def _notify_closed(pid: str) -> None:
                panel_windows.pop(pid, None)
                if main_win_ref:
                    try:
                        main_win_ref[0].evaluate_js(
                            f"window.dispatchEvent(new CustomEvent('titan:child-closed', {{detail: '{pid}'}}));"
                        )
                    except Exception:
                        pass

            gui = os.getenv("TITAN_GUI")
            if not gui and platform.system() == "Linux":
                gui = "qt" if any(importlib.util.find_spec(m) for m in ("PySide6", "PyQt6", "PyQt5")) else "gtk"

            bridge = Bridge()
            main_win = webview.create_window(
                "Titan(0)",
                url,
                width=1440,
                height=880,
                min_size=(820, 520),
                background_color="#14161b",
                js_api=bridge,
            )
            main_win_ref.append(main_win)

            start_kwargs = {"gui": gui, "debug": False}
            if settings.icon_file.is_file() and platform.system() == "Linux":
                start_kwargs["icon"] = str(settings.icon_file)

            webview.start(**start_kwargs)
        finally:
            if server_proc is not None and server_proc.poll() is None:
                server_proc.terminate()
                try:
                    server_proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    server_proc.kill()
        return 0

    # Browser mode fallback
    proc = subprocess.Popen([sys.executable, "-m", "engine.server"])
    for _ in range(30):
        if _server_alive(url):
            break
        time.sleep(0.2)
    if has_display:
        webbrowser.open(url)
    try:
        return proc.wait()
    except KeyboardInterrupt:
        proc.terminate()
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="titan", description="TitanNull (Titan(0)) Modular Studio")
    parser.add_argument("--web", "--headless", action="store_true", help="Run headless HTTP/WebSocket server only")
    parser.add_argument("--browser", action="store_true", help="Start server and open in default browser")
    parser.add_argument("--host", default=os.getenv("TITAN_HOST", "127.0.0.1"), help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=int(os.getenv("TITAN_PORT", "8420")), help="HTTP/WS port (default: 8420)")
    parser.add_argument("--check", action="store_true", help="Inspect toolchain, dependencies, and XDG paths")
    parser.add_argument("--version", action="version", version=f"TitanNull (Titan(0)) {VERSION}")

    args = parser.parse_args()
    os.environ["TITAN_HOST"] = args.host
    os.environ["TITAN_PORT"] = str(args.port)

    if args.check:
        return _run_diagnostics()
    if args.web:
        return _launch_headless(args.host, args.port)
    return _launch_desktop(args.host, args.port, open_browser_only=args.browser)


if __name__ == "__main__":
    raise SystemExit(main())