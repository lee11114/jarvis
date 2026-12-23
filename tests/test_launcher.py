import os, sys
from types import SimpleNamespace as NS
import pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))


def test_wait_ready_succeeds_once_the_server_answers(monkeypatch):
    from jarvis import __main__ as m
    calls = {"n": 0}
    def get(url, timeout=None):
        calls["n"] += 1
        if calls["n"] < 3:
            raise m.httpx.ConnectError("not up yet")
        return NS(status_code=200)
    monkeypatch.setattr(m.httpx, "get", get)
    assert m.wait_ready("http://x", timeout=5, sleep=0.01) is True and calls["n"] == 3


def test_wait_ready_gives_up_after_the_timeout(monkeypatch):
    from jarvis import __main__ as m
    monkeypatch.setattr(m.httpx, "get", lambda *a, **k: (_ for _ in ()).throw(m.httpx.ConnectError("down")))
    assert m.wait_ready("http://x", timeout=0.1, sleep=0.02) is False


def test_open_window_falls_back_cleanly_without_pywebview(monkeypatch):
    from jarvis import __main__ as m
    import builtins
    real_import = builtins.__import__
    def no_webview(name, *a, **k):
        if name == "webview":
            raise ImportError("no module named webview")
        return real_import(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", no_webview)
    assert m.open_window("http://x") is False


def test_open_window_falls_back_when_the_toolkit_cannot_start(monkeypatch):
    from jarvis import __main__ as m
    fake = NS(create_window=lambda *a, **k: None, start=lambda: (_ for _ in ()).throw(RuntimeError("no GTK or Qt")))
    monkeypatch.setitem(sys.modules, "webview", fake)
    assert m.open_window("http://x") is False
    del sys.modules["webview"]


def test_open_window_reports_success_when_it_actually_shows_a_window(monkeypatch):
    from jarvis import __main__ as m
    seen = {}
    fake = NS(create_window=lambda title, url, **k: seen.update(title=title, url=url, **k), start=lambda: None)
    monkeypatch.setitem(sys.modules, "webview", fake)
    assert m.open_window("http://x", title="Jarvis") is True
    assert seen["title"] == "Jarvis" and seen["url"] == "http://x" and seen["width"] == 1180
    del sys.modules["webview"]


def test_launch_ui_opens_the_browser_when_no_window_is_available(monkeypatch):
    from jarvis import __main__ as m
    monkeypatch.setattr(m, "wait_ready", lambda url, **k: True)
    monkeypatch.setattr(m, "open_window", lambda url, **k: False)
    opened = []
    monkeypatch.setattr(m.webbrowser, "open", lambda url: opened.append(url))
    m.launch_ui("http://127.0.0.1:8100")
    assert opened == ["http://127.0.0.1:8100"]


def test_launch_ui_skips_the_browser_once_a_window_was_shown(monkeypatch):
    from jarvis import __main__ as m
    monkeypatch.setattr(m, "wait_ready", lambda url, **k: True)
    monkeypatch.setattr(m, "open_window", lambda url, **k: True)
    opened = []
    monkeypatch.setattr(m.webbrowser, "open", lambda url: opened.append(url))
    m.launch_ui("http://127.0.0.1:8100")
    assert opened == []


def test_launch_ui_does_nothing_destructive_if_the_server_never_came_up(monkeypatch, capsys):
    from jarvis import __main__ as m
    monkeypatch.setattr(m, "wait_ready", lambda url, **k: False)
    called = []
    monkeypatch.setattr(m, "open_window", lambda *a, **k: called.append(1) or True)
    monkeypatch.setattr(m.webbrowser, "open", lambda url: called.append(1))
    m.launch_ui("http://127.0.0.1:8100")
    assert called == [] and "could not reach the server" in capsys.readouterr().err


def test_jarvis_no_window_env_forces_the_browser(monkeypatch):
    from jarvis import __main__ as m
    monkeypatch.setenv("JARVIS_NO_WINDOW", "1")
    monkeypatch.setattr(m, "wait_ready", lambda url, **k: True)
    monkeypatch.setattr(m, "open_window", lambda *a, **k: pytest.fail("open_window should not be tried when JARVIS_NO_WINDOW is set"))
    opened = []
    monkeypatch.setattr(m.webbrowser, "open", lambda url: opened.append(url))
    m.launch_ui("http://127.0.0.1:8100")
    assert opened == ["http://127.0.0.1:8100"]


def test_free_port_picks_around_a_busy_one(monkeypatch):
    import socket
    from jarvis import __main__ as m
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0)); s.listen(1); busy = s.getsockname()[1]
    try:
        assert m._free_port("127.0.0.1", busy) != busy
    finally:
        s.close()


def test_main_starts_the_server_and_tries_the_ui_only_for_a_local_host(monkeypatch):
    from jarvis import __main__ as m
    monkeypatch.setenv("JARVIS_HOST", "0.0.0.0"); monkeypatch.setenv("JARVIS_PORT", "8101")
    started = {}
    class FakeServer:
        def __init__(self, cfg): started["cfg"] = cfg
        def run(self): started["ran"] = True
    monkeypatch.setattr(m.uvicorn, "Config", lambda *a, **k: NS(**k))
    monkeypatch.setattr(m.uvicorn, "Server", FakeServer)
    threads = []
    class FakeThread:
        def __init__(self, target, args=(), daemon=None): threads.append((target, args))
        def start(self): pytest.fail("a non-local host should never try to open a window or browser")
    monkeypatch.setattr(m.threading, "Thread", FakeThread)
    m.main()
    assert started.get("ran") and threads == []
