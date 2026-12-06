#!/usr/bin/env python3
"""
StreamDeck Web — a web-based Stream Deck.
Server runs on the device you control; UI runs on any tablet/phone/browser.

Run:  python3 app.py --port 8120 --host 0.0.0.0
Config: config.json in this folder. Addons: addons/<id>/addon.json + main.py
Every command is an addon, and addons are Python. A button configures
an addon's arguments in the web UI; when pressed, the addon's run()
runs with those arguments, and whatever it returns goes on the button
as its result. The addon's icon() returns the button's icon as HTML,
so a button can show live state (a temperature, a light's on/off) as
its icon. The core knows nothing about any specific service — Home
Assistant, for example, is just the bundled `homeassistant` addon, and
even "run a shell command", "go to a menu" and "open a URL" are addons
(`command`, `navigate`, `url`).
"""
import io, json, os, re, shutil, sys, tarfile, tempfile, importlib.util, uuid, html
import urllib.request, urllib.error
from pathlib import Path
from flask import Flask, Blueprint, jsonify, request, render_template, send_from_directory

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
ADDON_META_DIR = DATA_DIR / "addons-meta"  # per-addon install source + settings (survives reinstalls)
ICON_CACHE_DIR = DATA_DIR / "icons" / "mdi"  # cached Material Design Icons SVGs
ICON_UPLOAD_DIR = DATA_DIR / "icons" / "uploads"  # per-button icon images
BG_UPLOAD_DIR = DATA_DIR / "backgrounds"  # background images
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
UPLOAD_EXTS = {"png", "jpg", "jpeg", "gif", "webp", "svg"}
UPLOAD_NAME_RE = re.compile(r"^[0-9a-f-]+\.(png|jpe?g|gif|webp|svg)$")
DEFAULT_CONFIG = BASE / "config.json"
DEFAULT_ADDONS = BASE / "addons"

def _app_version():
    """Release version, from the VERSION file next to the app (bundled
    into the AppImage by the PyInstaller spec). Shelly on CachyOS compares
    this — via the desktop file's X-AppImage-Version= — against GitHub
    releases to offer updates, so bump VERSION (and the desktop file) to
    release."""
    for candidate in (BASE / "VERSION", Path(__file__).parent / "VERSION"):
        try:
            v = candidate.read_text().strip()
            if v:
                return v
        except Exception:
            pass
    return "0.0.0-dev"

VERSION = _app_version()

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
def migrate_action(a):
    # Old action shapes become calls to the addon that now owns them, so
    # configs written before the move keep working. (The editor only
    # writes addon calls since 2.0; the server stores actions in their
    # canonical form on save.)
    t = (a or {}).get("type")
    if t == "ha":
        params = {"domain": a.get("domain", "light"), "service": a.get("service", "toggle"),
                  "entity_id": a.get("entity_id", "")}
        if a.get("data"):
            params["data"] = a["data"]
        return {"type": "addon", "addon": "homeassistant", "action": "service", "params": params}
    if t == "ha_scene":
        return {"type": "addon", "addon": "homeassistant", "action": "scene",
                "params": {"entity_id": a.get("entity_id", "")}}
    if t == "ha_script":
        return {"type": "addon", "addon": "homeassistant", "action": "script",
                "params": {"entity_id": a.get("entity_id", "")}}
    if t == "command":
        return {"type": "addon", "addon": "command", "action": "run",
                "params": {"command": a.get("command", "")}}
    if t in ("navigate", "menu"):
        return {"type": "addon", "addon": "navigate", "action": "go",
                "params": {"direction": a.get("target") or a.get("direction", "")}}
    if t == "url":
        return {"type": "addon", "addon": "url", "action": "open",
                "params": {"url": a.get("url", "")}}
    if t == "run_tests":
        return {"type": "addon", "addon": "tests", "action": "run",
                "params": {"path": a.get("path", "tests")}}
    return a

def migrate_config(cfg):
    """Convert the old menu/button layout to the iframe widget layout."""
    if not isinstance(cfg, dict):
        cfg = {}
    if cfg.get("version") == 2 and isinstance(cfg.get("tabs"), list):
        cfg.setdefault("theme", "dark")
        return cfg
    tabs = []
    for menu in cfg.get("menus", []):
        tab = {"id": menu.get("id") or str(uuid.uuid4()),
               "name": menu.get("title") or "Home", "icon": menu.get("icon") or "grid",
               "widgets": []}
        for button in menu.get("buttons", []):
            action = migrate_action(button.get("action") or {})
            if action.get("type") != "addon":
                continue
            addon = action.get("addon")
            if addon == "command":
                wid = "command"
                settings = {"command": (action.get("params") or {}).get("command", "")}
            elif addon == "navigate":
                wid = "move_to_tab"
                settings = {}
            else:
                continue
            tab["widgets"].append({
                "id": button.get("id") or str(uuid.uuid4()),
                "addon": addon, "widget": wid,
                "title": button.get("label") or wid.replace("_", " ").title(),
                "icon": button.get("icon") or "",
                "size": {"w": 1, "h": 1}, "settings": settings
            })
        tabs.append(tab)
    if not tabs:
        tabs = [{"id": "home", "name": "Home", "icon": "house", "widgets": []}]
    return {"version": 2, "theme": "dark", "tabs": tabs,
            "legacy": {"columns": cfg.get("columns", 4),
                       "background_image": cfg.get("background_image", "")}}

