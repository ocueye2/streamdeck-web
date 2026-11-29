#!/usr/bin/env python3
"""
StreamDeck Web — a web-based Stream Deck.
Server runs on the device you control; UI runs on any tablet/phone/browser.

Run:  HA_URL=http://homeassistant.local:8123 HA_TOKEN=xxx python3 app.py
      (HA_* optional — HA buttons show as unconfigured without them)
      python3 app.py --port 8120 --host 0.0.0.0
Config: config.json in this folder. Addons: addons/<id>/addon.json + main.py
"""
import json, os, shutil, subprocess, sys, importlib.util
from pathlib import Path
from flask import Flask, jsonify, request, render_template, send_from_directory

# --- paths: normal run vs frozen (PyInstaller / AppImage) ---
# An AppImage is read-only when mounted, so writable data (config.json,
# addons) must live outside it. A frozen build uses ~/.config/streamdeck-web
# (or $STREAMDECK_DATA_DIR); a plain `python3 app.py` run is unchanged.
def _resource_base():
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).parent

def _data_dir():
    override = os.environ.get("STREAMDECK_DATA_DIR", "").strip()
    if override:
        return Path(override)
    if getattr(sys, "frozen", False):
        return (Path(os.environ.get("XDG_CONFIG_HOME", "")) or Path.home() / ".config") / "streamdeck-web"
    return Path(__file__).parent

BASE = _resource_base()
DATA_DIR = _data_dir()
CONFIG_FILE = DATA_DIR / "config.json"
ADDONS_DIR = DATA_DIR / "addons"
DEFAULT_CONFIG = BASE / "config.json"
DEFAULT_ADDONS = BASE / "addons"

def _seed_data_dir():
    # First run of a frozen build: copy the bundled defaults so the user
    # starts with the Home/Lights/Media menus and the example addon.
    if not getattr(sys, "frozen", False):
        return
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        if not CONFIG_FILE.exists() and DEFAULT_CONFIG.exists():
            CONFIG_FILE.write_text(DEFAULT_CONFIG.read_text())
        if DEFAULT_ADDONS.exists():
            for d in sorted(DEFAULT_ADDONS.iterdir()):
                dest = ADDONS_DIR / d.name
                if d.is_dir() and not dest.exists():
                    shutil.copytree(d, dest)
    except Exception:
        pass

_seed_data_dir()

app = Flask(__name__, template_folder=str(BASE / "templates"),
            static_folder=str(BASE / "static"))

# ---------- config ----------
def load_config():
    if CONFIG_FILE.exists():
        return json.loads(CONFIG_FILE.read_text())
    if DEFAULT_CONFIG.exists() and DEFAULT_CONFIG != CONFIG_FILE:
        return json.loads(DEFAULT_CONFIG.read_text())
    return {"columns": 4, "menus": []}

def save_config(cfg):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2))

# ---------- addons ----------
def load_addons():
    out = []
    if not ADDONS_DIR.exists():
        return out
    for d in sorted(ADDONS_DIR.iterdir()):
        if not d.is_dir():
            continue
        mf = d / "addon.json"
        if not mf.exists():
            continue
        try:
            meta = json.loads(mf.read_text())
            meta["_path"] = str(d)
            out.append(meta)
        except Exception as e:
            out.append({"id": d.name, "name": d.name, "error": str(e)})
    return out

def run_addon(addon_id, action, params):
    d = ADDONS_DIR / addon_id
    main = d / "main.py"
    if not main.exists():
        return {"ok": False, "error": f"addon {addon_id} has no main.py"}
    spec = importlib.util.spec_from_file_location(f"addon_{addon_id}", main)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if not hasattr(mod, "handle"):
        return {"ok": False, "error": f"addon {addon_id} has no handle()"}
    ctx = {"ha_url": os.environ.get("HA_URL", ""),
           "ha_token": os.environ.get("HA_TOKEN", ""),
           "base": str(DATA_DIR)}
    return mod.handle(action, params or {}, ctx)

