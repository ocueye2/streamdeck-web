#!/usr/bin/env python3
"""
StreamDeck Web — a web-based Stream Deck.
Server runs on the device you control; UI runs on any tablet/phone/browser.

Run:  python3 app.py --port 8120 --host 0.0.0.0
Config: config.json in this folder. Addons: addons/<id>/addon.json + run.sh
Addons are shell scripts, installed from GitHub in the web UI (Add-ons
menu). A button configures the script's arguments (declared in
addon.json); when pressed, the script runs and whatever it prints goes
on the button as its result. The core knows nothing about any specific
service — Home Assistant, for example, is just the bundled
`homeassistant` addon (a shell script around curl).
"""
import io, json, os, re, shutil, subprocess, sys, tarfile, tempfile, importlib.util
import urllib.request, urllib.error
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
ADDON_META_DIR = DATA_DIR / "addons-meta"  # per-addon install source + settings (survives reinstalls)
ICON_CACHE_DIR = DATA_DIR / "icons" / "mdi"  # cached Material Design Icons SVGs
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

# --- child processes: strip AppImage/PyInstaller library vars ---
# The frozen AppImage runs with LD_LIBRARY_PATH pointing at the PyInstaller
# temp dir (e.g. /tmp/_MEIxxxxxx), which bundles Ubuntu 22.04 libraries —
# including libreadline.so.8 (readline 8.1). Every child the server spawns
# inherits that variable, so on a machine where /bin/sh is bash linked
# against the newer system readline (CachyOS), the shell loads the bundled
# 8.1 first and dies before running anything:
#   /bin/sh: symbol lookup error: /bin/sh: undefined symbol: rl_trim_arg_from_keyseq
#   command exited with code 127
# The server is launched by Shelly/AppImage, never from a user shell, so
# its LD_LIBRARY_PATH / LD_PRELOAD are purely runtime pollution — drop them
# for every child process. (A re-invoked frozen binary is unaffected: the
# PyInstaller bootloader re-adds its own library dir.)
_CHILD_ENV_DROP = ("LD_LIBRARY_PATH", "LD_PRELOAD")

def _child_env():
    env = dict(os.environ)
    for var in _CHILD_ENV_DROP:
        env.pop(var, None)
    return env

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
    # Old built-in Home Assistant actions (pre-addon era) become calls to
    # the homeassistant addon, so configs written before the move keep working.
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
    return a

def migrate_config(cfg):
    for m in cfg.get("menus", []):
        for b in m.get("buttons", []):
            if "action" in b:
                b["action"] = migrate_action(b["action"])
    return cfg

def load_config():
    if CONFIG_FILE.exists():
        return migrate_config(json.loads(CONFIG_FILE.read_text()))
    if DEFAULT_CONFIG.exists() and DEFAULT_CONFIG != CONFIG_FILE:
        return migrate_config(json.loads(DEFAULT_CONFIG.read_text()))
    return {"columns": 4, "menus": []}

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

_ARG_ENV_RE = re.compile(r"[^A-Z0-9_]")

def _addon_action_spec(addon_id, action):
    for a in load_addons():
        if a.get("id") == addon_id:
            for act in a.get("actions") or []:
                if isinstance(act, dict) and act.get("id") == action:
                    return act
    return None

def _addon_arg_str(val):
    """One argument value as a string for the shell: structured values
    (the service `data` object) become JSON, so the script gets valid
    JSON it can splice into a request body instead of Python repr."""
    if val is None:
        return ""
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, (dict, list)):
        return json.dumps(val)
    return str(val)