def load_config():
    if CONFIG_FILE.exists():
        return migrate_config(json.loads(CONFIG_FILE.read_text()))
    if DEFAULT_CONFIG.exists() and DEFAULT_CONFIG != CONFIG_FILE:
        return migrate_config(json.loads(DEFAULT_CONFIG.read_text()))
    return {"version": 2, "theme": "dark",
            "tabs": [{"id": "home", "name": "Home", "icon": "house", "widgets": []}]}

def save_config(cfg):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2))

def _display_result(r):
    """The one short line from an action result that goes on the button:
    an explicit `result`, else `message`, else the first line of stdout.
    Returns None when there is nothing worth showing (so a silent script
    leaves the button's previous result alone)."""
    if not isinstance(r, dict) or not r.get("ok"):
        return None
    txt = r.get("result") or r.get("message") or ""
    if not txt and r.get("stdout"):
        lines = [ln.strip() for ln in str(r["stdout"]).splitlines() if ln.strip()]
        txt = lines[0] if lines else ""
    txt = str(txt).strip().splitlines()[0] if str(txt).strip() else ""
    return txt[:120] or None


# ---------- addons ----------
def addon_meta(addon_id):
    f = ADDON_META_DIR / f"{addon_id}.json"
    if f.exists():
        try:
            return json.loads(f.read_text())
        except Exception:
            return {}
    return {}

def save_addon_meta(addon_id, meta):
    ADDON_META_DIR.mkdir(parents=True, exist_ok=True)
    (ADDON_META_DIR / f"{addon_id}.json").write_text(json.dumps(meta, indent=2))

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
            src = addon_meta(meta.get("id", d.name)).get("source")
            if src:
                meta["source"] = src
            if meta.get("settings"):
                meta["has_settings"] = True
            # Normalise each action's argument spec to `args`: a list of
            # {name, label, type, default, placeholder, help}. Older
            # addon.json files used `params` for that list — accept it.
            for act in meta.get("actions") or []:
                if not isinstance(act, dict):
                    continue
                spec = act.get("args")
                if not isinstance(spec, list):
                    legacy = act.get("params")
                    spec = legacy if isinstance(legacy, list) else []
                act["args"] = [f for f in spec
                               if isinstance(f, dict) and f.get("name")]
            out.append(meta)
        except Exception as e:
            out.append({"id": d.name, "name": d.name, "error": str(e)})
    return out

def _addon_action_spec(addon_id, action):
    for a in load_addons():
        if a.get("id") == addon_id:
            for act in a.get("actions") or []:
                if isinstance(act, dict) and act.get("id") == action:
                    return act
    return None


# ---------- Python addons ----------
# An addon is addons/<id>/addon.json + main.py. main.py defines:
#   icon(action, args, settings) -> HTML for the button's icon
#   run(action, args, settings)  -> what happens when the button is pressed
# `args` is the button's configured arguments (defaults filled in, `json`
# args parsed); `settings` is the addon's saved settings. run() returns
# a string (shown on the button and in the toast) or a dict:
#   {"ok": bool, "message": str, "result": str, "error": str,
#    "navigate": "up"|"down"|"left"|"right", "open_url": "https://…"}
# icon() returns an HTML string for the button's icon, or "" to fall back
# to the button's emoji icon. Either function raising is a failed press
# (or a missing icon), never a 500 — addons are user code, they crash.
# A button can also carry an uploaded image as its icon (`icon_image`,
# an /uploads/icon/… URL from POST /api/upload) — that wins over
# icon(), which wins over the emoji.

_ADDON_MODULE_PREFIX = "sdw_addon_"


