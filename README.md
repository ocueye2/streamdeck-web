# StreamDeck Web

A web-based Stream Deck. The server runs on the device you're controlling; the UI runs on any tablet, phone, or browser on the same network.

## Run

```bash
pip install -r requirements.txt
HA_URL=http://homeassistant.local:8123 HA_TOKEN=your-long-lived-token python3 app.py --port 8120
# then open http://<that-device-ip>:8120 from your tablet
```

No HA? It still works — command buttons and addons run, HA buttons report "not configured" until you set `HA_URL` / `HA_TOKEN`. The token stays server-side only, never sent to the browser.

## AppImage (Linux desktop)

A single portable file — no install, no Docker needed. Grab it from
[Releases](https://github.com/ocueye2/streamdeck-web/releases) (every `v*`
tag) or from the `Build AppImage` workflow run (Artifacts), or build it
yourself:

```bash
bash appimage/build-appimage.sh
chmod +x StreamDeck-Web-x86_64.AppImage
HA_URL=http://homeassistant.local:8123 HA_TOKEN=your-long-lived-token ./StreamDeck-Web-x86_64.AppImage
# flags work too: ./StreamDeck-Web-x86_64.AppImage --port 8120 --host 0.0.0.0
# then open http://<that-computer-ip>:8120 from your tablet
```

Your config and addons live outside the read-only image, in
`~/.config/streamdeck-web/` (or `$STREAMDECK_DATA_DIR`). First run copies
the bundled defaults there (Home / Lights / Media menus + example addon);
the in-UI editor saves back to that folder. Delete it to reset to defaults.

## Desktop manager window

On a computer with a display, running the AppImage (or `python3 app.py`)
opens a small manager window on that computer — no terminal needed:

- **Status** — whether the server is running, and the URL to open from
  your tablet or phone (local + network address).
- **Stop / Start / Restart** — stop the server without killing the app,
  start it again, or restart it on a different port (change the Port field,
  then Restart).
- **Open web UI / Copy URL** — open the deck in the computer's browser, or
  copy the URL to paste elsewhere.
- **Open data folder** — opens `~/.config/streamdeck-web/` in the file manager.
- **Server log** — live log lines from the server.
- **Quit** (or just close the window) — stops the server and exits.

No display (Docker, servers, SSH)? It just runs as a plain console server,
exactly as before. Flags: `--gui` forces the window, `--no-gui` forces the
console server even on a desktop.

## Docker

```bash
docker compose up -d --build
# then open http://<that-device-ip>:8120 from your tablet
```

With Home Assistant, put your values in a `.env` file next to `docker-compose.yml` (or edit the environment section):

```
HA_URL=http://homeassistant.local:8123
HA_TOKEN=your-long-lived-token
```

Or run the image directly:

```bash
docker build -t streamdeck-web .
docker run -d --name streamdeck-web -p 8120:8120 \
  -v ./config.json:/app/config.json -v ./addons:/app/addons \
  -e HA_URL=http://homeassistant.local:8123 -e HA_TOKEN=xxx \
  streamdeck-web
```

`config.json` and `addons/` are mounted as volumes so UI edits and new addons survive container rebuilds.

Or pull the prebuilt image (published by the `Build and publish Docker image`
workflow on every push to `main`):

```bash
docker pull ghcr.io/ocueye2/streamdeck-web:latest
docker run -d --name streamdeck-web -p 8120:8120 \
  -v ./config.json:/app/config.json -v ./addons:/app/addons \
  -e HA_URL=http://homeassistant.local:8123 -e HA_TOKEN=xxx \
  ghcr.io/ocueye2/streamdeck-web:latest
```

## GitHub Actions

- **Build AppImage** (`.github/workflows/appimage.yml`): runs the tests, then
  builds `StreamDeck-Web-x86_64.AppImage` with `appimage/build-appimage.sh`
  (PyInstaller → AppDir → appimagetool → `/health` smoke test). The file is
  uploaded as a run artifact on every push to `main`, and attached to the
  GitHub Release on `v*` tags.
- **Build and publish Docker image** (`.github/workflows/docker.yml`): runs
  the tests, then builds and pushes to `ghcr.io/ocueye2/streamdeck-web`
  (`:latest` on `main`, `:vX.Y.Z` and `:sha-…` on tags).

## How it works

- **Menus are a 2D grid.** Each menu has `x, y` in `config.json`. Swipe ← → ↑ ↓, use arrow keys, or tap the edge arrows to move to the next menu. Title is top-left, with a hint of which directions have menus.
- **Buttons are a grid** (`columns` in config, default 4). Each button has a label, an emoji icon you pick, and an action.
- **Edit mode:** tap ✏️ Edit (top right), then tap a button to change its label, icon, and action, or tap + Add button / + Add menu. Saved to `config.json`.

## Built-in actions

| type | what it does |
|---|---|
| `command` | Runs a shell command on the server device, e.g. `playerctl play-pause`, `loginctl lock-session` |
| `ha` | Home Assistant service: `domain` + `service` + `entity_id`, e.g. light/toggle/light.bed |
| `ha_scene` | Turns on a scene: `entity_id: scene.movie_night` |
| `ha_script` | Runs a script: `entity_id: script.good_night` |
| `navigate` | Moves to the menu in `direction` (up/down/left/right) |
| `url` | Opens a URL |
| `addon` | Runs an addon action (below) |

## Addons

Drop a folder in `addons/` — see `addons/README.md` and `addons/example_addon/`. An addon is `addon.json` (id, name, actions) + `main.py` with `handle(action, params, ctx)`. Buttons call it as `{"type":"addon","addon":"my_addon","action":"do_thing","params":{...}}`.

## Files

- `app.py` — Flask server + API (`/api/config`, `/api/press`, `/api/addons`, `/api/ha/*`, `/health`)
- `manager.py` — desktop manager window (status, stop/start/restart, log) — opens when a display is available
- `templates/index.html` — the whole UI (swipe nav, grid, editor, icon picker)
- `config.json` — menus, buttons, columns (edited in the UI)
- `addons/` — addon plugins

## Tests

```bash
pip install pytest && python3 -m pytest tests/ -q
```
14/14 pass in sandbox (HA test expects unconfigured without env vars).
