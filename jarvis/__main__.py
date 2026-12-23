"""Jarvis's entry point: starts the server, then opens Jarvis as its own window if possible,
falling back to the browser, so one double-click gives the feel of an installed app.
"""
import os
import socket
import sys
import threading
import time
import webbrowser

import httpx
import uvicorn

from .config import _env


def _flag(name: str) -> bool:
    """True if the environment variable is set to any non-empty value, e.g. JARVIS_NO_BROWSER=1."""
    return bool(_env(name))


def _free_port(host: str, port: int) -> int:
    """If the saved port is taken (an old Jarvis still shutting down, or another app), find a nearby free one."""
    for p in range(port, port + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.2)
            if s.connect_ex((host if host != "0.0.0.0" else "127.0.0.1", p)) != 0:
                return p
    return port


def wait_ready(url: str, timeout: float = 20.0, sleep: float = 0.2) -> bool:
    """Polls the server's health check instead of guessing a fixed delay, which is slow on some
    computers and too fast on others."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if httpx.get(url, timeout=1.5).status_code < 500:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(sleep)
    return False


def open_window(url: str, title: str = "Jarvis") -> bool:
    """True if a native window was shown and the person has now closed it (so the caller should
    shut everything down); False if no window toolkit is available here, so the caller should
    fall back to opening a browser tab instead."""
    try:
        import webview
    except ImportError:
        return False
    try:
        webview.create_window(title, url, width=1180, height=800, min_size=(720, 540))
        webview.start()
        return True
    except Exception:  # noqa: BLE001 - any native-window failure (missing GTK/WebKit, no display) falls back to the browser
        return False


def launch_ui(url: str) -> None:
    """Decides, once the server answers, how to show Jarvis to the person."""
    if not wait_ready(url):
        print(f"Jarvis's own window could not reach the server at {url}. It may still be starting: open that address yourself.", file=sys.stderr)
        return
    if _flag("JARVIS_NO_WINDOW") or not open_window(url):
        webbrowser.open(url)


def main() -> None:
    host, port = _env("JARVIS_HOST", "127.0.0.1"), int(_env("JARVIS_PORT", "8100"))
    local = host in ("127.0.0.1", "localhost")
    if local:
        port = _free_port(host, port)
    config = uvicorn.Config("jarvis.app:app", host=host, port=port, log_level="info")
    server = uvicorn.Server(config)
    if local and not _flag("JARVIS_NO_BROWSER"):
        threading.Thread(target=launch_ui, args=(f"http://127.0.0.1:{port}",), daemon=True).start()
    server.run()   # the main thread stays on the server, so Ctrl-C and Docker's stop signal work normally


if __name__ == "__main__":
    main()