def _load_addon_module(addon_id):
    """Import an addon's main.py fresh, so editing an addon takes effect
    without restarting the server. The module is re-imported under a
    fixed name (the old copy dropped first) rather than accumulating a
    new module object per press."""
    d = ADDONS_DIR / addon_id
    main = d / "main.py"
    if not main.is_file():
        raise ValueError(f"addon {addon_id} has no main.py")
    name = _ADDON_MODULE_PREFIX + addon_id.replace("-", "_")
    sys.modules.pop(name, None)
    spec = importlib.util.spec_from_file_location(name, main, submodule_search_locations=[str(d)])
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _fill_addon_args(addon_id, action, params):
    """The button's arguments with the spec's defaults filled in.
    `json`-typed args arrive as parsed values (the editor sends a JSON
    string), so the addon gets a dict, not text."""
    spec = _addon_action_spec(addon_id, action)
    out = {}
    for f in (spec.get("args") or []) if spec else []:
        val = (params or {}).get(f["name"], f.get("default", ""))
        if f.get("type") == "json" and isinstance(val, str) and val.strip():
            try:
                val = json.loads(val)
            except Exception:
                pass  # the addon sees the raw string and can report it
        out[f["name"]] = val
    for name, val in (params or {}).items():
        out.setdefault(name, val)
    return out


def _addon_settings(addon_id):
    return addon_meta(addon_id).get("settings", {}) or {}


def _normalise_addon_result(result):
    """A run() return value into the standard result dict. A plain
    string is the simple case — it is the message and the button result.
    A dict is honoured as-is (ok / message / result / error / navigate /
    open_url); anything else is an addon bug."""
    if isinstance(result, str):
        r = {"ok": True, "message": result}
        disp = _display_result(r)
        if disp:
            r["result"] = disp
        return r
    if isinstance(result, dict):
        r = dict(result)
        r.setdefault("ok", True)
        if r.get("ok") and "result" not in r:
            disp = _display_result(r)
            if disp:
                r["result"] = disp
        return r
    return {"ok": False,
            "error": f"addon returned {type(result).__name__}, expected a string or a dict"}


def run_addon(addon_id, action, params):
    if not ADDON_ID_RE.match(addon_id or ""):
        return {"ok": False, "error": f"bad addon id: {addon_id}"}
    if not (ADDONS_DIR / addon_id).is_dir():
        return {"ok": False, "error": f"addon {addon_id} is not installed"}
    if _addon_action_spec(addon_id, action) is None:
        return {"ok": False, "error": f"unknown action: {action} for addon {addon_id}"}
    try:
        mod = _load_addon_module(addon_id)
    except Exception as e:
        return {"ok": False, "error": f"addon {addon_id} failed to load: {e}"}
    if not hasattr(mod, "run"):
        return {"ok": False, "error": f"addon {addon_id} has no run()"}
    try:
        result = mod.run(action, _fill_addon_args(addon_id, action, params),
                         _addon_settings(addon_id))
    except Exception as e:
        return {"ok": False, "error": f"addon {addon_id} crashed: {e}"}
    return _normalise_addon_result(result)


def addon_icon(addon_id, action, params):
    """The addon's icon() as HTML for one button, or "" when the addon
    has no icon, returns nothing usable, or fails — the frontend falls
    back to the button's emoji icon. Never raises."""
    try:
        if _addon_action_spec(addon_id, action) is None:
            return ""
        mod = _load_addon_module(addon_id)
        if not hasattr(mod, "icon"):
            return ""
        html = mod.icon(action, _fill_addon_args(addon_id, action, params),
                        _addon_settings(addon_id))
        return html if isinstance(html, str) else ""
    except Exception:
        return ""


# ---------- actions ----------
def run_action(action):
    # Buttons saved by the editor use legacy action types; migrate them
    # here (as well as on config load/save) so a button works the moment
    # it is created, not only after a page reload.
    action = migrate_action(action)
    t = (action or {}).get("type")
    if t == "addon":
        return run_addon(action.get("addon", ""), action.get("action", ""),
                         action.get("params"))
    return {"ok": False, "error": f"unknown action type: {t}"}


