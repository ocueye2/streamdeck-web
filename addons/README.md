# Addon development

Addons provide standalone iframe pages. Each addon is a Python package folder under `addons/<id>/` with an `addon.json` manifest and `main.py`.

## Example layout

```text
addons/my_addon/
├── addon.json
├── main.py
├── widgets/
│   └── status.html
└── static/
    ├── style.css
    └── app.js
```

## Manifest

```json
{
  "id": "my_addon",
  "name": "My Addon",
  "version": "1.0.0",
  "description": "A short description.",
  "widgets": [
    {
      "id": "status",
      "name": "Server status",
      "description": "Shows server health",
      "icon": "🖥️",
      "page": "widgets/status.html",
      "sizes": ["1x1", "2x1", "2x2"],
      "default_size": "2x1"
    }
  ],
  "actions": [
    {"id": "refresh", "label": "Refresh", "args": []}
  ],
  "settings": []
}
```

Widget sizes use `WxH` grid units. The dashboard uses the manifest to populate the Add Widget side menu. The page is loaded in an iframe at:

`/addons/my_addon/widgets/status`

## Flask Blueprint

An addon can export a Flask Blueprint named `bp` from `main.py`. The app mounts it at `/addons/<id>`.

```python
from flask import Blueprint, jsonify

bp = Blueprint("my_addon", __name__)

@bp.get("/")
def info():
    return jsonify({"id": "my_addon", "name": "My Addon"})

@bp.get("/widgets")
def widgets():
    return jsonify([{"id": "status", "name": "Server status"}])

@bp.get("/widgets/status")
def status():
    return "<h1>Server is online</h1>"
```

If the addon does not export a Blueprint, the app creates standard info, widget, action, and static routes from the manifest. For a default widget page, set `page` in the manifest to a file inside the addon directory.

## Calling addon actions

An iframe page can call its addon's action endpoint:

```javascript
const response = await fetch("/addons/my_addon/actions/refresh", {
  method: "POST",
  headers: {"Content-Type": "application/json"},
  body: JSON.stringify({host: "server"})
});
const result = await response.json();
```

For the standard action handler, `main.py` should define:

```python
def run(action, args, settings):
    if action == "refresh":
        return {"ok": True, "message": "Refreshed"}
    return {"ok": False, "error": "Unknown action"}
```

## Dashboard messages

Use `postMessage` for requests to the parent dashboard.

```javascript
// Navigate to a tab
parent.postMessage({type: "navigate", tab: "home"}, location.origin);

// Save per-widget settings
parent.postMessage({
  type: "update-settings",
  instance: new URLSearchParams(location.search).get("instance"),
  settings: {mode: "compact"}
}, location.origin);
```

The dashboard validates the sender iframe and message origin.

## Security

Addon Python code runs inside the main application process with the app user's permissions. A Flask Blueprint is a route organizer, not a security boundary. Only install addons you trust. Validate action input and do not expose secrets in widget HTML or JavaScript.


## Generated settings forms

Add settings fields to the addon's `settings` list in `addon.json`. The dashboard builds the settings form from these definitions. The addon gear opens **Global** settings, which are shared by all widgets from that addon. A widget's own settings button opens **Local** settings for that one widget.

Each field supports `name`, `label`, `type`, `default`, `placeholder`, and `description` (or `help`). Supported types are `text`, `password`, `number`, `checkbox`, `select`, `textarea`, and `json`. Set `scope` to `global` or `local`. If omitted, it defaults to `global`.

```json
{
  "settings": [
    {
      "name": "server_url",
      "label": "Server URL",
      "type": "text",
      "scope": "global",
      "default": "http://server.local:8080"
    },
    {
      "name": "display_name",
      "label": "Widget label",
      "type": "text",
      "scope": "local",
      "default": "My server"
    }
  ]
}
```

Global settings are stored server-side in the addon's metadata and are passed to its Python `run(action, args, settings)` function. Password fields are not sent to widget iframes. Local settings are stored on the widget instance and passed to that widget iframe as the `settings` query parameter.
