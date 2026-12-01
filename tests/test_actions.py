"""Action-execution tests: every way a button can run, end to end.

Every command is an addon, and addons are Python: `main.py` defines
`icon(action, args, settings)` (the button's icon as HTML) and
`run(action, args, settings)` (what happens when the button is pressed,
with the arguments chosen in the web UI).

Regression coverage for the 2026-11-29 report that "none of the actions
work". The bugs were:

- Buttons created in the Edit dialog save legacy ``ha`` / ``ha_scene`` /
  ``ha_script`` actions, but presses only migrated those on config *load*,
  so a fresh button failed with "unknown action type: ha" until reload.
- The page called a dead ``/api/ha/configured`` endpoint on every load,
  and there was no Add-ons menu in the UI at all, so Home Assistant could
  never be configured from the UI even though the error message told the
  user to open it.
- A failed shell command returned no ``error`` field, so the UI could only
  toast a bare "Failed" with no reason.
"""
import io
import json
import re
import tarfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import app as appmod
from app import (
    addon_icon,
    app,
    install_addon_from_github,
    migrate_action,
    run_action,
    run_addon,
)

c = app.test_client()
ROOT = Path(__file__).resolve().parent.parent


# ---------- fixtures ----------

@pytest.fixture
def restore_config():
    p = ROOT / "config.json"
    original = p.read_bytes()
    yield
    p.write_bytes(original)


@pytest.fixture
def isolated_meta(tmp_path, monkeypatch):
    meta = tmp_path / "addons-meta"
    meta.mkdir()
    monkeypatch.setattr(appmod, "ADDON_META_DIR", meta)
    return meta


@pytest.fixture
def isolated_addons(tmp_path, monkeypatch):
    addons = tmp_path / "addons"
    meta = tmp_path / "addons-meta"
    addons.mkdir()
    meta.mkdir()
    monkeypatch.setattr(appmod, "ADDONS_DIR", addons)
    monkeypatch.setattr(appmod, "ADDON_META_DIR", meta)
    return addons, meta