# ---------- HTTP helper (GitHub installs + icon downloads) ----------
def _http_bytes(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": "StreamDeck-Web/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            if r.status != 200:
                raise ValueError(f"download failed ({r.status})")
            return r.read()
    except urllib.error.HTTPError as e:
        raise ValueError(f"download failed ({e.code})")
    except ValueError:
        raise
    except Exception as e:
        raise ValueError(f"could not reach {url}: {e}")

# ---------- installing addons from GitHub (HACS-style) ----------
ADDON_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
MAX_ADDON_TARBALL = 10 * 1024 * 1024
MAX_ADDON_FILES = 500
MAX_ADDON_TOTAL = 20 * 1024 * 1024

def parse_github_addon_url(url):
    """Accept: https://github.com/owner/repo[.git], .../tree/<branch>/<folder>,
    owner/repo, owner/repo@branch. Returns {owner, repo, branch, subpath}."""
    u = (url or "").strip()
    if u.endswith(".git"):
        u = u[:-4]
    u = u.rstrip("/")
    m = re.match(r"^(?:https?://)?(?:www\.)?github\.com/([^/]+)/([^/#?]+)"
                 r"(?:/tree/([^/]+)(?:/(.+))?)?$", u)
    if m:
        owner, repo, branch, sub = m.groups()
        return {"owner": owner, "repo": repo, "branch": branch,
                "subpath": (sub or "").strip("/")}
    m = re.match(r"^([^/\s]+)/([^/\s@#]+)(?:@([^/\s]+))?$", u)
    if m:
        owner, repo, branch = m.groups()
        return {"owner": owner, "repo": repo, "branch": branch, "subpath": ""}
    raise ValueError("Give a GitHub repo, e.g. https://github.com/owner/repo or "
                     "owner/repo (or .../tree/<branch>/<folder> for an addon in a subfolder)")
    # (owner/repo chars are checked by the download step failing loudly;
    # the regexes above already reject spaces and extra slashes.)

def github_default_branch(owner, repo):
    try:
        info = json.loads(_http_bytes(f"https://api.github.com/repos/{owner}/{repo}"))
        return info.get("default_branch") or "main"
    except Exception:
        return None

def download_github_tarball(owner, repo, branch):
    """Returns (tarball bytes, branch used). Tries the default branch, then main/master."""
    if branch:
        return _http_bytes(f"https://codeload.github.com/{owner}/{repo}/tar.gz/refs/heads/{branch}"), branch
    branches = []
    for b in [github_default_branch(owner, repo), "main", "master"]:
        if b and b not in branches:
            branches.append(b)
    last_err = None
    for b in branches:
        try:
            return _http_bytes(f"https://codeload.github.com/{owner}/{repo}/tar.gz/refs/heads/{b}"), b
        except ValueError as e:
            last_err = e
    raise ValueError(f"could not download {owner}/{repo} ({last_err})")

def _find_addon_root(top):
    if (top / "addon.json").is_file():
        return top
    candidates = []
    for sub in sorted(p for p in top.iterdir() if p.is_dir()):
        if (sub / "addon.json").is_file():
            candidates.append(sub)
        for sub2 in sorted(p for p in sub.iterdir() if p.is_dir()):
            if (sub2 / "addon.json").is_file():
                candidates.append(sub2)
    if len(candidates) == 1:
        return candidates[0]
    if not candidates:
        raise ValueError("no addon.json found — the repo (or folder) must contain addon.json + main.py")
    raise ValueError("several addons found (" + ", ".join(c.name for c in candidates) +
                     ") — link the exact folder, e.g. .../tree/<branch>/<folder>")

def _extract_addon_tarball(data):
    if len(data) > MAX_ADDON_TARBALL:
        raise ValueError("addon download too large (>10 MB)")
    tmp = Path(tempfile.mkdtemp(prefix="sdw-addon-"))
    try:
        total, count = 0, 0
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tf:
            for member in tf.getmembers():
                if member.issym() or member.islnk():
                    raise ValueError("addon archive contains links, refusing")
                total += member.size
                count += 1
                if count > MAX_ADDON_FILES or total > MAX_ADDON_TOTAL:
                    raise ValueError("addon archive too large")
            tf.extractall(tmp, filter="data")
        tops = [p for p in tmp.iterdir() if p.is_dir()]
        if len(tops) != 1:
            raise ValueError("unexpected addon archive layout")
        return tmp, tops[0]
    except (tarfile.TarError, OSError) as e:
        shutil.rmtree(tmp, ignore_errors=True)
        raise ValueError(f"could not unpack addon: {e}")

def validate_addon_dir(d):
    try:
        meta = json.loads((d / "addon.json").read_text())
    except Exception as e:
        raise ValueError(f"addon.json is not valid JSON: {e}")
    if not isinstance(meta, dict):
        raise ValueError("addon.json must be an object")
    aid = meta.get("id", "")
    if not isinstance(aid, str) or not ADDON_ID_RE.match(aid):
        raise ValueError("addon.json needs an id like 'my_addon' (lowercase letters, digits, _ or -)")
    if not meta.get("name"):
        raise ValueError("addon.json needs a name")
    if not (d / "main.py").is_file():
        raise ValueError("addon is missing main.py — a Python addon needs addon.json + main.py")
    return meta

def install_addon_from_github(url, fetcher=None):
    """Install (or update) an addon from a GitHub repo URL. Only install
    addons from repos you trust — addon code runs on this server."""
    spec = parse_github_addon_url(url)
    owner, repo = spec["owner"], spec["repo"]
    if fetcher is None:
        data, branch = download_github_tarball(owner, repo, spec["branch"])
    else:
        data, branch = fetcher(owner, repo, spec["branch"])
    tmp, top = _extract_addon_tarball(data)
    try:
        if spec["subpath"]:
            root = top / spec["subpath"]
            if not root.is_dir():
                raise ValueError(f"folder '{spec['subpath']}' not found in {owner}/{repo}")
            root = _find_addon_root(root)
        else:
            root = _find_addon_root(top)
        meta = validate_addon_dir(root)
        aid = meta["id"]
        ADDONS_DIR.mkdir(parents=True, exist_ok=True)
        dest = ADDONS_DIR / aid
        updated = dest.exists()
        stage = ADDONS_DIR / f".{aid}.installing"
        if stage.exists():
            shutil.rmtree(stage)
        shutil.copytree(root, stage, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".git"))
        if updated:
            shutil.rmtree(dest)
        shutil.move(str(stage), str(dest))
        m = addon_meta(aid)
        m["source"] = {"github": f"{owner}/{repo}", "branch": branch,
                       "subpath": spec["subpath"], "url": url}
        save_addon_meta(aid, m)
        return {"ok": True, "addon": meta, "updated": updated}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def remove_addon(addon_id):
    if not ADDON_ID_RE.match(addon_id or ""):
        raise ValueError("bad addon id")
    dest = ADDONS_DIR / addon_id
    if not dest.is_dir() or dest.resolve().parent != ADDONS_DIR.resolve():
        raise ValueError("addon not found")
    shutil.rmtree(dest)
    mf = ADDON_META_DIR / f"{addon_id}.json"
    if mf.exists():
        mf.unlink()
    return {"ok": True}

