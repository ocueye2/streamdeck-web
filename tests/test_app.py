import sys, json, re
from pathlib import Path
sys.path.insert(0, "..")
from app import app
c = app.test_client()
ROOT = Path(__file__).resolve().parent.parent

def test_health():
    assert c.get("/health").json["ok"] is True

def test_config_roundtrip():
    cfg = c.get("/api/config").json
    assert len(cfg["menus"]) >= 3
    assert cfg["menus"][0]["title"] == "Home"
    assert c.post("/api/config", json=cfg).json["ok"] is True

def test_command_press():
    r = c.post("/api/press", json={"action": {"type": "command", "command": "echo hi"}})
    assert r.json["ok"] is True and "hi" in r.json["stdout"]

def test_addon_press():
    r = c.post("/api/press", json={"action": {"type": "addon", "addon": "example_addon", "action": "hello"}})
    assert r.json["ok"] is True

def test_ha_unconfigured():
    r = c.post("/api/press", json={"action": {"type": "ha", "domain": "light", "service": "toggle", "entity_id": "light.bed"}})
    assert r.json["ok"] is False  # no HA_URL/HA_TOKEN in test env

def test_navigate_press():
    r = c.post("/api/press", json={"action": {"type": "navigate", "direction": "right"}})
    assert r.json["navigate"] == "right"

def test_index_loads():
    assert c.get("/").status_code == 200

def test_version_file_is_semver():
    assert re.fullmatch(r"\d+\.\d+\.\d+", (ROOT / "VERSION").read_text().strip())

def test_health_reports_version():
    assert c.get("/health").json["version"] == (ROOT / "VERSION").read_text().strip()

def test_desktop_version_matches():
    desktop = (ROOT / "appimage" / "streamdeck-web.desktop").read_text()
    m = re.search(r"^X-AppImage-Version=(.+)$", desktop, re.M)
    assert m and m.group(1).strip() == (ROOT / "VERSION").read_text().strip()

def test_appimage_update_info():
    # Shelly (CachyOS) discovers updates from the embedded update info +
    # the versioned filename; the PyInstaller spec must bundle VERSION.
    build = (ROOT / "appimage" / "build-appimage.sh").read_text()
    assert "gh-releases-zsync|ocueye2|streamdeck-web|latest|" in build
    assert "StreamDeck-Web-${VERSION}-x86_64.AppImage" in build
    assert "VERSION" in (ROOT / "appimage" / "streamdeck-web.spec").read_text()
