# StreamDeck Web

A web-based Stream Deck. The server runs on the device you're controlling; the UI runs on any tablet, phone, or browser on the same network.

## Run

```bash
pip install -r requirements.txt
HA_URL=http://homeassistant.local:8123 HA_TOKEN=your-long-lived-token python3 app.py --port 8120
# then open http://<that-device-ip>:8120 from your tablet
```

No HA? It still works — command buttons and addons run, HA buttons report "not configured" until you set `HA_URL` / `HA_TOKEN`. The token stays server-side only, never sent to the browser.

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
- `templates/index.html` — the whole UI (swipe nav, grid, editor, icon picker)
- `config.json` — menus, buttons, columns (edited in the UI)
- `addons/` — addon plugins

## Tests

```bash
pip install pytest && python3 -m pytest tests/ -q
```
7/7 pass in sandbox (HA test expects unconfigured without env vars).