# ---------- Home Assistant (server-side only: token never leaves this process) ----------
def ha_call(service_domain, service, data):
    import urllib.request
    url = os.environ.get("HA_URL", "").rstrip("/")
    token = os.environ.get("HA_TOKEN", "")
    if not url or not token:
        return {"ok": False, "error": "Home Assistant not configured — set HA_URL and HA_TOKEN env vars on the server"}
    req = urllib.request.Request(
        f"{url}/api/services/{service_domain}/{service}",
        data=json.dumps(data or {}).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return {"ok": True, "result": json.loads(r.read() or b"[]")}
    except Exception as e:
        return {"ok": False, "error": str(e)}

def ha_state(entity_id=None):
    import urllib.request
    url = os.environ.get("HA_URL", "").rstrip("/")
    token = os.environ.get("HA_TOKEN", "")
    if not url or not token:
        return {"ok": False, "error": "Home Assistant not configured"}
    path = f"/api/states/{entity_id}" if entity_id else "/api/states"
    req = urllib.request.Request(f"{url}{path}",
        headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return {"ok": True, "result": json.loads(r.read() or b"[]")}
    except Exception as e:
        return {"ok": False, "error": str(e)}

# ---------- actions ----------
def run_action(action):
    t = (action or {}).get("type")
    if t == "command":
        cmd = action.get("command", "")
        if not cmd.strip():
            return {"ok": False, "error": "empty command"}
        try:
            p = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=30)
            return {"ok": p.returncode == 0, "returncode": p.returncode,
                    "stdout": p.stdout[-2000:], "stderr": p.stderr[-2000:]}
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": "command timed out after 30s"}
        except Exception as e:
            return {"ok": False, "error": str(e)}
    if t == "ha":
        domain = action.get("domain", "light")
        service = action.get("service", "toggle")
        data = dict(action.get("data") or {})
        if action.get("entity_id"):
            data["entity_id"] = action["entity_id"]
        return ha_call(domain, service, data)
    if t == "ha_scene":
        return ha_call("scene", "turn_on", {"entity_id": action.get("entity_id", "")})
    if t == "ha_script":
        return ha_call("script", action.get("entity_id", "").split(".")[-1] if action.get("entity_id") else "turn_on",
                       {"entity_id": action.get("entity_id", "")}) if False else ha_call("script", "turn_on", {"entity_id": action.get("entity_id", "")})
    if t == "addon":
        return run_addon(action.get("addon", ""), action.get("action", ""), action.get("params"))
    if t in ("navigate", "menu"):
        return {"ok": True, "navigate": action.get("target") or action.get("direction")}
    if t == "url":
        return {"ok": True, "open_url": action.get("url")}
    return {"ok": False, "error": f"unknown action type: {t}"}

# ---------- routes ----------
@app.route("/")
def index():
    return render_template("index.html")

@app.route("/api/config")
def get_config():
    return jsonify(load_config())

@app.route("/api/config", methods=["POST"])
def set_config():
    cfg = request.get_json(force=True)
    if not isinstance(cfg, dict) or "menus" not in cfg:
        return jsonify({"ok": False, "error": "config must have 'menus'"}), 400
    save_config(cfg)
    return jsonify({"ok": True})

@app.route("/api/press", methods=["POST"])
def press():
    body = request.get_json(force=True) or {}
    action = body.get("action") or {}
    # also allow lookup by menu/button id from config
    if not action and body.get("menu_id") is not None:
        cfg = load_config()
        for m in cfg.get("menus", []):
            if m.get("id") == body["menu_id"]:
                for b in m.get("buttons", []):
                    if b.get("id") == body.get("button_id"):
                        action = b.get("action") or {}
    return jsonify(run_action(action))

@app.route("/api/addons")
def get_addons():
    return jsonify(load_addons())

@app.route("/api/ha/state")
def get_ha_state():
    return jsonify(ha_state(request.args.get("entity_id")))

@app.route("/api/ha/configured")
def ha_configured():
    return jsonify({"configured": bool(os.environ.get("HA_URL") and os.environ.get("HA_TOKEN")),
                    "url": os.environ.get("HA_URL", "")})

@app.route("/health")
def health():
    return jsonify({"ok": True, "menus": len(load_config().get("menus", [])),
                    "addons": len(load_addons())})

if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8120")))
    a = p.parse_args()
    print(f"StreamDeck Web on http://{a.host}:{a.port}  (open this from your tablet)")
    print(f"Config/addons: {DATA_DIR}")
    print(f"HA configured: {bool(os.environ.get('HA_URL') and os.environ.get('HA_TOKEN'))}")
    app.run(host=a.host, port=a.port, debug=False)
