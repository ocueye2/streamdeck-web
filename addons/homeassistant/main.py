"""Home Assistant addon for StreamDeck Web.

Just an addon — the core knows nothing about Home Assistant. It reads its
server URL + token from its own settings (Add-ons menu → Home Assistant →
Settings) or, if those are empty, from the HA_URL / HA_TOKEN env vars.
"""
import json, os, urllib.request, urllib.error

def _cfg(ctx):
    s = (ctx or {}).get("settings") or {}
    url = (s.get("ha_url") or os.environ.get("HA_URL", "")).strip().rstrip("/")
    token = (s.get("ha_token") or os.environ.get("HA_TOKEN", "")).strip()
    return url, token

def _call(ctx, path, data=None):
    url, token = _cfg(ctx)
    if not url or not token:
        return {"ok": False, "error": "Home Assistant not configured — open the Add-ons menu, "
                "Home Assistant settings, and add the server URL and a long-lived token "
                "(or set HA_URL / HA_TOKEN on the server)"}
    req = urllib.request.Request(
        f"{url}{path}",
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return {"ok": True, "result": json.loads(r.read() or b"[]")}
    except urllib.error.HTTPError as e:
        return {"ok": False, "error": f"Home Assistant said {e.code}"}
    except Exception as e:
        return {"ok": False, "error": str(e)}

def _data(params):
    data = params.get("data") or {}
    if isinstance(data, str):
        try:
            data = json.loads(data) if data.strip() else {}
        except Exception:
            return None
    return dict(data) if isinstance(data, dict) else None

def handle(action, params, ctx):
    params = params or {}
    if action == "service":
        data = _data(params)
        if data is None:
            return {"ok": False, "error": "service data must be a JSON object"}
        if params.get("entity_id"):
            data["entity_id"] = params["entity_id"]
        return _call(ctx, f"/api/services/{params.get('domain', 'light')}/{params.get('service', 'toggle')}", data)
    if action == "scene":
        return _call(ctx, "/api/services/scene/turn_on", {"entity_id": params.get("entity_id", "")})
    if action == "script":
        return _call(ctx, "/api/services/script/turn_on", {"entity_id": params.get("entity_id", "")})
    if action == "state":
        eid = (params.get("entity_id") or "").strip()
        return _call(ctx, f"/api/states/{eid}" if eid else "/api/states")
    if action == "test":
        r = _call(ctx, "/api/")
        if not r.get("ok"):
            return r
        return {"ok": True, "message": "Connected to Home Assistant"}
    return {"ok": False, "error": f"unknown action: {action}"}
