"""v68: a large profile photo is served small and cached."""
import base64
import io
import os

from conftest import A
from test_v62 import _user, _uid


def _big_png():
    from PIL import Image
    im = Image.frombytes("RGB", (1200, 1200), os.urandom(1200 * 1200 * 3))       # noise: does not compress
    out = io.BytesIO(); im.save(out, "PNG"); return out.getvalue()


def _store(email, raw):
    cn = A.get_db()
    cn.execute("UPDATE users SET avatar_photo=? WHERE id=?", ("data:image/png;base64," + base64.b64encode(raw).decode(), _uid(email)))
    cn.commit(); cn.close()


def test_large_photo_is_served_small_and_cached(client):
    c = _user("av1@x.co"); raw = _big_png(); assert len(raw) > 1_000_000
    _store("av1@x.co", raw)
    r = c.get(f"/avatar/{_uid('av1@x.co')}")
    assert r.status_code == 200 and len(r.data) < 120_000 and r.mimetype == "image/jpeg"
    assert "immutable" in r.headers["Cache-Control"] and r.headers.get("ETag")
    r2 = c.get(f"/avatar/{_uid('av1@x.co')}", headers={"If-None-Match": r.headers["ETag"]})
    assert r2.status_code == 304 and not r2.data


def test_small_photo_is_left_alone_and_others_cannot_read_it(client):
    c = _user("av2@x.co"); other = _user("av3@x.co")
    from PIL import Image
    out = io.BytesIO(); Image.new("RGB", (40, 40), "green").save(out, "PNG"); raw = out.getvalue()
    _store("av2@x.co", raw)
    r = c.get(f"/avatar/{_uid('av2@x.co')}")
    assert r.status_code == 200 and r.data == raw and r.mimetype == "image/png"
    assert other.get(f"/avatar/{_uid('av2@x.co')}").status_code == 404


def test_damaged_big_photo_is_served_as_stored(client):
    c = _user("av4@x.co"); junk = b"\x89PNG\r\n\x1a\n" + os.urandom(200_000)
    _store("av4@x.co", junk)
    r = c.get(f"/avatar/{_uid('av4@x.co')}")
    assert r.status_code == 200 and r.data == junk


def test_full_size_is_sharper_and_opaque_png_becomes_jpeg(client):
    from PIL import Image
    c = _user("av5@x.co")
    im = Image.frombytes("RGBA", (1200, 1200), os.urandom(1200 * 1200 * 4)); im.putalpha(255)       # a photo saved as PNG with an unused alpha channel
    out = io.BytesIO(); im.save(out, "PNG"); _store("av5@x.co", out.getvalue())
    uid = _uid("av5@x.co")
    small = c.get(f"/avatar/{uid}"); big = c.get(f"/avatar/{uid}?s=full")
    assert small.mimetype == "image/jpeg" and big.mimetype == "image/jpeg"
    assert Image.open(io.BytesIO(small.data)).size[0] == 320 and Image.open(io.BytesIO(big.data)).size[0] == 1200
    assert len(small.data) < len(big.data)


def test_preview_is_full_screen_and_asks_for_the_sharp_picture():
    base = open("templates/base.html", encoding="utf-8").read()
    assert "width: 100vw; height: 100vh" in base and "object-fit: contain" in base and "s=full" in base
    assert "max-width: min(420px" not in base
