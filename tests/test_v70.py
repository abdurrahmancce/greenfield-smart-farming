"""v70: the GreenField logo is the app icon, the favicon and the brand mark everywhere."""
import json
import os
import re

from PIL import Image

import app as A
from conftest import H
from test_v62 import _user


def _read(p):
    with open(p, encoding="utf-8") as fh:
        return fh.read()


def test_manifest_icons_exist_with_the_stated_size():
    for ic in json.loads(_read("static/manifest.json"))["icons"]:
        path = ic["src"].split("?")[0].lstrip("/"); assert os.path.exists(path), path
        w, h = (int(x) for x in ic["sizes"].split("x")); assert Image.open(path).size == (w, h), path


def test_logo_files_are_real_and_small_enough():
    for p, size in (("static/icons/apple-touch-icon.png", (180, 180)), ("static/icons/badge-96.png", (96, 96)), ("static/img/logo-mark-128.png", (128, 128))):
        assert Image.open(p).size == size
    assert Image.open("static/img/og-card.jpg").size == (1200, 630) and os.path.getsize("static/img/og-card.jpg") < 150_000
    assert os.path.getsize("static/img/logo-mark-128.png") < 40_000 and os.path.getsize("static/icons/icon-192.png") < 60_000
    ai = Image.open("static/icons/apple-touch-icon.png"); assert ai.mode in ("RGB", "P") and "transparency" not in ai.info   # iOS turns transparency black
    assert Image.open("static/icons/icon-192.png").convert("RGBA").getpixel((0, 0))[3] == 0              # the round emblem has see-through corners
    assert Image.open("static/icons/icon-maskable-192.png").convert("RGBA").getpixel((0, 0))[:3] == (255, 255, 255)


def test_favicon_route_and_links(client):
    r = client.get("/favicon.ico"); assert r.status_code == 200 and r.mimetype == "image/x-icon" and r.data[:4] == b"\x00\x00\x01\x00"
    for p in ("base", "login", "register", "index", "legal"):
        assert "/static/favicon.ico" in _read(f"templates/{p}.html"), p


def test_pages_show_the_logo_instead_of_the_seedling_icon(client):
    for p in ("login", "register", "index"):
        r = client.get({"login": "/login", "register": "/register", "index": "/"}[p]); assert r.status_code == 200
        assert b"logo-mark" in r.data, p
    c = _user("logo1@x.co"); html = c.get("/dashboard").get_data(as_text=True)
    assert "logo-mark-128.png" in html and 'class="fas fa-seedling" style="color:#fff"' not in html


def test_home_page_has_a_share_card(client):
    html = client.get("/").get_data(as_text=True)
    assert 'property="og:image"' in html and "og-card.jpg" in html and 'name="twitter:card"' in html
    assert re.search(r'og:image" content="https://[^"]+/static/img/og-card\.jpg', html)


def test_reports_carry_the_logo_inline():
    assert A.app.jinja_env.globals["LOGO_MARK_URI"].startswith("data:image/png;base64,")
    for p in ("statement_print", "poultry_report", "livestock_report", "report"):
        assert "LOGO_MARK_URI" in _read(f"templates/{p}.html"), p


def test_mail_has_the_logo_only_for_https_links_and_stays_escaped():
    html = A._mail_page("Rahim", "Verify", "Press the button", "Verify", "https://x.example/verify/abc", "foot")
    assert 'src="https://x.example/static/img/logo-mark-128.png"' in html
    plain = A._mail_page("Rahim", "Verify", "Press the button", "Verify", "http://localhost/verify/abc", "foot")
    assert "<img" not in plain
    evil = A._mail_page("x", "t", "l", "b", 'https://a.example"><script>alert(1)</script>/x', "f")
    assert "<script>" not in evil


def test_service_worker_has_a_new_version_and_the_badge():
    sw = _read("static/sw.js")
    assert int(re.search(r"const VERSION = 'v(\d+)'", sw).group(1)) >= 17 and "badge-96.png" in sw and "icon-512" not in sw
