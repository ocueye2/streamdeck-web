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
tag — files are versioned, e.g. `StreamDeck-Web-1.0.0-x86_64.AppImage`)
or from the `Build AppImage` workflow run (Artifacts), or build it
yourself:

```bash
bash appimage/build-appimage.sh
chmod +x StreamDeck-Web-1.0.0-x86_64.AppImage
HA_URL=http://homeassistant.local:8123 HA_TOKEN=your-long-lived-token ./StreamDeck-Web-1.0.0-x86_64.AppImage
# flags work too: ./StreamDeck-Web-1.0.0-x86_64.AppImage --port 8120 --host 0.0.0.0
# then open http://<that-computer-ip>:8120 from your tablet
```

Your config and addons live outside the read-only image, in
`~/.config/streamdeck-web/` (or `$STREAMDECK_DATA_DIR`). First run copies
the bundled defaults there (Home / Lights / Media menus + example addon);
the in-UI editor saves back to that folder. Delete it to reset to defaults.

## CachyOS (Shelly) — auto-updates

On CachyOS, Shelly (the pre-installed package manager) can keep
StreamDeck Web updated automatically. It tracks the GitHub releases feed
and compares the `X-AppImage-Version` in the app's desktop file against
the latest release; release assets are versioned
(`StreamDeck-Web-1.0.0-x86_64.AppImage`) and ship with a `.zsync` file
plus embedded update info for delta updates.

In Shelly: **AppImages → add → Repository**, enter
`ocueye2/streamdeck-web`, install the AppImage. After that, Shelly's
AppImage page (and Upgrade All) offers new releases as they are tagged.
The app shows its version in the manager window title and in the web UI
status bar, and `/health` reports it.

Prefer a native package? `aur/` holds a PKGBUILD that installs the
release AppImage system-wide (`/opt/streamdeck-web`, desktop file +
icon). It is not on the AUR yet — submitting it needs an AUR account;
see the note at the top of `aur/PKGBUILD`. Once it is on the AUR, Shelly
updates it like any other AUR package.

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
  builds `StreamDeck-Web-<version>-x86_64.AppImage` with `appimage/build-appimage.sh`
  (PyInstaller → AppDir → appimagetool → `/health` smoke test). The file —
  plus its `.zsync` — is uploaded as a run artifact on every push to `main`,
  and attached to the GitHub Release on `v*` tags. The AppImage carries
  embedded update info (`gh-releases-zsync`) so Shelly on CachyOS can track
  releases.
- **Build and publish Docker image** (`.github/workflows/docker.yml`): runs
  the tests, then builds and pushes to `ghcr.io/ocueye2/streamdeck-web`
  (`:latest` on `main`, `:vX.Y.Z` and `:sha-…` on tags).

## How it works

- **Menus are a 2D grid.** Each menu has `x, y` in `config.json`. Swipe ← → ↑ ↓, use arrow keys, or tap the edge arrows to move to the next menu. Title is top-left, with a hint of which directions have menus.
- **Buttons are a grid** (`columns` in config, default 4 — change it in ⚙️ Settings). Each button has a label, a fallback emoji icon you pick, and an action — and every action is an addon. Whatever an addon returns — a command's first line, a test summary, a sensor state — shows under the label as the button's result, and stays there until the button is pressed again. The button's icon itself is HTML from the addon's `icon()` function, so it can show live state too — or upload your own picture as the button's icon (in the editor, "Icon image"), which wins over the add-on's icon.
- **Add buttons from the drawer:** tap ☰ Add (top left) and drag an item onto the grid — or just tap it — to add a button for that add-on action, dropped where you point. Works with a finger on a tablet (pointer drag, not HTML5 drag-and-drop).
- **Settings (⚙️):** grid columns (2–8) and a background image for the deck (upload a picture; leave empty for the default dotted background).
- **Edit mode:** tap ✏️ Edit (top right), then tap a button to change its label, fallback icon, and action, or tap + Add button / + Add menu. Pick the addon and the action, then fill in that action's arguments. Saved to `config.json`.

## Addons

Every command is an addon, and addons are Python — see `addons/README.md` and `addons/example_addon/`. An addon is `addon.json` (id, name, actions with their configurable `args`, optional `settings`) + `main.py`, which defines `icon(action, args, settings)` (the button's icon as HTML) and `run(action, args, settings)` (what happens when the button is pressed, with the arguments chosen in the web UI). Buttons call it as `{"type":"addon","addon":"my_addon","action":"do_thing","params":{...}}`.

The bundled addons are addons like any other — the core has no special cases for them: `command` (runs a shell command on the server device), `navigate` (moves to another menu), `url` (opens a URL), `tests` (runs the app's pytest suite), `homeassistant` (services, scenes, scripts, state — the state icon shows the live value), and `example_addon` (the template).

## Files

- `app.py` — Flask server + API (`/api/config`, `/api/press`, `/api/addons`, `/api/icons`, `/api/upload`, `/uploads/<kind>/<name>`, `/health`)
- `manager.py` — desktop manager window (status, stop/start/restart, log) — opens when a display is available
- `templates/index.html` — the whole UI (swipe nav, grid, editor, icon picker, add drawer, settings)
- `config.json` — menus, buttons, columns, background_image (edited in the UI)
- `addons/` — addon plugins
- `VERSION` — release version (single source of truth; the desktop file,
  AppImage name, and `/health` all read it)
- `aur/` — AUR PKGBUILD (+ `.SRCINFO`) installing the release AppImage

## Releasing a new version

1. Bump `VERSION` (e.g. `1.1.0`) and the `X-AppImage-Version=` line in
   `appimage/streamdeck-web.desktop` to match — the tests enforce this.
2. Commit and push to `main`.
3. Tag it and push the tag: `git tag v1.1.0 && git push origin v1.1.0`
   (or create the release in the GitHub web UI). CI builds the AppImage +
   `.zsync` and the Docker image, and attaches the AppImage to the
   `v1.1.0` release.
4. Shelly on CachyOS picks the new release up from the GitHub feed.
   If the AUR package is live, bump `pkgver` in `aur/PKGBUILD`,
   run `updpkgsums`, regenerate `.SRCINFO`, and push the AUR repo.

## Tests

```bash
pip install pytest && python3 -m pytest tests/ -q
```
73/73 pass in sandbox (HA tests run against a fake Home Assistant server; the unconfigured case expects the "not configured" error without env vars).