def reinstall_addon(addon_id):
    m = addon_meta(addon_id)
    src = m.get("source") or {}
    if not src.get("github"):
        raise ValueError("this addon was not installed from GitHub, so it cannot be "
                         "updated from a repo — remove it and install again from a URL")
    url = "https://github.com/" + src["github"]
    if src.get("subpath"):
        url += f"/tree/{src.get('branch') or 'main'}/{src['subpath']}"
    elif src.get("branch"):
        url += f"/tree/{src['branch']}"
    return install_addon_from_github(url)

# ---------- Home Assistant icons (Material Design Icons, the set HA uses) ----------
MDI_VERSION = "7.4.47"  # latest @mdi/svg, verified 2026-11-29
MDI_META_URL = f"https://cdn.jsdelivr.net/npm/@mdi/svg@{MDI_VERSION}/meta.json"
MDI_SVG_URL = f"https://cdn.jsdelivr.net/npm/@mdi/svg@{MDI_VERSION}/svg/{{name}}.svg"
MDI_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
MDI_FALLBACK_ICONS = ["lightbulb", "lightbulb-on", "lightbulb-off", "power", "lamp",
    "ceiling-light", "fan", "thermostat", "thermometer", "lock", "lock-open", "door",
    "door-open", "window-open", "motion-sensor", "camera", "video", "speaker",
    "volume-high", "volume-off", "play", "pause", "skip-next", "television", "music",
    "cast", "wifi", "bluetooth", "battery", "plug", "coffee", "home", "home-automation",
    "garage", "car", "weather-sunny", "weather-night", "sun", "moon", "star", "heart",
    "bell", "bell-ring", "timer", "clock", "calendar", "cog", "wrench", "plus", "minus",
    "check", "close", "arrow-up", "arrow-down", "arrow-left", "arrow-right", "magnify",
    "robot", "vacuum", "air-conditioner", "water", "fire", "snowflake", "leaf",
    "shield", "key", "eye", "eye-off", "nas", "server", "gamepad", "headphones"]

def mdi_icon_names():
    cache = DATA_DIR / "icons" / "mdi-meta.json"
    if cache.exists():
        try:
            names = json.loads(cache.read_text())
            if isinstance(names, list) and names:
                return names
        except Exception:
            pass
    try:
        meta = json.loads(_http_bytes(MDI_META_URL))
        names = sorted({item["name"] for item in meta
                        if isinstance(item, dict) and item.get("name")})
        if names:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(names))
            return names
    except Exception:
        pass
    return list(MDI_FALLBACK_ICONS)

