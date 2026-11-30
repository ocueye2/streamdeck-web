# AppImage packaging

Builds `StreamDeck-Web-<version>-x86_64.AppImage` — a single portable
executable for Linux desktops, no install step, no Docker needed. The
same script runs in `.github/workflows/appimage.yml`, so CI builds the
exact same file. The version comes from the `VERSION` file at the repo
root (currently 1.0.3).

## Build locally

```bash
bash appimage/build-appimage.sh
./StreamDeck-Web-1.0.0-x86_64.AppImage
```

Then open `http://<that-computer-ip>:8120` from your tablet.

## Run

```bash
chmod +x StreamDeck-Web-1.0.0-x86_64.AppImage
HA_URL=http://homeassistant.local:8123 HA_TOKEN=xxx ./StreamDeck-Web-1.0.0-x86_64.AppImage
# flags work too: ./StreamDeck-Web-1.0.0-x86_64.AppImage --port 8120 --host 0.0.0.0
```

On a desktop this opens a small manager window: server status and URL,
Stop / Start / Restart, Open web UI, Copy URL, a live server log, and Quit
(closing the window stops the server). No display — e.g. over SSH — and it
just runs as a console server instead. `--gui` forces the window,
`--no-gui` forces the console server.

## Versions & updates (Shelly / CachyOS)

The version lives in the `VERSION` file at the repo root and is baked
into the AppImage filename, the desktop file's `X-AppImage-Version=`, and
the `/health` endpoint. The build embeds update info
(`gh-releases-zsync|ocueye2|streamdeck-web|latest|…`) and writes a
`.zsync` file next to the AppImage, so Shelly on CachyOS can track the
GitHub releases feed (`ocueye2/streamdeck-web`) and offer updates —
including delta updates via the `.zsync`. See `../README.md` (CachyOS
section) and `../aur/PKGBUILD` for the AUR route.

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
