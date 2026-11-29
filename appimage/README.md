# AppImage packaging

Builds `StreamDeck-Web-x86_64.AppImage` — a single portable executable for
Linux desktops, no install step, no Docker needed. The same script runs in
`.github/workflows/appimage.yml`, so CI builds the exact same file.

## Build locally

```bash
bash appimage/build-appimage.sh
./StreamDeck-Web-x86_64.AppImage
```

Then open `http://<that-computer-ip>:8120` from your tablet.

## Run

```bash
chmod +x StreamDeck-Web-x86_64.AppImage
HA_URL=http://homeassistant.local:8123 HA_TOKEN=xxx ./StreamDeck-Web-x86_64.AppImage
# flags work too: ./StreamDeck-Web-x86_64.AppImage --port 8120 --host 0.0.0.0
```

On a desktop this opens a small manager window: server status and URL,
Stop / Start / Restart, Open web UI, Copy URL, a live server log, and Quit
(closing the window stops the server). No display — e.g. over SSH — and it
just runs as a console server instead. `--gui` forces the window,
`--no-gui` forces the console server.

## Where your stuff lives

The AppImage is read-only when mounted, so your config and addons live
outside it, in `~/.config/streamdeck-web/` (or `$STREAMDECK_DATA_DIR`).
On first run the bundled defaults are copied there — Home / Lights / Media
menus and the example addon — and the in-UI editor saves back to that folder.
Delete that folder to reset to defaults.

## Files

- `AppRun` — entry point inside the image
- `streamdeck-web.desktop` — desktop file (name, icon, categories)
- `streamdeck-web.spec` — PyInstaller spec (one-file Flask binary)
- `make-icon.py` — generates the 256×256 icon at build time
- `build-appimage.sh` — full build: PyInstaller → AppDir → appimagetool → smoke test