# ---------- image uploads (button icons + background) ----------
def _sniff_image(data):
    """The image format the bytes actually are (png/jpg/gif/webp/svg),
    or None when they are not an image at all. The saved file is named
    after what the bytes are, never after what the upload claimed."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if b"<svg" in data[:1024].lower():
        return "svg"
    return None

def save_upload(storage, kind):
    """Store an uploaded image; returns its URL path. `kind` is 'icon'
    (a button's icon) or 'background' (the deck's background image).
    The filename is a fresh UUID — nothing from the upload is trusted
    for the name — and the file is only kept when its bytes really are
    an image of a supported type."""
    if kind not in ("icon", "background"):
        raise ValueError("unknown upload kind")
    if storage is None or not getattr(storage, "filename", ""):
        raise ValueError("no file uploaded")
    ext = Path(storage.filename).suffix.lower().lstrip(".")
    if ext not in UPLOAD_EXTS:
        raise ValueError("only image files (png, jpg, gif, webp, svg) can be uploaded")
    data = storage.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError("image too large (max 5 MB)")
    if not data:
        raise ValueError("empty file")
    real = _sniff_image(data)
    if real is None:
        raise ValueError("that file is not an image")
    name = f"{uuid.uuid4()}.{real}"
    dest_dir = ICON_UPLOAD_DIR if kind == "icon" else BG_UPLOAD_DIR
    dest_dir.mkdir(parents=True, exist_ok=True)
    (dest_dir / name).write_bytes(data)
    return f"/uploads/{kind}/{name}"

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
    if not isinstance(cfg, dict) or not isinstance(cfg.get("tabs"), list):
        return jsonify({"ok": False, "error": "config must contain a tabs list"}), 400
    for tab in cfg["tabs"]:
        if not isinstance(tab, dict) or not isinstance(tab.get("widgets", []), list):
            return jsonify({"ok": False, "error": "each tab must contain a widgets list"}), 400
        for widget in tab.get("widgets", []):
            if not isinstance(widget, dict) or not ADDON_ID_RE.match(str(widget.get("addon", ""))):
                return jsonify({"ok": False, "error": "invalid widget addon"}), 400
            if not ADDON_ID_RE.match(str(widget.get("widget", ""))):
                return jsonify({"ok": False, "error": "invalid widget id"}), 400
            size = widget.get("size") or {}
            try:
                width, height = int(size.get("w", 1)), int(size.get("h", 1))
            except (TypeError, ValueError):
                return jsonify({"ok": False, "error": "invalid widget size"}), 400
            if width not in range(1, 5) or height not in range(1, 4):
                return jsonify({"ok": False, "error": "invalid widget size"}), 400
    cfg["version"] = 2
    cfg.setdefault("theme", "dark")
    save_config(cfg)
    return jsonify({"ok": True})

@app.route("/api/press", methods=["POST"])
def press():
    body = request.get_json(force=True) or {}
    action = body.get("action") or {}
    # also allow lookup by menu/button id from config
    target = None
    if not action and body.get("menu_id") is not None:
        cfg = load_config()
        for m in cfg.get("menus", []):
            if m.get("id") == body["menu_id"]:
                for b in m.get("buttons", []):
                    if b.get("id") == body.get("button_id"):
                        action = b.get("action") or {}
                        target = (cfg, b)
    result = run_action(action)
    if target is not None:
        # A result the action printed goes on the button itself, so the
        # deck shows live state (a temperature, a song, a test summary)
        # until the button is pressed again.
        disp = _display_result(result)
        if disp:
            cfg, b = target
            b["result"] = disp
            save_config(cfg)
    return jsonify(result)

@app.route("/api/addons/<addon_id>/settings", methods=["GET", "POST"])
def addon_settings_api(addon_id):
    if not ADDON_ID_RE.match(addon_id or ""):
        return jsonify({"ok": False, "error": "invalid addon id"}), 400
    addon = next((a for a in load_addons() if a.get("id") == addon_id), None)
    if not addon:
        return jsonify({"ok": False, "error": "addon not found"}), 404
    current = _addon_settings(addon_id)
    if request.method == "GET":
        return jsonify({"settings": current})
    body = request.get_json(silent=True) or {}
    values = body.get("settings")
    if not isinstance(values, dict):
        return jsonify({"ok": False, "error": "settings must be an object"}), 400
    fields = addon.get("settings") or []
    allowed = {f.get("name"): f for f in fields if isinstance(f, dict) and f.get("name") and f.get("scope", "global") == "global"}
    clean = {}
    for name, value in values.items():
        if name not in allowed:
            return jsonify({"ok": False, "error": f"unknown setting: {name}"}), 400
        spec = allowed[name]
        kind = spec.get("type", "text")
        if kind == "number":
            try:
                value = float(value) if value not in ("", None) else spec.get("default", 0)
            except (TypeError, ValueError):
                return jsonify({"ok": False, "error": f"{name} must be a number"}), 400
        elif kind == "checkbox":
            value = bool(value)
        elif kind == "json" and isinstance(value, str):
            try:
                value = json.loads(value) if value.strip() else {}
            except ValueError:
                return jsonify({"ok": False, "error": f"{name} must be valid JSON"}), 400
        elif value is not None:
            value = str(value)
        clean[name] = value
    meta = addon_meta(addon_id)
    meta["settings"] = {**current, **clean}
    save_addon_meta(addon_id, meta)
    return jsonify({"ok": True, "settings": meta["settings"]})


@app.route("/api/addons")
def get_addons():
    return jsonify([{k: v for k, v in addon.items() if not k.startswith("_")}
                    for addon in load_addons()])

def _addon_widget_page(addon_id, widget_id):
    addon = next((a for a in load_addons() if a.get("id") == addon_id), None)
    if not addon:
        return jsonify({"ok": False, "error": "addon not found"}), 404
    widget = next((w for w in addon.get("widgets", [])
                   if isinstance(w, dict) and w.get("id") == widget_id), None)
    if not widget:
        return jsonify({"ok": False, "error": "widget not found"}), 404
    page = widget.get("page") or "widget.html"
    root = ADDONS_DIR / addon_id
    target = (root / page).resolve()
    if root.resolve() not in target.parents or not target.is_file():
        return render_template("addon_widget.html", addon=addon, widget=widget,
                               tabs=load_config().get("tabs", []))
    return send_from_directory(str(root), page)

def register_addon_blueprints():
    """Mount one Flask Blueprint at /addons/<id> for every installed addon."""
    if app.config.get("ADDON_BLUEPRINTS_REGISTERED"):
        return
    for addon in load_addons():
        addon_id = addon.get("id", "")
        if not ADDON_ID_RE.match(addon_id):
            continue
        try:
            module = _load_addon_module(addon_id)
            blueprint = getattr(module, "bp", None)
            if blueprint is None:
                blueprint = Blueprint("addon_" + addon_id, __name__)
                def addon_info(a=addon):
                    return jsonify({k: v for k, v in a.items() if not k.startswith("_")})
                def addon_widgets(a=addon):
                    return jsonify(a.get("widgets", []))
                def widget_page(widget_id, aid=addon_id):
                    return _addon_widget_page(aid, widget_id)
                def addon_action(action_id, aid=addon_id):
                    body = request.get_json(silent=True) or {}
                    result = run_addon(aid, action_id, body.get("params", body))
                    return jsonify(result), (200 if result.get("ok") else 400)
                def addon_static(filename, aid=addon_id):
                    return send_from_directory(str(ADDONS_DIR / aid / "static"), filename)
                blueprint.add_url_rule("/", "info", addon_info, methods=["GET"])
                blueprint.add_url_rule("/widgets", "widgets", addon_widgets, methods=["GET"])
                blueprint.add_url_rule("/widgets/<widget_id>", "widget", widget_page, methods=["GET"])
                blueprint.add_url_rule("/actions/<action_id>", "action", addon_action, methods=["POST"])
                blueprint.add_url_rule("/static/<path:filename>", "static", addon_static, methods=["GET"])
            app.register_blueprint(blueprint, url_prefix="/addons/" + addon_id)
        except Exception:
            app.logger.exception("Could not register addon %s", addon_id)
    app.config["ADDON_BLUEPRINTS_REGISTERED"] = True

@app.route("/api/icons")
def get_icons():
    """Icon HTML for every button in a menu: {button_id: html}. The
    frontend injects each addon's icon() HTML into its button tile and
    falls back to the button's emoji icon when an addon returns "".
    Precedence per button: an uploaded icon image (`icon_image`) wins,
    then the addon's icon(), then the emoji."""
    menu_id = request.args.get("menu_id", "")
    cfg = load_config()
    menu = next((m for m in cfg.get("menus", []) if m.get("id") == menu_id), None)
    if menu is None:
        return jsonify({"ok": False, "error": "menu not found"}), 404
    out = {}
    for b in menu.get("buttons", []):
        img = (b.get("icon_image") or "").strip()
        if img:
            out[b.get("id")] = (f'<img src="{html.escape(img, quote=True)}" '
                                f'alt="" draggable="false">')
            continue
        action = migrate_action(b.get("action") or {})
        if action.get("type") != "addon":
            continue
        html_out = addon_icon(action.get("addon", ""), action.get("action", ""),
                              action.get("params"))
        if html_out:
            out[b.get("id")] = html_out
    return jsonify(out)