def _shell_addon_env(addon_id, action, params, spec):
    """Environment for a shell addon: clean child env (no AppImage libs)
    plus the addon/action identity, the configured arguments, and the
    addon's saved settings. Arguments arrive both as $ARG_<NAME> and as
    $2, $3… in addon.json order; settings arrive upper-cased by name
    (e.g. ha_url -> HA_URL), falling back to the server's own env when
    a setting is empty."""
    env = _child_env()
    d = ADDONS_DIR / addon_id
    env["ADDON_ID"] = addon_id
    env["ADDON_ACTION"] = action
    env["ADDON_DIR"] = str(d)
    for name, val in (addon_meta(addon_id).get("settings") or {}).items():
        key = _ARG_ENV_RE.sub("_", str(name).upper())
        if key and key[0].isalpha() and val not in ("", None):
            env[key] = str(val)
    values = {}
    for f in (spec.get("args") or []) if spec else []:
        values[f["name"]] = (params or {}).get(f["name"], f.get("default", ""))
    for name, val in (params or {}).items():
        values.setdefault(name, val)
    values = {name: _addon_arg_str(val) for name, val in values.items()}
    for name, val in values.items():
        key = "ARG_" + _ARG_ENV_RE.sub("_", str(name).upper())
        env[key] = val
    return env, values

def run_shell_addon(addon_id, action, params):
    d = ADDONS_DIR / addon_id
    script = d / "run.sh"
    spec = _addon_action_spec(addon_id, action)
    arg_names = [f["name"] for f in (spec.get("args") or [])] if spec else []
    env, values = _shell_addon_env(addon_id, action, params, spec)
    argv = ["/bin/sh", str(script), action]
    argv += ["" if values.get(n) is None else str(values.get(n, "")) for n in arg_names]
    try:
        p = subprocess.run(argv, cwd=str(d), capture_output=True, text=True,
                           timeout=30, env=env)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"addon {addon_id} timed out after 30s"}
    except Exception as e:
        return {"ok": False, "error": str(e)}
    out = (p.stdout or "").strip()
    err = (p.stderr or "").strip()
    if out.startswith("{"):
        try:
            parsed = json.loads(out)
        except Exception:
            parsed = None
        if isinstance(parsed, dict):
            result = dict(parsed)
            if p.returncode != 0:
                result["ok"] = False
                result.setdefault("error", f"addon exited with code {p.returncode}" +
                                  (f": {(err.splitlines() or [''])[-1]}" if err else ""))
            else:
                result.setdefault("ok", True)
                if not result.get("ok") and "error" not in result:
                    result["error"] = err.splitlines()[-1] if err else "addon failed"
            if result.get("ok") and "result" not in result and result.get("message"):
                result["result"] = result["message"]
            disp = _display_result(result)
            if disp:
                result["result"] = disp
            result["stdout"] = p.stdout[-2000:]
            result["stderr"] = p.stderr[-2000:]
            return result
    if p.returncode != 0:
        detail = (err.splitlines() or [""])[-1]
        return {"ok": False, "returncode": p.returncode,
                "stdout": p.stdout[-2000:], "stderr": p.stderr[-2000:],
                "error": f"addon exited with code {p.returncode}" +
                         (f": {detail}" if detail else "")}
    result = {"ok": True, "stdout": p.stdout[-2000:], "stderr": p.stderr[-2000:]}
    if out:
        result["message"] = out
    disp = _display_result(result)
    if disp:
        result["result"] = disp
    return result

def _run_python_addon(addon_id, action, params):
    """Legacy fallback: addons written before the shell switch, with a
    main.py defining handle(action, params, ctx). New addons should be
    shell scripts (run.sh) — see addons/README.md."""
    d = ADDONS_DIR / addon_id
    main = d / "main.py"
    spec = importlib.util.spec_from_file_location(f"addon_{addon_id}", main)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if not hasattr(mod, "handle"):
        return {"ok": False, "error": f"addon {addon_id} has no handle()"}
    ctx = {"base": str(DATA_DIR), "addon_dir": str(d),
           "settings": addon_meta(addon_id).get("settings", {})}
    try:
        result = mod.handle(action, params or {}, ctx)
    except Exception as e:
        # A crashing addon must not take the whole press down with a 500 —
        # report it as a failed action instead.
        return {"ok": False, "error": f"addon {addon_id} crashed: {e}"}
    if not isinstance(result, dict):
        return {"ok": False, "error": f"addon {addon_id} returned {type(result).__name__}, expected a dict"}
    if result.get("ok") and "result" not in result and result.get("message"):
        result["result"] = _display_result(result)
    return result

