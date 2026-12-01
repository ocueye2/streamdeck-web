"""Home Assistant addon (Python, around urllib — no curl needed).

Actions: service | scene | script | state | test. Settings (Add-ons
menu → Home Assistant settings, or HA_URL / HA_TOKEN on the server):
the server URL and a long-lived access token. The token stays
server-side only — it is never sent to the browser.

The `state` action returns just the entity's state value (e.g. "on",
"21.5"), so it shows on the button — and icon() for a state button
renders that live value as the button's icon.
"""
import json
import os
import urllib.error
import urllib.request


def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _ha_url_token(settings):
    url = (settings.get("ha_url") or os.environ.get("HA_URL") or "").rstrip("/")
    token = settings.get("ha_token") or os.environ.get("HA_TOKEN") or ""
    return url, token


def _not_configured():
    return {"ok": False,
            "error": "Home Assistant not configured — open the Add-ons menu, "
                     "Home Assistant settings, and add the server URL and a "
                     "long-lived token (or set HA_URL / HA_TOKEN on the server)"}


def _call(url, token, method, path, body=None, timeout=10):
    req = urllib.request.Request(
        url + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Home Assistant returned {e.code} for {method} {path}")
    except urllib.error.URLError as e:
        raise RuntimeError(f"could not reach Home Assistant: {e.reason}")


def _bad_identifier(value):
    # Reject characters that would break out of the JSON we build.
    return '"' in value or "\\" in value


def icon(action, args, settings):
    if action == "state":
        url, token = _ha_url_token(settings)
        if not url or not token:
            return ""
        entity_id = (args.get("entity_id") or "").strip()
        if not entity_id:
            return ""
        try:
            state = _call(url, token, "GET", f"/api/states/{entity_id}", timeout=3)
        except Exception:
            return ""  # fall back to the button's emoji icon
        if not isinstance(state, dict):
            return ""
        value = str(state.get("state", ""))
        if not value:
            return ""
        unit = (state.get("attributes") or {}).get("unit_of_measurement", "")
        unit_html = (f'<div style="font-size:11px;opacity:.75">{_esc(unit)}</div>'
                     if unit else "")
        return (f'<div style="text-align:center;line-height:1.15">'
                f'<div style="font-size:30px;font-weight:800">{_esc(value)}</div>'
                f"{unit_html}</div>")
    glyphs = {"service": "⏻", "scene": "🎬", "script": "▶", "test": "✓"}
    glyph = glyphs.get(action)
    return f'<span style="font-size:32px">{glyph}</span>' if glyph else ""


def run(action, args, settings):
    url, token = _ha_url_token(settings)
    if not url or not token:
        return _not_configured()
    entity_id = (args.get("entity_id") or "").strip()
    try:
        if action == "service":
            domain = (args.get("domain") or "light").strip() or "light"
            service = (args.get("service") or "toggle").strip() or "toggle"
            if _bad_identifier(domain) or _bad_identifier(service) \
                    or _bad_identifier(entity_id):
                return {"ok": False,
                        "error": "domain, service and entity_id must be plain identifiers"}
            data = args.get("data") or {}
            if not isinstance(data, dict):
                return {"ok": False, "error": "service data must be a JSON object"}
            body = dict(data)
            if entity_id:
                body["entity_id"] = entity_id
            _call(url, token, "POST", f"/api/services/{domain}/{service}", body)
            return f"{domain}/{service} {entity_id}".strip()
        if action == "scene":
            if _bad_identifier(entity_id):
                return {"ok": False, "error": "entity_id must be a plain identifier"}
            _call(url, token, "POST", "/api/services/scene/turn_on",
                  {"entity_id": entity_id})
            return f"scene {entity_id}"
        if action == "script":
            if _bad_identifier(entity_id):
                return {"ok": False, "error": "entity_id must be a plain identifier"}
            _call(url, token, "POST", "/api/services/script/turn_on",
                  {"entity_id": entity_id})
            return f"script {entity_id}"
        if action == "state":
            if entity_id:
                if _bad_identifier(entity_id):
                    return {"ok": False,
                            "error": "entity_id must be a plain identifier"}
                resp = _call(url, token, "GET", f"/api/states/{entity_id}")
            else:
                resp = _call(url, token, "GET", "/api/states")
            # Just the state value, so the button shows e.g. "on".
            if isinstance(resp, dict) and "state" in resp:
                return str(resp["state"])
            if isinstance(resp, list) and resp and isinstance(resp[0], dict) \
                    and "state" in resp[0]:
                return str(resp[0]["state"])
            return json.dumps(resp)
        if action == "test":
            _call(url, token, "GET", "/api/")
            return "Connected to Home Assistant"
        return {"ok": False, "error": f"unknown action: {action}"}
    except RuntimeError as e:
        return {"ok": False, "error": str(e)}
