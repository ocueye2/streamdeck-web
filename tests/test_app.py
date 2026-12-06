import sys, json, re
from pathlib import Path
sys.path.insert(0, "..")
from app import app, migrate_config
c = app.test_client()
ROOT = Path(__file__).resolve().parent.parent

def test_health():
    assert c.get("/health").json["ok"] is True

def test_config_roundtrip():
    cfg = c.get("/api/config").json
    assert cfg["version"] == 2
    assert len(cfg["tabs"]) >= 1
    assert c.post("/api/config", json=cfg).json["ok"] is True

def test_default_widgets_are_only_command_and_navigation():
    cfg = json.loads((ROOT / "config.json").read_text())
    widgets = [w for t in cfg["tabs"] for w in t["widgets"]]
    assert {(w["addon"], w["widget"]) for w in widgets} == {
        ("command", "command"), ("navigate", "move_to_tab")}
    assert all(w["addon"] != "homeassistant" for w in widgets)

def test_legacy_config_migrates_to_widgets():
    old = {"columns": 4, "menus": [{"id": "home", "title": "Home", "buttons": [
        {"id": "c1", "label": "Run", "action": {"type": "command", "command": "echo hi"}},
        {"id": "n1", "label": "Next", "action": {"type": "navigate", "direction": "right"}},
        {"id": "ha1", "label": "Light", "action": {"type": "ha", "entity_id": "light.bed"}}
    ]}]}
    cfg = migrate_config(old)
    assert len(cfg["tabs"][0]["widgets"]) == 2
    assert {w["widget"] for w in cfg["tabs"][0]["widgets"]} == {"command", "move_to_tab"}

def test_config_rejects_bad_widget_size(tmp_path, monkeypatch):
    import app as appmod
    monkeypatch.setattr(appmod, "DATA_DIR", tmp_path)
    monkeypatch.setattr(appmod, "CONFIG_FILE", tmp_path / "config.json")
    cfg = c.get("/api/config").json
    cfg["tabs"][0]["widgets"][0]["size"] = {"w": "wide", "h": 1}
    assert c.post("/api/config", json=cfg).status_code == 400
    cfg["tabs"][0]["widgets"][0]["size"] = {"w": 5, "h": 1}
    assert c.post("/api/config", json=cfg).json["ok"] is True

def test_command_press():
    r = c.post("/api/press", json={"action": {"type": "command", "command": "echo hi"}})
    assert r.json["ok"] is True and "hi" in r.json["stdout"]

def test_addon_press():
    r = c.post("/api/press", json={"action": {"type": "addon", "addon": "example_addon", "action": "hello"}})
    assert r.json["ok"] is True

def test_addon_press_with_configured_arguments():
    r = c.post("/api/press", json={"action": {"type": "addon", "addon": "example_addon",
                                              "action": "greet", "params": {"name": "Carson"}}})
    assert r.json["ok"] is True
    assert r.json["message"] == "Hello, Carson!"

def test_iframe_widget_routes():
    assert c.get("/addons/command/").status_code == 200
    assert c.get("/addons/command/widgets").json[0]["id"] == "command"
    page = c.get("/addons/command/widgets/command")
    assert page.status_code == 200
    assert "Run command" in page.text or "Run CLI command" in page.text
    assert c.get("/addons/navigate/widgets/move_to_tab").status_code == 200
    assert c.get("/addons/homeassistant/widgets/light_control").status_code == 200
    assert c.get("/addons/homeassistant/widgets/entity_state").status_code == 200

def test_addon_action_endpoint():
    r = c.post("/addons/command/actions/run", json={"command": "echo widget"})
    assert r.status_code == 200
    assert r.json["ok"] is True
    assert "widget" in r.json["stdout"]


def test_addon_global_settings_api_and_scope_validation(tmp_path, monkeypatch):
    import app as appmod
    monkeypatch.setattr(appmod, "DATA_DIR", tmp_path)
    monkeypatch.setattr(appmod, "ADDON_META_DIR", tmp_path / "addons-meta")
    r = c.get("/api/addons/homeassistant/settings")
    assert r.status_code == 200
    assert {f["name"] for f in r.json["fields"]} == {"ha_url", "ha_token"}
    saved = c.post("/api/addons/homeassistant/settings",
                   json={"ha_url": "http://ha.local:8123", "ha_token": "test-token"})
    assert saved.status_code == 200 and saved.json["ok"] is True
    denied = c.post("/api/addons/command/settings",
                    json={"command": "echo unsafe"})
    assert denied.status_code == 400

def test_index_is_iframe_dashboard():
    html = c.get("/").text
    assert 'id="grid"' in html
    assert 'id="addonList"' in html
    assert 'iframe' in html
    assert 'id="settingsDialog"' in html
    assert 'id="globalTab"' in html
    assert 'id="localTab"' in html

def test_health_reports_version():
    assert c.get("/health").json["version"] == (ROOT / "VERSION").read_text().strip()

def test_desktop_version_matches():
    desktop = (ROOT / "appimage" / "streamdeck-web.desktop").read_text()
    m = re.search(r"^X-AppImage-Version=(.+)$", desktop, re.M)
    assert m and m.group(1).strip() == (ROOT / "VERSION").read_text().strip()

def test_appimage_update_info():
    build = (ROOT / "appimage" / "build-appimage.sh").read_text()
    assert "gh-releases-zsync|ocueye2|streamdeck-web|latest|" in build
    assert "StreamDeck-Web-${VERSION}-x86_64.AppImage" in build
    assert "VERSION" in (ROOT / "appimage" / "streamdeck-web.spec").read_text()
