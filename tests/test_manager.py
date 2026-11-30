import os, sys, time, urllib.request
sys.path.insert(0, "..")
import manager
from app import app


def test_display_available_no_display(monkeypatch):
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    if sys.platform not in ("win32", "darwin"):
        assert manager.display_available() is False


def test_child_env_drops_appimage_library_vars(monkeypatch):
    # Same leak as app.py: the manager runs inside the frozen AppImage, so
    # programs it opens (e.g. xdg-open, a /bin/sh script) would inherit the
    # PyInstaller temp dir's bundled readline 8.1 and die with the
    # rl_trim_arg_from_keyseq symbol error on CachyOS.
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/_MEI0000fake")
    monkeypatch.setenv("LD_PRELOAD", "/tmp/fake.so")
    env = manager._child_env()
    assert "LD_LIBRARY_PATH" not in env and "LD_PRELOAD" not in env


def test_display_available_with_display(monkeypatch):
    monkeypatch.setenv("DISPLAY", ":0")
    if sys.platform not in ("win32", "darwin"):
        assert manager.display_available() is True


def test_server_urls_loopback_only():
    assert manager.server_urls("127.0.0.1", 8120) == ["http://127.0.0.1:8120"]


def test_server_urls_all_interfaces():
    urls = manager.server_urls("0.0.0.0", 8120)
    assert urls[0] == "http://127.0.0.1:8120"
    assert all(u.startswith("http://") and u.endswith(":8120") for u in urls)


def test_controller_start_stop_serves_health():
    ctl = manager.ServerController(app, "127.0.0.1", 8131)
    assert not ctl.is_running
    assert ctl.start() is True
    assert ctl.is_running
    try:
        with urllib.request.urlopen("http://127.0.0.1:8131/health", timeout=5) as r:
            assert r.status == 200
            import json as _json
            assert _json.loads(r.read())["ok"] is True
    finally:
        ctl.stop()
    assert not ctl.is_running
    time.sleep(0.2)
    try:
        urllib.request.urlopen("http://127.0.0.1:8131/health", timeout=2)
        assert False, "server should be stopped"
    except Exception:
        pass  # connection refused = stopped, as expected


def test_controller_restart_keeps_serving():
    ctl = manager.ServerController(app, "127.0.0.1", 8132)
    assert ctl.start() is True
    assert ctl.restart() is True
    assert ctl.is_running
    try:
        with urllib.request.urlopen("http://127.0.0.1:8132/health", timeout=5) as r:
            assert r.status == 200
    finally:
        ctl.stop()


def test_controller_port_in_use_reports_error():
    first = manager.ServerController(app, "127.0.0.1", 8133)
    second = manager.ServerController(app, "127.0.0.1", 8133)
    assert first.start() is True
    try:
        assert second.start() is False
        assert second.last_error  # e.g. "[Errno 98] Address already in use"
        assert not second.is_running
    finally:
        first.stop()
