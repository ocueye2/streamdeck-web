#!/usr/bin/env bash
# Build StreamDeck Web as a Linux AppImage.
#
# Same script runs locally and in .github/workflows/appimage.yml, so a
# release built on your machine matches the one CI builds.
#
#   bash appimage/build-appimage.sh
#   ./StreamDeck-Web-x86_64.AppImage            # run it
#
# Output: StreamDeck-Web-<version>-x86_64.AppImage (+ .zsync) in the repo
# root. The version comes from the VERSION file; the AppImage carries
# embedded update info (gh-releases-zsync) so Shelly on CachyOS — and
# AppImageUpdate — can find new releases.
# Config/addons live in ~/.config/streamdeck-web (created on first run
# from the bundled defaults) — the image itself is read-only.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

VERSION="$(tr -d '[:space:]' < "$ROOT/VERSION")"
APPIMAGE="${APPIMAGE_NAME:-StreamDeck-Web-${VERSION}-x86_64.AppImage}"
APPDIR="$ROOT/StreamDeckWeb.AppDir"

echo "== installing build deps (PyInstaller, Pillow) =="
python3 -m pip install --quiet pyinstaller pillow

echo "== building one-file binary with PyInstaller =="
python3 -m PyInstaller --noconfirm --clean appimage/streamdeck-web.spec

echo "== assembling AppDir =="
rm -rf "$APPDIR" squashfs-root
mkdir -p "$APPDIR/usr/bin" \
         "$APPDIR/usr/share/applications" \
         "$APPDIR/usr/share/icons/hicolor/256x256/apps"
cp dist/streamdeck-web "$APPDIR/usr/bin/streamdeck-web"
chmod +x "$APPDIR/usr/bin/streamdeck-web"
cp appimage/AppRun "$APPDIR/AppRun"
chmod +x "$APPDIR/AppRun"
# The desktop file's X-AppImage-Version= must match VERSION — Shelly
# compares it against the latest GitHub release to offer updates.
# (Plain Version= is the Desktop Entry spec version, e.g. 1.0 — "1.0.0"
# is not a valid spec version and appimagetool rejects the file.)
sed -e "s/^X-AppImage-Version=.*/X-AppImage-Version=${VERSION}/" appimage/streamdeck-web.desktop > "$APPDIR/streamdeck-web.desktop"
grep -q '^X-AppImage-Version=' "$APPDIR/streamdeck-web.desktop" || printf 'X-AppImage-Version=%s\n' "$VERSION" >> "$APPDIR/streamdeck-web.desktop"
cp "$APPDIR/streamdeck-web.desktop" "$APPDIR/usr/share/applications/streamdeck-web.desktop"
python3 appimage/make-icon.py "$APPDIR/streamdeck-web.png"
cp "$APPDIR/streamdeck-web.png" "$APPDIR/.DirIcon"
cp "$APPDIR/streamdeck-web.png" "$APPDIR/usr/share/icons/hicolor/256x256/apps/streamdeck-web.png"
# AppImages run as other users: everything in the AppDir must be world-readable
chmod 755 "$APPDIR/usr/bin/streamdeck-web"
chmod -R a+rX "$APPDIR"

echo "== fetching appimagetool =="
APPIMAGETOOL="$ROOT/.appimagetool.AppImage"
if [ ! -x "$APPIMAGETOOL" ]; then
  curl -fsSL -o "$APPIMAGETOOL" \
    https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage
  chmod +x "$APPIMAGETOOL"
fi
# appimagetool is itself an AppImage and needs FUSE to run directly;
# extract it once and run the extracted copy instead.
"$APPIMAGETOOL" --appimage-extract >/dev/null
APPIMAGETOOL_BIN="$ROOT/squashfs-root/AppRun"

echo "== building $APPIMAGE =="
# Embedded update info: Shelly (CachyOS) and AppImageUpdate read this to
# find new releases; appimagetool also writes the .zsync next to the image
# for delta updates. If no .zsync is produced the build still succeeds —
# Shelly falls back to checking the GitHub releases API.
UPDATE_INFO="gh-releases-zsync|ocueye2|streamdeck-web|latest|StreamDeck-Web-*-x86_64.AppImage.zsync"
ARCH=x86_64 "$APPIMAGETOOL_BIN" -u "$UPDATE_INFO" "$APPDIR" "$ROOT/$APPIMAGE"
chmod +x "$ROOT/$APPIMAGE"
if [ -f "$ROOT/$APPIMAGE.zsync" ]; then echo "zsync: $APPIMAGE.zsync"; else echo "WARNING: no .zsync generated"; fi
rm -rf "$ROOT/squashfs-root"

echo "== smoke test: extract, run, check /health =="
TEST_HOME="$(mktemp -d)"
"$ROOT/$APPIMAGE" --appimage-extract >/dev/null
PORT=8121 HOME="$TEST_HOME" timeout 15 squashfs-root/AppRun --port 8121 &
SERVER_PID=$!
trap 'kill $SERVER_PID 2>/dev/null; rm -rf squashfs-root "$TEST_HOME"' EXIT
for i in $(seq 1 20); do
  if curl -fsS "http://127.0.0.1:8121/health" >/dev/null 2>&1; then
    break
  fi
  sleep 0.5
done
curl -fsS "http://127.0.0.1:8121/health"
echo
kill $SERVER_PID 2>/dev/null || true
trap - EXIT
rm -rf squashfs-root "$TEST_HOME"

echo "== done: $ROOT/$APPIMAGE =="
ls -lh "$ROOT/$APPIMAGE"
