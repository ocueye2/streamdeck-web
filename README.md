# StreamDeck Web

A Flask-powered dashboard for browser-based control panels. The interface is a responsive grid of resizable widgets. **Every widget is an iframe** served by its addon, so addon authors can use their own HTML, CSS, and JavaScript.

## Run

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python3 app.py --host 0.0.0.0 --port 8120
```

For Home Assistant widgets, configure the integration on the server:

```bash
HA_URL=http://homeassistant.local:8123 HA_TOKEN=your-long-lived-token python3 app.py --host 0.0.0.0
```

Open `http://<server-ip>:8120`.

Configuration and installed addons are stored in the project directory when running from Python. For AppImage builds, writable data lives in `~/.config/streamdeck-web` or `$STREAMDECK_DATA_DIR`.

## Dashboard

- Create multiple tabs.
- Use the fixed left sidebar to select an addon and see its available widgets.
- Use the add/edit/delete controls to manage widgets on the dashboard.
- Drag widgets to rearrange them and resize them across multiple grid squares.
- Open an addon's gear to edit generated global settings, shared by all its widgets.
- Open a widget's settings to edit generated local settings for that widget only.
- Widgets can occupy multiple grid columns and rows.
- Each widget is an iframe. The dashboard does not render addon-specific controls itself.

The default dashboard contains only **Run CLI command** and **Move to tab**. Home Assistant is not placed on the default dashboard, but its optional light-control and entity-state widgets are available in the side menu.

## Addon settings

Each addon's `addon.json` defines the fields used to generate its settings form. Global settings are saved server-side and shared by all widgets from that addon. Local settings are saved on each widget instance. Set each field's `scope` to `global` or `local`; the default scope is global. Password values stay server-side and are never passed to widget iframes.

See [addon development](addons/README.md#generated-settings-forms) for the field format.

## Addon architecture

An addon lives in `addons/<id>/` and contains an `addon.json` manifest plus a Python `main.py`. It can optionally export a Flask Blueprint named `bp`. The app mounts that Blueprint at `/addons/<id>`.

For addons without a custom Blueprint, the app provides standard routes:

| Route | Purpose |
|---|---|
| `GET /addons/<id>/` | Addon metadata |
| `GET /addons/<id>/widgets` | Available widget definitions |
| `GET /addons/<id>/widgets/<widget_id>` | Widget iframe page |
| `POST /addons/<id>/actions/<action_id>` | Run an addon action |
| `GET /addons/<id>/static/<path>` | Addon static files |

A widget manifest entry looks like:

```json
{
  "id": "status",
  "name": "Server status",
  "description": "Shows server health",
  "icon": "🖥️",
  "page": "widgets/status.html",
  "sizes": ["1x1", "2x1", "2x2"],
  "default_size": "2x1"
}
```

The page path is relative to the addon directory. If no page is supplied, the built-in widget page is shown. Addon pages can call their own action endpoints with `fetch()`.

A custom Blueprint can be exported from `main.py`:

```python
from flask import Blueprint, jsonify

bp = Blueprint("my_addon", __name__)

@bp.get("/")
def info():
    return jsonify({"id": "my_addon", "name": "My Addon"})

@bp.get("/widgets")
def widgets():
    return jsonify([{"id": "status", "name": "Status"}])

@bp.get("/widgets/status")
def status_widget():
    return "<h1>My widget</h1>"
```

The Blueprint is registered when the app starts. Restart StreamDeck Web after installing, removing, or changing an addon's routes. Blueprints organize routes but do not isolate Python code: addons run with the same permissions as the main app, so only install code you trust.

### Widget communication

Widget iframes can send messages to the dashboard using `window.parent.postMessage()`. The dashboard checks that the message comes from one of its own widget frames and only handles supported message types.

Navigate to a tab:

```javascript
parent.postMessage({
  type: "navigate",
  tab: "media"
}, location.origin);
```

Save widget settings:

```javascript
parent.postMessage({
  type: "update-settings",
  instance: new URLSearchParams(location.search).get("instance"),
  settings: { selected: "example" }
}, location.origin);
```

## API

- `GET /api/config` — dashboard configuration
- `POST /api/config` — save tabs and widget instances
- `GET /api/addons` — installed addon manifests
- `POST /api/addons/install` — install an addon from GitHub
- `POST /api/addons/remove` — remove an addon
- `POST /api/addons/reinstall` — update an addon
- `GET /health` — app status and version

## Existing configurations

Older menu/button configurations are converted to the new tab/widget format when loaded. Only the old command and navigation buttons are converted automatically. Home Assistant buttons are not added to the new default dashboard; install or configure an integration addon and add its widgets from the side menu.

## Linux AppImage

Build with:

```bash
bash appimage/build-appimage.sh
```

The AppImage build and desktop manager are retained. Docker images and Docker deployment are not supported.

## Publishing a release

1. Merge the release changes into `main`, including the updated `VERSION` file.
2. Create and push a tag that matches that version. For example, if `VERSION` contains `2.2.0`, push tag `v2.2.0`.
3. The AppImage workflow runs tests, builds the matching AppImage, and creates or updates the GitHub Release with the AppImage and its `.zsync` file when available.

The workflow stops if the tag version and `VERSION` do not match. This prevents a release tag from publishing an AppImage with the wrong embedded version. A normal push to `main` only creates a build artifact; it does not publish a release.

## Tests

```bash
pip install pytest
python -m pytest tests/ -q
```