@app.route("/api/upload", methods=["POST"])
def upload_image():
    """Upload an image: multipart form with `file` and `kind` ('icon'
    or 'background'). Returns {"ok": true, "url": "/uploads/<kind>/…"}.
    The URL is stored on the button (icon_image) or in the config
    (background_image) by the frontend."""
    try:
        url = save_upload(request.files.get("file"),
                          (request.form.get("kind") or "icon").strip())
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    return jsonify({"ok": True, "url": url})

@app.route("/uploads/<kind>/<name>")
def serve_upload(kind, name):
    if kind not in ("icon", "background") or not UPLOAD_NAME_RE.match(name or ""):
        return jsonify({"ok": False, "error": "not found"}), 404
    d = ICON_UPLOAD_DIR if kind == "icon" else BG_UPLOAD_DIR
    if not (d / name).is_file():
        return jsonify({"ok": False, "error": "not found"}), 404
    return send_from_directory(str(d), name)

@app.route("/api/addons/install", methods=["POST"])
def install_addon():
    body = request.get_json(force=True) or {}
    try:
        return jsonify(install_addon_from_github(body.get("url", "")))
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/addons/remove", methods=["POST"])
def remove_addon_route():
    body = request.get_json(force=True) or {}
    try:
        return jsonify(remove_addon(body.get("id", "")))
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400

