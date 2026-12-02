import io, json, sys
from pathlib import Path
import pytest
sys.path.insert(0, "..")
import app as appmod
from app import app

c = app.test_client()
ROOT = Path(__file__).resolve().parent.parent

# A real 1x1 transparent PNG (67 bytes).
PNG_1PX = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000a49444154789c6300000002000100e527d15a0000000049454e44ae426082")

@pytest.fixture
def isolated_uploads(tmp_path, monkeypatch):
    icons = tmp_path / "icons" / "uploads"
    bgs = tmp_path / "backgrounds"
    monkeypatch.setattr(appmod, "ICON_UPLOAD_DIR", icons)
    monkeypatch.setattr(appmod, "BG_UPLOAD_DIR", bgs)
    return icons, bgs

@pytest.fixture
def isolated_config(tmp_path, monkeypatch):
    cfg = json.loads((ROOT / "config.json").read_text())
    dest = tmp_path / "config.json"
    dest.write_text(json.dumps(cfg))
    monkeypatch.setattr(appmod, "CONFIG_FILE", dest)
    return cfg, dest

def _upload(data, kind="icon"):
    return c.post("/api/upload", data={"file": data, "kind": kind},
                  content_type="multipart/form-data")

def test_upload_icon_png(isolated_uploads):
    icons, _ = isolated_uploads
    r = _upload((io.BytesIO(PNG_1PX), "x.png"))
    assert r.json["ok"] is True
    url = r.json["url"]
    assert url.startswith("/uploads/icon/") and url.endswith(".png")
    assert list(icons.iterdir()) and icons.joinpath(Path(url).name).is_file()
    got = c.get(url)
    assert got.status_code == 200 and got.content_type.startswith("image/png")

def test_upload_background_png(isolated_uploads):
    _, bgs = isolated_uploads
    r = _upload((io.BytesIO(PNG_1PX), "bg.png"), kind="background")
    assert r.json["ok"] is True
    assert r.json["url"].startswith("/uploads/background/")
    assert bgs.joinpath(Path(r.json["url"]).name).is_file()

def test_upload_rejects_non_image(isolated_uploads):
    r = _upload((io.BytesIO(b"not an image at all"), "x.png"))
    assert r.status_code == 400 and "not an image" in r.json["error"]

def test_upload_rejects_bad_extension(isolated_uploads):
    r = _upload((io.BytesIO(PNG_1PX), "x.exe"))
    assert r.status_code == 400 and "only image files" in r.json["error"]

def test_upload_rejects_oversized(isolated_uploads, monkeypatch):
    monkeypatch.setattr(appmod, "MAX_UPLOAD_BYTES", 10)
    r = _upload((io.BytesIO(PNG_1PX), "x.png"))
    assert r.status_code == 400 and "too large" in r.json["error"]

def test_upload_ignores_traversal_name(isolated_uploads):
    # The saved name is a fresh UUID — nothing from the upload is
    # trusted for it — so a hostile filename cannot escape the dir.
    r = _upload((io.BytesIO(PNG_1PX), "../../evil.png"))
    assert r.json["ok"] is True and ".." not in r.json["url"]

def test_upload_serve_404(isolated_uploads):
    assert c.get("/uploads/icon/nope.png").status_code == 404
    assert c.get("/uploads/icon/x..png").status_code == 404
    assert c.get("/uploads/other/x.png").status_code == 404

def test_icon_image_wins_in_icons_endpoint(isolated_config):
    # An uploaded icon image beats the add-on's icon() for that button.
    cfg, _ = isolated_config
    cfg["menus"][0]["buttons"][0]["icon_image"] = "/uploads/icon/fake.png"
    assert c.post("/api/config", json=cfg).json["ok"] is True
    icons = c.get("/api/icons?menu_id=home").json
    assert icons["b1"] == '<img src="/uploads/icon/fake.png" alt="" draggable="false">'

def test_background_image_roundtrips_in_config(isolated_config):
    cfg, _ = isolated_config
    cfg["background_image"] = "/uploads/background/x.png"
    assert c.post("/api/config", json=cfg).json["ok"] is True
    assert c.get("/api/config").json["background_image"] == "/uploads/background/x.png"

def test_settings_drawer_and_icon_upload_in_template():
    html = c.get("/").text
    assert 'id="settingsView"' in html and 'id="setCols"' in html and 'id="bgFile"' in html
    assert 'id="drawer"' in html and 'id="palList"' in html and 'dragGhost' in html
    assert 'id="fIconFile"' in html and 'id="fIconPreview"' in html
    assert 'applyBackground' in html and 'palPointerDown' in html