def run_addon(addon_id, action, params):
    if not ADDON_ID_RE.match(addon_id or ""):
        return {"ok": False, "error": f"bad addon id: {addon_id}"}
    d = ADDONS_DIR / addon_id
    if (d / "run.sh").is_file():
        return run_shell_addon(addon_id, action, params)
    if (d / "main.py").is_file():
        return _run_python_addon(addon_id, action, params)
    return {"ok": False, "error": f"addon {addon_id} has no run.sh"}

# ---------- run the test suite as an action ----------
def run_tests(path="tests"):
    """Run pytest as a button action, so the suite itself is pressable
    from the UI like any other action. `path` is a file/dir relative to
    the app folder (default: the whole tests/ dir); it must stay inside
    the app folder. In a frozen build (AppImage) tests/ is not bundled,
    so this reports that plainly instead of failing obscurely."""
    if not (BASE / "tests").exists():
        return {"ok": False, "error": "tests are not included in this build — run from source"}
    try:
        target = (BASE / (path or "tests")).resolve()
        base = BASE.resolve()
        if base not in target.parents and target != base:
            return {"ok": False, "error": f"test path {path!r} is outside the app folder"}
    except Exception as e:
        return {"ok": False, "error": str(e)}
    if not target.exists():
        return {"ok": False, "error": f"test path {path!r} does not exist"}
    try:
        p = subprocess.run([sys.executable, "-m", "pytest", str(target), "-q"],
                           cwd=str(BASE), capture_output=True, text=True, timeout=120,
                           env=_child_env())
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "tests timed out after 120s"}
    except Exception as e:
        return {"ok": False, "error": str(e)}
    out = (p.stdout or "") + (p.stderr or "")
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    summary = lines[-1] if lines else "no test output"
    result = {"ok": p.returncode == 0, "returncode": p.returncode,
              "message": summary, "summary": summary, "result": summary,
              "stdout": p.stdout[-2000:], "stderr": p.stderr[-2000:]}
    if p.returncode != 0:
        result["error"] = f"tests failed: {summary}"
    return result


# ---------- actions ----------
def run_action(action):
    # Buttons saved by the editor use the legacy ha/ha_scene/ha_script
    # types; migrate them here (as well as on config load/save) so a button
    # works the moment it is created, not only after a page reload.
    action = migrate_action(action)
    t = (action or {}).get("type")
    if t == "command":
        cmd = action.get("command", "")
        if not cmd.strip():
            return {"ok": False, "error": "empty command"}
        try:
            p = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=30,
                               env=_child_env())
            result = {"ok": p.returncode == 0, "returncode": p.returncode,
                      "stdout": p.stdout[-2000:], "stderr": p.stderr[-2000:]}
            disp = _display_result(result)
            if disp:
                result["result"] = disp
            if p.returncode != 0:
                # The UI toasts `error`, so say why it failed instead of
                # leaving the user with a bare "Failed" (e.g. a missing
                # playerctl/pactl on the server device).
                detail = (p.stderr.strip().splitlines() or [""])[-1]
                result["error"] = f"command exited with code {p.returncode}" + (f": {detail}" if detail else "")
            return result
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": "command timed out after 30s"}
        except Exception as e:
            return {"ok": False, "error": str(e)}
    if t == "run_tests":
        return run_tests(action.get("path", "tests"))
    if t == "addon":
        return run_addon(action.get("addon", ""), action.get("action", ""), action.get("params"))
    if t in ("navigate", "menu"):
        return {"ok": True, "navigate": action.get("target") or action.get("direction")}
    if t == "url":
        return {"ok": True, "open_url": action.get("url")}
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
        raise ValueError("no addon.json found — the repo (or folder) must contain addon.json + run.sh")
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
    if not (d / "run.sh").is_file() and not (d / "main.py").is_file():
        raise ValueError("addon is missing run.sh — a shell addon needs addon.json + run.sh")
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
        script = stage / "run.sh"
        if script.is_file():
            try:
                script.chmod(0o755)
            except Exception:
                pass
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
    # Store actions in their canonical form (legacy ha_* actions become
    # addon calls) so the config on disk always matches what presses run.
    save_config(migrate_config(cfg))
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

@app.route("/api/addons")
def get_addons():
    return jsonify(load_addons())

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