@app.route("/api/addons/reinstall", methods=["POST"])
def reinstall_addon_route():
    body = request.get_json(force=True) or {}
    try:
        return jsonify(reinstall_addon(body.get("id", "")))
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/addons/<addon_id>/settings")
def get_addon_settings(addon_id):
    addons = {a.get("id"): a for a in load_addons()}
    if addon_id not in addons:
        return jsonify({"ok": False, "error": "addon not found"}), 404
    spec = addons[addon_id].get("settings") or []
    saved = addon_meta(addon_id).get("settings", {})
    fields = []
    for f in spec:
        item = dict(f)
        if f.get("type") == "password":
            item["configured"] = bool(saved.get(f["name"]))
        else:
            item["value"] = saved.get(f["name"], f.get("default", ""))
        fields.append(item)
    return jsonify({"ok": True, "addon": addon_id, "fields": fields})

@app.route("/api/addons/<addon_id>/settings", methods=["POST"])
def set_addon_settings(addon_id):
    addons = {a.get("id"): a for a in load_addons()}
    if addon_id not in addons:
        return jsonify({"ok": False, "error": "addon not found"}), 404
    spec = {f["name"]: f for f in (addons[addon_id].get("settings") or [])}
    body = request.get_json(force=True) or {}
    m = addon_meta(addon_id)
    saved = dict(m.get("settings", {}))
    for name, val in body.items():
        if name not in spec:
            continue
        if spec[name].get("type") == "password" and val in ("", None):
            continue  # empty password keeps the saved one
        saved[name] = val
    m["settings"] = saved
    save_addon_meta(addon_id, m)
    return jsonify({"ok": True})

@app.route("/api/icons/mdi/search")
def mdi_search():
    q = (request.args.get("q") or "").strip().lower()
    names = mdi_icon_names()
    total = len(names)
    if q:
        names = [n for n in names if q in n]
        total = len(names)
    else:
        names = list(MDI_FALLBACK_ICONS)
    return jsonify({"icons": names[:100], "total": total})

@app.route("/api/icons/mdi/<name>.svg")
def mdi_svg(name):
    if not MDI_NAME_RE.match(name or ""):
        return jsonify({"ok": False, "error": "bad icon name"}), 400
    ICON_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = ICON_CACHE_DIR / f"{name}.svg"
    if not path.exists():
        try:
            data = _http_bytes(MDI_SVG_URL.format(name=name))
        except ValueError as e:
            return jsonify({"ok": False, "error": str(e)}), 404
        if not data.lstrip().startswith(b"<svg"):
            return jsonify({"ok": False, "error": "not an SVG"}), 502
        path.write_bytes(data)
    return send_from_directory(str(ICON_CACHE_DIR), f"{name}.svg", mimetype="image/svg+xml")

@app.route("/health")
def health():
    return jsonify({"ok": True, "version": VERSION,
                    "menus": len(load_config().get("menus", [])),
                    "addons": len(load_addons())})

def _run_console(a):
    print(f"StreamDeck Web v{VERSION} on http://{a.host}:{a.port}  (open this from your tablet)")
    print(f"Config/addons: {DATA_DIR}  ({len(load_addons())} addons installed)")
    app.run(host=a.host, port=a.port, debug=False)

def _gui_available():
    try:
        import manager
        return manager.display_available()
    except Exception:
        return False

register_addon_blueprints()

if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8120")))
    p.add_argument("--gui", action="store_true",
                   help="open the desktop manager window (default when a display is available)")
    p.add_argument("--no-gui", action="store_true",
                   help="plain console server, even on a desktop")
    a = p.parse_args()

    def _info():
        try:
            return {"version": VERSION,
                    "menus": len(load_config().get("menus", [])),
                    "addons": len(load_addons())}
        except Exception:
            return {"version": VERSION}

    if a.gui or (not a.no_gui and _gui_available()):
        try:
            import manager
            manager.run_manager(app, a.host, a.port, DATA_DIR, _info)
        except Exception as e:
            # A display was advertised but the window could not be opened
            # (e.g. stale DISPLAY) — fall back to the console server
            # instead of dying.
            print(f"Could not open manager window ({e}); running console server.")
            _run_console(a)
    else:
        _run_console(a)