class _HAHandler(BaseHTTPRequestHandler):
    def _handle(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        self.server.requests.append({
            "method": self.command, "path": self.path,
            "auth": self.headers.get("Authorization"),
            "body": body.decode(),
        })
        code = getattr(self.server, "fail_code", 200)
        if self.path == "/api/":
            payload = b'{"message": "API running"}'
        elif self.path.startswith("/api/states/"):
            payload = json.dumps({"entity_id": self.path.split("/api/states/")[-1],
                                  "state": "on", "attributes": {}}).encode()
        else:
            payload = b"[]"
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    do_GET = _handle
    do_POST = _handle

    def log_message(self, *a):
        pass


@pytest.fixture
def fake_ha(monkeypatch, tmp_path):
    """A fake Home Assistant server; records every request it receives."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _HAHandler)
    server.requests = []
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("HA_URL", f"http://127.0.0.1:{server.server_address[1]}")
    monkeypatch.setenv("HA_TOKEN", "test-token-123")
    meta = tmp_path / "addons-meta"
    meta.mkdir()
    monkeypatch.setattr(appmod, "ADDON_META_DIR", meta)
    yield server
    server.shutdown()
    server.server_close()


def _make_tarball(files):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, content in files.items():
            data = content.encode()
            info = tarfile.TarInfo(name=f"repo-main/{name}")
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _good_addon_tarball(message="hi from test addon"):
    # A Python addon: main.py defines icon() and run().
    safe = message.replace("'", "")
    return _make_tarball({
        "addon.json": json.dumps({"id": "test_addon", "name": "Test Addon",
                                  "version": "0.1.0", "description": "for tests",
                                  "actions": [{"id": "hello", "label": "Say hello",
                                               "args": []}]}),
        "main.py": ("def icon(action, args, settings):\n"
                    "    return '<span>hi</span>'\n"
                    f"def run(action, args, settings):\n    return '{safe}'\n"),
    })


# ---------- legacy actions: migrate at press time, not only on load ----------

def test_legacy_ha_action_runs_instead_of_unknown_type(isolated_meta):
    r = c.post("/api/press", json={"action": {"type": "ha", "domain": "light",
                                              "service": "toggle", "entity_id": "light.bed"}})
    assert r.json["ok"] is False
    assert "unknown action type" not in r.json["error"]
    assert "not configured" in r.json["error"]


def test_legacy_ha_scene_and_script_migrate_at_press(isolated_meta):
    for t in ("ha_scene", "ha_script"):
        r = c.post("/api/press", json={"action": {"type": t, "entity_id": "scene.x"}})
        assert r.json["ok"] is False
        assert "unknown action type" not in r.json["error"]
        assert "not configured" in r.json["error"]


def test_migrate_action_unit():
    assert migrate_action({"type": "ha", "domain": "light", "service": "toggle",
                           "entity_id": "light.bed", "data": {"color_name": "blue"}}) == {
        "type": "addon", "addon": "homeassistant", "action": "service",
        "params": {"domain": "light", "service": "toggle",
                   "entity_id": "light.bed", "data": {"color_name": "blue"}}}
    assert migrate_action({"type": "ha_scene", "entity_id": "scene.x"}) == {
        "type": "addon", "addon": "homeassistant", "action": "scene",
        "params": {"entity_id": "scene.x"}}
    assert migrate_action({"type": "command", "command": "echo hi"}) == {
        "type": "addon", "addon": "command", "action": "run",
        "params": {"command": "echo hi"}}
    assert migrate_action({"type": "navigate", "direction": "right"}) == {
        "type": "addon", "addon": "navigate", "action": "go",
        "params": {"direction": "right"}}
    assert migrate_action({"type": "menu", "direction": "down"}) == {
        "type": "addon", "addon": "navigate", "action": "go",
        "params": {"direction": "down"}}
    assert migrate_action({"type": "url", "url": "https://example.com"}) == {
        "type": "addon", "addon": "url", "action": "open",
        "params": {"url": "https://example.com"}}
    assert migrate_action({"type": "run_tests", "path": "tests/test_app.py"}) == {
        "type": "addon", "addon": "tests", "action": "run",
        "params": {"path": "tests/test_app.py"}}


def test_legacy_command_navigate_url_and_run_tests_run_at_press():
    r = c.post("/api/press", json={"action": {"type": "command", "command": "echo hi"}})
    assert r.json["ok"] is True and "hi" in r.json["stdout"]
    r = c.post("/api/press", json={"action": {"type": "navigate", "direction": "left"}})
    assert r.json["ok"] is True and r.json["navigate"] == "left"
    r = c.post("/api/press", json={"action": {"type": "url", "url": "https://example.com"}})
    assert r.json["ok"] is True and r.json["open_url"] == "https://example.com"


def test_config_save_migrates_legacy_actions(restore_config):
    cfg = c.get("/api/config").json
    cfg["menus"][0]["buttons"].append({
        "id": "tmp-ha", "label": "Tmp HA", "icon": "💡",
        "action": {"type": "ha", "domain": "light", "service": "toggle",
                   "entity_id": "light.bed"}})
    cfg["menus"][0]["buttons"].append({
        "id": "tmp-cmd", "label": "Tmp Cmd", "icon": "💻",
        "action": {"type": "command", "command": "echo hi"}})
    assert c.post("/api/config", json=cfg).json["ok"] is True
    saved = c.get("/api/config").json
    btn = [b for b in saved["menus"][0]["buttons"] if b["id"] == "tmp-ha"][0]
    assert btn["action"]["type"] == "addon"
    assert btn["action"]["addon"] == "homeassistant"
    assert btn["action"]["action"] == "service"
    btn = [b for b in saved["menus"][0]["buttons"] if b["id"] == "tmp-cmd"][0]
    assert btn["action"] == {"type": "addon", "addon": "command", "action": "run",
                             "params": {"command": "echo hi"}}


def test_editor_flow_end_to_end(fake_ha, restore_config):
    """The exact flow a user hits in the Edit dialog: create an HA button,
    save it, then press it — it must execute, not fail as unknown type."""
    cfg = c.get("/api/config").json
    cfg["menus"][0]["buttons"].append({
        "id": "tmp-ha2", "label": "Tmp HA 2", "icon": "💡",
        "action": {"type": "ha", "domain": "light", "service": "toggle",
                   "entity_id": "light.bed"}})
    assert c.post("/api/config", json=cfg).json["ok"] is True
    saved = c.get("/api/config").json
    btn = [b for b in saved["menus"][0]["buttons"] if b["id"] == "tmp-ha2"][0]
    r = c.post("/api/press", json={"action": btn["action"]})
    assert r.json["ok"] is True
    assert fake_ha.requests[-1]["path"] == "/api/services/light/toggle"


# ---------- Home Assistant addon against a fake server ----------

def test_ha_service_end_to_end(fake_ha):
    r = c.post("/api/press", json={"action": {
        "type": "addon", "addon": "homeassistant", "action": "service",
        "params": {"domain": "light", "service": "toggle",
                   "entity_id": "light.bed", "data": {"color_name": "blue"}}}})
    assert r.json["ok"] is True
    req = fake_ha.requests[-1]
    assert req["method"] == "POST"
    assert req["path"] == "/api/services/light/toggle"
    assert req["auth"] == "Bearer test-token-123"
    assert json.loads(req["body"]) == {"color_name": "blue", "entity_id": "light.bed"}
    # the call's result goes on the button
    assert r.json["result"] == "light/toggle light.bed"


def test_ha_state_reads_value_onto_button(fake_ha):
    r = c.post("/api/press", json={"action": {
        "type": "addon", "addon": "homeassistant", "action": "state",
        "params": {"entity_id": "light.bed"}}})
    assert r.json["ok"] is True
    assert fake_ha.requests[-1]["path"] == "/api/states/light.bed"
    assert r.json["result"] == "on"


def test_ha_service_data_must_be_json_object(fake_ha):
    r = c.post("/api/press", json={"action": {
        "type": "addon", "addon": "homeassistant", "action": "service",
        "params": {"domain": "light", "service": "toggle",
                   "entity_id": "light.bed", "data": "not json"}}})
    assert r.json["ok"] is False
    assert "JSON object" in r.json["error"]


def test_ha_scene_script_state_and_test(fake_ha):
    cases = [
        ({"action": "scene", "params": {"entity_id": "scene.movie"}},
         "POST", "/api/services/scene/turn_on"),
        ({"action": "script", "params": {"entity_id": "script.night"}},
         "POST", "/api/services/script/turn_on"),
        ({"action": "state", "params": {"entity_id": "light.bed"}},
         "GET", "/api/states/light.bed"),
        ({"action": "test", "params": {}},
         "GET", "/api/"),
    ]
    for action, method, path in cases:
        r = c.post("/api/press", json={"action": {"type": "addon",
                                                  "addon": "homeassistant", **action}})
        assert r.json["ok"] is True, action
        req = fake_ha.requests[-1]
        assert (req["method"], req["path"]) == (method, path), action


def test_ha_unconfigured_error_points_at_settings(isolated_meta, monkeypatch):
    monkeypatch.delenv("HA_URL", raising=False)
    monkeypatch.delenv("HA_TOKEN", raising=False)
    r = c.post("/api/press", json={"action": {
        "type": "addon", "addon": "homeassistant", "action": "service",
        "params": {"domain": "light", "service": "toggle", "entity_id": "light.bed"}}})
    assert r.json["ok"] is False
    assert "Add-ons" in r.json["error"]


def test_ha_server_error_is_reported(fake_ha):
    fake_ha.fail_code = 500
    r = c.post("/api/press", json={"action": {
        "type": "addon", "addon": "homeassistant", "action": "test", "params": {}}})
    assert r.json["ok"] is False
    assert "500" in r.json["error"]


# ---------- icons: HTML from the addon ----------

def test_addon_icon_returns_html():
    html = addon_icon("example_addon", "greet", {"name": "Carson"})
    assert "Carson" in html and "Hi" in html
    assert addon_icon("example_addon", "hello", {}) == '<span style="font-size:34px">👋</span>'


def test_addon_icon_missing_falls_back_to_empty(isolated_addons):
    addons, _ = isolated_addons
    d = addons / "noicon"
    d.mkdir()
    (d / "addon.json").write_text(json.dumps(
        {"id": "noicon", "name": "No Icon", "version": "0.1.0",
         "actions": [{"id": "go", "label": "Go", "args": []}]}))
    (d / "main.py").write_text(
        "def run(action, args, settings):\n    return 'ok'\n")
    assert addon_icon("noicon", "go", {}) == ""


def test_addon_icon_crash_returns_empty_not_500(isolated_addons):
    addons, _ = isolated_addons
    d = addons / "badicon"
    d.mkdir()
    (d / "addon.json").write_text(json.dumps(
        {"id": "badicon", "name": "Bad Icon", "version": "0.1.0",
         "actions": [{"id": "go", "label": "Go", "args": []}]}))
    (d / "main.py").write_text(
        "def icon(action, args, settings):\n    raise RuntimeError('boom')\n"
        "def run(action, args, settings):\n    return 'ok'\n")
    assert addon_icon("badicon", "go", {}) == ""


def test_ha_state_icon_shows_live_value(fake_ha):
    html = addon_icon("homeassistant", "state", {"entity_id": "light.bed"})
    assert "on" in html
    assert fake_ha.requests[-1]["path"] == "/api/states/light.bed"


def test_ha_state_icon_empty_when_unconfigured(isolated_meta, monkeypatch):
    monkeypatch.delenv("HA_URL", raising=False)
    monkeypatch.delenv("HA_TOKEN", raising=False)
    assert addon_icon("homeassistant", "state", {"entity_id": "light.bed"}) == ""


def test_icons_endpoint():
    r = c.get("/api/icons?menu_id=home")
    assert r.status_code == 200
    assert "👋" in r.json["b7"]  # example hello icon
    assert "→" in r.json["b4"]  # navigate right icon
    assert r.json["b5"].startswith("<span")  # command icon is HTML
    r = c.get("/api/icons?menu_id=nope")
    assert r.status_code == 404


# ---------- the command addon ----------

def test_command_press_success():
    r = c.post("/api/press", json={"action": {
        "type": "addon", "addon": "command", "action": "run",
        "params": {"command": "echo hi"}}})
    assert r.json["ok"] is True and "hi" in r.json["stdout"]


def test_command_actually_executes(tmp_path):
    target = tmp_path / "probe.txt"
    r = c.post("/api/press", json={"action": {
        "type": "addon", "addon": "command", "action": "run",
        "params": {"command": f"echo executed > {target}"}}})
    assert r.json["ok"] is True
    assert target.read_text().strip() == "executed"


def test_command_failure_reports_reason():
    r = c.post("/api/press", json={"action": {
        "type": "addon", "addon": "command", "action": "run",
        "params": {"command": "false"}}})
    assert r.json["ok"] is False
    assert r.json["returncode"] == 1
    assert "code 1" in r.json["error"]


def test_command_missing_binary_reports_reason():
    r = c.post("/api/press", json={"action": {
        "type": "addon", "addon": "command", "action": "run",
        "params": {"command": "definitely-not-a-real-binary-xyz"}}})
    assert r.json["ok"] is False
    assert "definitely-not-a-real-binary-xyz" in r.json["error"]


def test_command_empty():
    r = c.post("/api/press", json={"action": {
        "type": "addon", "addon": "command", "action": "run",
        "params": {"command": "   "}}})
    assert r.json["ok"] is False
    assert "empty command" in r.json["error"]


def test_command_runs_with_clean_env_even_when_parent_env_polluted(monkeypatch):
    # Regression test for the 2026-11-30 report: pressing a command button
    # in the AppImage failed with
    #   /bin/sh: symbol lookup error: /bin/sh: undefined symbol: rl_trim_arg_from_keyseq
    #   command exited with code 127
    # because the PyInstaller temp dir (bundled readline 8.1 from the
    # Ubuntu 22.04 build) leaked into the child shell via LD_LIBRARY_PATH,
    # and the user's /bin/sh (bash on CachyOS) loads readline — the bundled
    # 8.1 lacks the newer symbol its system readline provides. The
    # command addon strips those vars for the shells it spawns.
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/_MEI0000fake")
    monkeypatch.setenv("LD_PRELOAD", "/tmp/fake.so")
    r = c.post("/api/press", json={"action": {
        "type": "addon", "addon": "command", "action": "run",
        "params": {"command": "echo \"[$LD_LIBRARY_PATH][$LD_PRELOAD]\""}}})
    assert r.json["ok"] is True
    assert r.json["stdout"].strip() == "[][]"


# ---------- run the test suite as an addon ----------

def test_tests_addon_runs_a_subset():
    # Use a small file, not the whole suite: pressing the action runs
    # pytest in a subprocess, so pointing it at this file would recurse.
    r = c.post("/api/press", json={"action": {
        "type": "addon", "addon": "tests", "action": "run",
        "params": {"path": "tests/test_app.py"}}})
    assert r.json["ok"] is True
    assert "passed" in r.json["message"]


def test_tests_addon_missing_path():
    r = c.post("/api/press", json={"action": {
        "type": "addon", "addon": "tests", "action": "run",
        "params": {"path": "tests/no_such_file.py"}}})
    assert r.json["ok"] is False
    assert "does not exist" in r.json["error"]


def test_tests_addon_rejects_path_outside_app():
    r = c.post("/api/press", json={"action": {
        "type": "addon", "addon": "tests", "action": "run",
        "params": {"path": "../outside"}}})
    assert r.json["ok"] is False
    assert "outside the app folder" in r.json["error"]


def test_legacy_run_tests_migrates_to_tests_addon():
    r = c.post("/api/press", json={"action": {
        "type": "run_tests", "path": "tests/test_app.py"}})
    assert r.json["ok"] is True
    assert "passed" in r.json["message"]


# ---------- addon dispatch ----------

def test_addon_press_hello():
    r = c.post("/api/press", json={"action": {
        "type": "addon", "addon": "example_addon", "action": "hello"}})
    assert r.json["ok"] is True
    assert "Hello" in r.json["message"]


def test_addon_unknown_addon():
    r = c.post("/api/press", json={"action": {
        "type": "addon", "addon": "no_such_addon", "action": "hello"}})
    assert r.json["ok"] is False
    assert "no_such_addon" in r.json["error"]


def test_addon_unknown_action():
    r = c.post("/api/press", json={"action": {
        "type": "addon", "addon": "example_addon", "action": "explode"}})
    assert r.json["ok"] is False
    assert "unknown action" in r.json["error"]


# ---------- Python addons: arguments, settings, results ----------

def _python_addon(isolated_addons, addon_json, main_py):
    addons, _ = isolated_addons
    d = addons / addon_json["id"]
    d.mkdir()
    (d / "addon.json").write_text(json.dumps(addon_json))
    (d / "main.py").write_text(main_py)
    return d


def _args_addon_json():
    return {"id": "args_addon", "name": "Args", "version": "0.1.0",
            "actions": [{"id": "show", "label": "Show",
                         "args": [{"name": "first", "label": "First"},
                                  {"name": "second", "label": "Second",
                                   "default": "dflt"}]}]}


def test_python_addon_gets_args_with_defaults_filled(isolated_addons):
    _python_addon(isolated_addons, _args_addon_json(),
                  "def run(action, args, settings):\n"
                  "    return f\"first={args['first']} second={args['second']}\"\n")
    r = run_action({"type": "addon", "addon": "args_addon", "action": "show",
                    "params": {"first": "one", "second": "two"}})
    assert r["ok"] is True
    assert r["message"] == "first=one second=two"
    # the default fills in when the button leaves the arg out
    r = run_action({"type": "addon", "addon": "args_addon", "action": "show",
                    "params": {"first": "one"}})
    assert r["ok"] is True and r["message"] == "first=one second=dflt"


def test_python_addon_plain_string_becomes_button_result(isolated_addons):
    _python_addon(isolated_addons,
                  {"id": "temp", "name": "Temp", "version": "0.1.0",
                   "actions": [{"id": "read", "label": "Read", "args": []}]},
                  "def run(action, args, settings):\n    return '21.5°'\n")
    r = run_action({"type": "addon", "addon": "temp", "action": "read"})
    assert r["ok"] is True
    assert r["result"] == "21.5°" and r["message"] == "21.5°"


def test_python_addon_dict_result_controls_result_and_message(isolated_addons):
    _python_addon(isolated_addons,
                  {"id": "json_addon", "name": "JSON", "version": "0.1.0",
                   "actions": [{"id": "read", "label": "Read", "args": []}]},
                  "def run(action, args, settings):\n"
                  "    return {'ok': True, 'message': 'full detail here', 'result': '21.5°'}\n")
    r = run_action({"type": "addon", "addon": "json_addon", "action": "read"})
    assert r["ok"] is True
    assert r["result"] == "21.5°" and r["message"] == "full detail here"


def test_python_addon_json_arg_arrives_parsed(isolated_addons):
    _python_addon(isolated_addons,
                  {"id": "jsonarg", "name": "JSON Arg", "version": "0.1.0",
                   "actions": [{"id": "read", "label": "Read",
                                "args": [{"name": "data", "label": "Data",
                                          "type": "json"}]}]},
                  "def run(action, args, settings):\n"
                  "    return type(args['data']).__name__ + ':' + args['data'].get('a', '')\n")
    r = run_action({"type": "addon", "addon": "jsonarg", "action": "read",
                    "params": {"data": '{"a": "1"}'}})
    assert r["ok"] is True and r["message"] == "dict:1"


def test_python_addon_settings_arrive_as_settings_dict(isolated_addons):
    _python_addon(isolated_addons,
                  {"id": "secrets", "name": "Secrets", "version": "0.1.0",
                   "settings": [{"name": "api_key", "label": "API key", "type": "password"}],
                   "actions": [{"id": "show", "label": "Show", "args": []}]},
                  "def run(action, args, settings):\n"
                  "    return 'key=' + settings.get('api_key', '')\n")
    assert c.post("/api/addons/secrets/settings",
                  json={"api_key": "sekrit-123"}).json["ok"] is True
    r = run_action({"type": "addon", "addon": "secrets", "action": "show"})
    assert r["ok"] is True and r["message"] == "key=sekrit-123"


def test_python_addon_failure_reports_reason_not_500(isolated_addons):
    _python_addon(isolated_addons,
                  {"id": "failer", "name": "Failer", "version": "0.1.0",
                   "actions": [{"id": "go", "label": "Go", "args": []}]},
                  "def run(action, args, settings):\n"
                  "    return {'ok': False, 'error': 'something broke'}\n")
    r = c.post("/api/press", json={"action": {
        "type": "addon", "addon": "failer", "action": "go"}})
    assert r.status_code == 200
    assert r.json["ok"] is False
    assert "something broke" in r.json["error"]


def test_crashing_addon_reports_error_not_500(isolated_addons):
    _python_addon(isolated_addons,
                  {"id": "crasher", "name": "Crasher", "version": "0.1.0",
                   "actions": [{"id": "go", "label": "Go", "args": []}]},
                  "def run(action, args, settings):\n    raise RuntimeError('boom')\n")
    r = c.post("/api/press", json={"action": {
        "type": "addon", "addon": "crasher", "action": "go"}})
    assert r.status_code == 200
    assert r.json["ok"] is False
    assert "crashed" in r.json["error"] and "boom" in r.json["error"]


def test_run_addon_rejects_non_dict_or_string_result(isolated_addons):
    _python_addon(isolated_addons,
                  {"id": "weird", "name": "Weird", "version": "0.1.0",
                   "actions": [{"id": "x", "label": "X", "args": []}]},
                  "def run(action, args, settings):\n    return ['nope']\n")
    assert run_addon("weird", "x", {})["ok"] is False


def test_run_addon_rejects_addon_without_run(isolated_addons):
    _python_addon(isolated_addons,
                  {"id": "norun", "name": "No Run", "version": "0.1.0",
                   "actions": [{"id": "x", "label": "X", "args": []}]},
                  "def icon(action, args, settings):\n    return '<span>x</span>'\n")
    r = run_addon("norun", "x", {})
    assert r["ok"] is False and "no run()" in r["error"]


# ---------- navigation / url / lookup ----------

def test_navigate_and_menu_presses():
    for action in ({"type": "addon", "addon": "navigate", "action": "go",
                    "params": {"direction": "right"}},
                   {"type": "addon", "addon": "navigate", "action": "go",
                    "params": {"direction": "down"}}):
        r = c.post("/api/press", json={"action": action})
        assert r.json["ok"] is True
        assert r.json["navigate"] == action["params"]["direction"]


def test_url_press():
    r = c.post("/api/press", json={"action": {
        "type": "addon", "addon": "url", "action": "open",
        "params": {"url": "https://example.com"}}})
    assert r.json["ok"] is True and r.json["open_url"] == "https://example.com"


def test_press_by_menu_and_button_id():
    r = c.post("/api/press", json={"menu_id": "home", "button_id": "b7"})
    assert r.json["ok"] is True
    r = c.post("/api/press", json={"menu_id": "home", "button_id": "nope"})
    assert r.json["ok"] is False


def test_press_by_id_saves_result_on_the_button(restore_config):
    # Whatever the action printed is stored on the button, so the deck
    # shows it until the button is pressed again.
    cfg = c.get("/api/config").json
    cfg["menus"][0]["buttons"].append({
        "id": "tmp-result", "label": "Tmp Result", "icon": "🌡️",
        "action": {"type": "addon", "addon": "command", "action": "run",
                   "params": {"command": "echo 21.5"}}})
    assert c.post("/api/config", json=cfg).json["ok"] is True
    r = c.post("/api/press", json={"menu_id": "home", "button_id": "tmp-result"})
    assert r.json["ok"] is True and r.json["result"] == "21.5"
    saved = c.get("/api/config").json
    btn = [b for b in saved["menus"][0]["buttons"] if b["id"] == "tmp-result"][0]
    assert btn["result"] == "21.5"


def test_unknown_action_type():
    r = c.post("/api/press", json={"action": {"type": "teleport"}})
    assert r.json["ok"] is False
    assert "unknown action type" in r.json["error"]


def test_every_config_button_presses_without_unknown_type():
    """Every button shipped in config.json must resolve to a known action
    type when pressed the way the frontend sends it."""
    cfg = c.get("/api/config").json
    for menu in cfg["menus"]:
        for b in menu["buttons"]:
            r = c.post("/api/press", json={"action": b["action"]})
            assert "unknown action type" not in str(r.json), (menu["title"], b["label"])


# ---------- addon install / remove / settings ----------

def test_install_addon_from_github_with_fake_fetcher(isolated_addons):
    result = install_addon_from_github(
        "https://github.com/someone/some-repo",
        fetcher=lambda owner, repo, branch: (_good_addon_tarball(), "main"))
    assert result["ok"] is True and result["updated"] is False
    assert result["addon"]["id"] == "test_addon"
    r = run_action({"type": "addon", "addon": "test_addon", "action": "hello"})
    assert r["ok"] is True
    # installing again updates instead of duplicating
    result2 = install_addon_from_github(
        "https://github.com/someone/some-repo",
        fetcher=lambda owner, repo, branch: (_good_addon_tarball("v2"), "main"))
    assert result2["ok"] is True and result2["updated"] is True
    assert run_action({"type": "addon", "addon": "test_addon", "action": "hello"})["message"] == "v2"


def test_install_addon_rejects_bad_archives(isolated_addons):
    with pytest.raises(ValueError, match="no addon.json"):
        install_addon_from_github("https://github.com/o/r", fetcher=lambda o, r, b: (
            _make_tarball({"main.py": "def run(a, b, c):\n    return 'hi'\n"}), "main"))
    with pytest.raises(ValueError, match="missing main.py"):
        install_addon_from_github("https://github.com/o/r", fetcher=lambda o, r, b: (
            _make_tarball({"addon.json": json.dumps({"id": "x", "name": "X"})}), "main"))
    with pytest.raises(ValueError, match="needs an id"):
        install_addon_from_github("https://github.com/o/r", fetcher=lambda o, r, b: (
            _make_tarball({"addon.json": json.dumps({"id": "Bad ID!", "name": "X"}),
                           "main.py": "def run(a, b, c):\n    return 'hi'\n"}), "main"))


def test_install_endpoint_rejects_bad_url(isolated_addons):
    r = c.post("/api/addons/install", json={"url": "not a url at all!!!"})
    assert r.status_code == 400
    assert r.json["ok"] is False


def test_remove_endpoint(isolated_addons):
    install_addon_from_github(
        "https://github.com/o/r",
        fetcher=lambda o, r, b: (_good_addon_tarball(), "main"))
    assert run_action({"type": "addon", "addon": "test_addon",
                       "action": "hello"})["ok"] is True
    r = c.post("/api/addons/remove", json={"id": "test_addon"})
    assert r.json["ok"] is True
    assert run_action({"type": "addon", "addon": "test_addon",
                       "action": "hello"})["ok"] is False
    assert c.post("/api/addons/remove", json={"id": "test_addon"}).status_code == 400
    assert c.post("/api/addons/remove", json={"id": "BAD ID!"}).status_code == 400


def test_reinstall_needs_github_source(isolated_addons):
    addons, _ = isolated_addons
    d = addons / "local_only"
    d.mkdir()
    (d / "addon.json").write_text(json.dumps(
        {"id": "local_only", "name": "Local Only", "version": "0.1.0"}))
    (d / "main.py").write_text("def run(a, p, s):\n    return {'ok': True}\n")
    r = c.post("/api/addons/reinstall", json={"id": "local_only"})
    assert r.status_code == 400
    assert "GitHub" in r.json["error"]


def test_addon_settings_roundtrip(isolated_meta):
    r = c.get("/api/addons/homeassistant/settings")
    assert r.json["ok"] is True
    names = [f["name"] for f in r.json["fields"]]
    assert names == ["ha_url", "ha_token"]
    assert r.json["fields"][1].get("configured") is False

    r = c.post("/api/addons/homeassistant/settings", json={
        "ha_url": "http://ha.local:8123", "ha_token": "sekrit", "bogus": "ignored"})
    assert r.json["ok"] is True
    r = c.get("/api/addons/homeassistant/settings")
    by_name = {f["name"]: f for f in r.json["fields"]}
    assert by_name["ha_url"]["value"] == "http://ha.local:8123"
    assert by_name["ha_token"]["configured"] is True
    assert "sekrit" not in json.dumps(r.json)  # token is never echoed back
    # an empty password keeps the saved one
    assert c.post("/api/addons/homeassistant/settings",
                  json={"ha_token": ""}).json["ok"] is True
    assert c.get("/api/addons/homeassistant/settings").json["fields"][1]["configured"] is True


def test_addon_settings_unknown_addon():
    assert c.get("/api/addons/nope/settings").status_code == 404
    assert c.post("/api/addons/nope/settings", json={}).status_code == 404


# ---------- the page itself must only call endpoints that exist ----------

def _route_patterns():
    pats = []
    for rule in app.url_map.iter_rules():
        segs = [s for s in str(rule).split("/") if s]
        pats.append(segs)
    return pats


def _matches(ref, patterns):
    ref_segs = [s for s in ref.split("/") if s]
    ref_segs = ["*" if s.startswith("${") else s for s in ref_segs]
    for pat in patterns:
        if len(ref_segs) > len(pat):
            continue
        ok = True
        for rs, ps in zip(ref_segs, pat):
            if ps.startswith("<") and ps.endswith(">"):
                continue
            if rs == "*":
                continue
            if rs != ps:
                ok = False
                break
        if ok:
            return True
    return False


def test_frontend_api_calls_all_exist():
    """Every /api/... path the page calls must be a real route (this is
    what caught the dead /api/ha/configured call)."""
    html = (ROOT / "templates" / "index.html").read_text()
    refs = sorted(set(re.findall(r"/api/[A-Za-z0-9_/${}.-]+", html)))
    assert refs, "no API references found in the page at all?"
    patterns = _route_patterns()
    missing = [r for r in refs if not _matches(r, patterns)]
    assert not missing, f"page calls API paths with no route: {missing}"


def test_frontend_does_not_call_removed_ha_endpoint():
    assert "/api/ha/configured" not in (ROOT / "templates" / "index.html").read_text()


def test_editor_is_addon_only():
    # Every button is an addon button now: the editor has no action-type
    # select and no per-type sections, just addon / action / arguments.
    html = (ROOT / "templates" / "index.html").read_text()
    assert 'id="fAddonSel"' in html and 'id="fAddonAct"' in html and 'id="fAddonArgs"' in html
    assert 'id="fType"' not in html and 'id="fHa"' not in html and 'id="fCmd"' not in html
    assert 'refreshIcons' in html and '/api/icons?menu_id=' in html


# ---------- icons ----------

def test_mdi_search_returns_icons(monkeypatch, tmp_path):
    monkeypatch.setattr(appmod, "DATA_DIR", tmp_path)
    r = c.get("/api/icons/mdi/search")
    assert r.status_code == 200
    assert len(r.json["icons"]) > 0
    r = c.get("/api/icons/mdi/search?q=lightbulb")
    assert any("lightbulb" in n for n in r.json["icons"])
