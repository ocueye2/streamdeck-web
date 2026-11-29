import sys, json
sys.path.insert(0, "..")
from app import app
c = app.test_client()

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
