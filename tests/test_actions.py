"""Action-execution tests: every way a button can run, end to end.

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
    # A shell addon: run.sh prints the message for any action.
    safe = message.replace("'", "")
    return _make_tarball({
        "addon.json": json.dumps({"id": "test_addon", "name": "Test Addon",
                                  "version": "0.1.0", "description": "for tests",
                                  "actions": [{"id": "hello", "label": "Say hello",
                                               "args": []}]}),
        "run.sh": f"#!/bin/sh\necho '{safe}'\n",
    })


def _legacy_python_addon_tarball(message="hi from test addon"):
    return _make_tarball({
        "addon.json": json.dumps({"id": "test_addon", "name": "Test Addon",
                                  "version": "0.1.0", "description": "for tests"}),
        "main.py": f"def handle(action, params, ctx):\n    return {{'ok': True, 'message': {message!r}}}\n",
    })


# ---------- legacy HA actions: migrate at press time, not only on load ----------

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
        "type": "command", "command": "echo hi"}


def test_config_save_migrates_legacy_actions(restore_config):
    cfg = c.get("/api/config").json
    cfg["menus"][0]["buttons"].append({
        "id": "tmp-ha", "label": "Tmp HA", "icon": "💡",
        "action": {"type": "ha", "domain": "light", "service": "toggle",
                   "entity_id": "light.bed"}})
    assert c.post("/api/config", json=cfg).json["ok"] is True
    saved = c.get("/api/config").json
    btn = [b for b in saved["menus"][0]["buttons"] if b["id"] == "tmp-ha"][0]
    assert btn["action"]["type"] == "addon"
    assert btn["action"]["addon"] == "homeassistant"
    assert btn["action"]["action"] == "service"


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


# ---------- shell commands ----------

def test_command_press_success():
    r = c.post("/api/press", json={"action": {"type": "command", "command": "echo hi"}})
    assert r.json["ok"] is True and "hi" in r.json["stdout"]


def test_command_actually_executes(tmp_path):
    target = tmp_path / "probe.txt"
    r = c.post("/api/press", json={"action": {
        "type": "command", "command": f"echo executed > {target}"}})
    assert r.json["ok"] is True
    assert target.read_text().strip() == "executed"


def test_command_failure_reports_reason():
    r = c.post("/api/press", json={"action": {"type": "command", "command": "false"}})
    assert r.json["ok"] is False
    assert r.json["returncode"] == 1
    assert "code 1" in r.json["error"]


def test_command_missing_binary_reports_reason():
    r = c.post("/api/press", json={"action": {
        "type": "command", "command": "definitely-not-a-real-binary-xyz"}})
    assert r.json["ok"] is False
    assert "definitely-not-a-real-binary-xyz" in r.json["error"]


def test_command_empty():
    r = c.post("/api/press", json={"action": {"type": "command", "command": "   "}})
    assert r.json["ok"] is False
    assert "empty command" in r.json["error"]


def test_child_env_drops_appimage_library_vars(monkeypatch):
    # Regression test for the 2026-11-30 report: pressing a command button
    # in the AppImage failed with
    #   /bin/sh: symbol lookup error: /bin/sh: undefined symbol: rl_trim_arg_from_keyseq
    #   command exited with code 127
    # because the PyInstaller temp dir (bundled readline 8.1 from the
    # Ubuntu 22.04 build) leaked into the child shell via LD_LIBRARY_PATH,
    # and the user's /bin/sh (bash on CachyOS) loads readline — the bundled
    # 8.1 lacks the newer symbol its system readline provides.
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/_MEI0000fake")
    monkeypatch.setenv("LD_PRELOAD", "/tmp/fake.so")
    monkeypatch.setenv("HOME", "/home/tester")
    env = appmod._child_env()
    assert "LD_LIBRARY_PATH" not in env and "LD_PRELOAD" not in env
    assert env["HOME"] == "/home/tester"


def test_command_runs_with_clean_env_even_when_parent_env_polluted(monkeypatch):
    # End to end through /api/press: the child shell must not see the
    # polluted variables at all, whatever the server process inherited.
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/_MEI0000fake")
    monkeypatch.setenv("LD_PRELOAD", "/tmp/fake.so")
    r = c.post("/api/press", json={"action": {"type": "command",
        "command": "echo \"[$LD_LIBRARY_PATH][$LD_PRELOAD]\""}})
    assert r.json["ok"] is True
    assert r.json["stdout"].strip() == "[][]"


# ---------- run the test suite as an action ----------

def test_run_tests_action_runs_a_subset():
    # Use a small file, not the whole suite: pressing the action runs
    # pytest in a subprocess, so pointing it at this file would recurse.
    r = c.post("/api/press", json={"action": {
        "type": "run_tests", "path": "tests/test_app.py"}})
    assert r.json["ok"] is True
    assert "passed" in r.json["message"]


def test_run_tests_action_missing_path():
    r = c.post("/api/press", json={"action": {
        "type": "run_tests", "path": "tests/no_such_file.py"}})
    assert r.json["ok"] is False
    assert "does not exist" in r.json["error"]


def test_run_tests_action_rejects_path_outside_app():
    r = c.post("/api/press", json={"action": {
        "type": "run_tests", "path": "../outside"}})
    assert r.json["ok"] is False
    assert "outside the app folder" in r.json["error"]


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


# ---------- shell addons: configurable arguments, result on the button ----------

def _shell_addon(isolated_addons, addon_json, script):
    addons, _ = isolated_addons
    d = addons / addon_json["id"]
    d.mkdir()
    (d / "addon.json").write_text(json.dumps(addon_json))
    (d / "run.sh").write_text(script)
    return d


def _args_addon_json():
    return {"id": "args_addon", "name": "Args", "version": "0.1.0",
            "actions": [{"id": "show", "label": "Show",
                         "args": [{"name": "first", "label": "First"},
                                  {"name": "second", "label": "Second",
                                   "default": "dflt"}]}]}


def test_shell_addon_gets_args_positional_and_by_name(isolated_addons):
    _shell_addon(isolated_addons, _args_addon_json(),
                 "#!/bin/sh\necho \"action=$1 pos2=$2 pos3=$3 env_first=$ARG_FIRST env_second=$ARG_SECOND\"\n")
    r = run_action({"type": "addon", "addon": "args_addon", "action": "show",
                    "params": {"first": "one", "second": "two"}})
    assert r["ok"] is True
    assert r["message"] == "action=show pos2=one pos3=two env_first=one env_second=two"


def test_shell_addon_arg_defaults_fill_in(isolated_addons):
    _shell_addon(isolated_addons, _args_addon_json(),
                 "#!/bin/sh\necho \"second=$ARG_SECOND\"\n")
    r = run_action({"type": "addon", "addon": "args_addon", "action": "show",
                    "params": {"first": "one"}})
    assert r["ok"] is True and r["message"] == "second=dflt"


def test_shell_addon_plain_output_becomes_button_result(isolated_addons):
    _shell_addon(isolated_addons,
                 {"id": "temp", "name": "Temp", "version": "0.1.0",
                  "actions": [{"id": "read", "label": "Read", "args": []}]},
                 "#!/bin/sh\necho '21.5°'\n")
    r = run_action({"type": "addon", "addon": "temp", "action": "read"})
    assert r["ok"] is True
    assert r["result"] == "21.5°" and r["message"] == "21.5°"


def test_shell_addon_json_output_controls_result_and_message(isolated_addons):
    _shell_addon(isolated_addons,
                 {"id": "json_addon", "name": "JSON", "version": "0.1.0",
                  "actions": [{"id": "read", "label": "Read", "args": []}]},
                 "#!/bin/sh\necho '{\"ok\": true, \"message\": \"full detail here\", \"result\": \"21.5°\"}'\n")
    r = run_action({"type": "addon", "addon": "json_addon", "action": "read"})
    assert r["ok"] is True
    assert r["result"] == "21.5°" and r["message"] == "full detail here"


def test_shell_addon_settings_arrive_as_env_vars(isolated_addons):
    _shell_addon(isolated_addons,
                 {"id": "secrets", "name": "Secrets", "version": "0.1.0",
                  "settings": [{"name": "api_key", "label": "API key", "type": "password"}],
                  "actions": [{"id": "show", "label": "Show", "args": []}]},
                 "#!/bin/sh\necho \"key=$API_KEY\"\n")
    assert c.post("/api/addons/secrets/settings",
                  json={"api_key": "sekrit-123"}).json["ok"] is True
    r = run_action({"type": "addon", "addon": "secrets", "action": "show"})
    assert r["ok"] is True and r["message"] == "key=sekrit-123"


def test_shell_addon_failure_reports_reason_not_500(isolated_addons):
    _shell_addon(isolated_addons,
                 {"id": "failer", "name": "Failer", "version": "0.1.0",
                  "actions": [{"id": "go", "label": "Go", "args": []}]},
                 "#!/bin/sh\necho 'something broke' >&2\nexit 3\n")
    r = c.post("/api/press", json={"action": {
        "type": "addon", "addon": "failer", "action": "go"}})
    assert r.status_code == 200
    assert r.json["ok"] is False
    assert "code 3" in r.json["error"] and "something broke" in r.json["error"]


def test_crashing_addon_reports_error_not_500(isolated_addons):
    addons, _ = isolated_addons
    d = addons / "crasher"
    d.mkdir()
    (d / "addon.json").write_text(json.dumps(
        {"id": "crasher", "name": "Crasher", "version": "0.1.0"}))
    (d / "main.py").write_text(
        "def handle(action, params, ctx):\n    raise RuntimeError('boom')\n")
    r = c.post("/api/press", json={"action": {
        "type": "addon", "addon": "crasher", "action": "anything"}})
    assert r.status_code == 200
    assert r.json["ok"] is False
    assert "crashed" in r.json["error"] and "boom" in r.json["error"]


def test_run_addon_rejects_non_dict_result(isolated_addons):
    addons, _ = isolated_addons
    d = addons / "weird"
    d.mkdir()
    (d / "addon.json").write_text(json.dumps(
        {"id": "weird", "name": "Weird", "version": "0.1.0"}))
    (d / "main.py").write_text("def handle(action, params, ctx):\n    return 'nope'\n")
    assert run_addon("weird", "x", {})["ok"] is False


# ---------- navigation / url / lookup ----------

def test_navigate_and_menu_presses():
    for t, val in (("navigate", "right"), ("menu", "down")):
        r = c.post("/api/press", json={"action": {"type": t, "direction": val}})
        assert r.json["ok"] is True and r.json["navigate"] == val


def test_url_press():
    r = c.post("/api/press", json={"action": {
        "type": "url", "url": "https://example.com"}})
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
        "action": {"type": "command", "command": "echo 21.5"}})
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
            _make_tarball({"run.sh": "echo hi"}), "main"))
    with pytest.raises(ValueError, match="missing run.sh"):
        install_addon_from_github("https://github.com/o/r", fetcher=lambda o, r, b: (
            _make_tarball({"addon.json": json.dumps({"id": "x", "name": "X"})}), "main"))
    with pytest.raises(ValueError, match="needs an id"):
        install_addon_from_github("https://github.com/o/r", fetcher=lambda o, r, b: (
            _make_tarball({"addon.json": json.dumps({"id": "Bad ID!", "name": "X"}),
                           "run.sh": "echo hi"}), "main"))


def test_install_legacy_python_addon_still_runs(isolated_addons):
    # Addons from before the shell switch (main.py, no run.sh) keep
    # working through the legacy fallback.
    result = install_addon_from_github(
        "https://github.com/o/r",
        fetcher=lambda o, r, b: (_legacy_python_addon_tarball(), "main"))
    assert result["ok"] is True
    r = run_action({"type": "addon", "addon": "test_addon", "action": "hello"})
    assert r["ok"] is True and "hi from test addon" in r["message"]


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
    (d / "main.py").write_text("def handle(a, p, c):\n    return {'ok': True}\n")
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


# ---------- icons ----------

def test_mdi_search_returns_icons(monkeypatch, tmp_path):
    monkeypatch.setattr(appmod, "DATA_DIR", tmp_path)
    r = c.get("/api/icons/mdi/search")
    assert r.status_code == 200
    assert len(r.json["icons"]) > 0
    r = c.get("/api/icons/mdi/search?q=lightbulb")
    assert any("lightbulb" in n for n in r.json["icons"])
