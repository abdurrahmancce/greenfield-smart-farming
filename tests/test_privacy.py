import struct
import vision
from conftest import H

JPEG_BODY = b"\xff\xdb\x00\x04\x00\x00" + b"\xff\xc0\x00\x0b\x08\x00\x01\x00\x01\x01\x01\x11\x00" + b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00" + b"\x12\x34" + b"\xff\xd9"
EXIF = b"\xff\xe1" + struct.pack(">H", 2 + 14) + b"Exif\x00\x00GPS-LAT-9999"[:14]


def _jpeg(with_exif=True):
    return b"\xff\xd8" + b"\xff\xe0\x00\x04\x00\x00" + (EXIF if with_exif else b"") + JPEG_BODY


def _png(extra=b""):
    def chunk(t, d): return struct.pack(">I", len(d)) + t + d + b"\x00\x00\x00\x00"
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", b"\x00" * 13) + extra + chunk(b"IDAT", b"\x00") + chunk(b"IEND", b"")


def test_jpeg_exif_is_removed_and_picture_kept():
    dirty, clean = _jpeg(True), vision.strip_metadata(_jpeg(True))
    assert b"GPS-LAT" in dirty and b"GPS-LAT" not in clean and b"Exif" not in clean
    assert clean == _jpeg(False) and clean.endswith(b"\x12\x34\xff\xd9")


def test_png_text_and_exif_chunks_are_removed():
    def chunk(t, d): return struct.pack(">I", len(d)) + t + d + b"\x00\x00\x00\x00"
    dirty = _png(chunk(b"tEXt", b"Location\x0023.7,90.4") + chunk(b"eXIf", b"GPS"))
    clean = vision.strip_metadata(dirty)
    assert b"Location" not in clean and b"eXIf" not in clean and clean == _png()


def test_garbage_and_damaged_input_is_returned_unchanged():
    assert vision.strip_metadata(b"not an image") == b"not an image"
    assert vision.strip_metadata(b"\xff\xd8\xff\xe1") == b"\xff\xd8\xff\xe1"


def test_logged_in_pages_are_not_cached_by_the_browser(client):
    client.post("/register", data={"name": "Priv Acy", "email": "p@x.co", "password": "Tr0ub4dor&3x",
                                   "confirm": "Tr0ub4dor&3x"}, headers=H)
    r = client.get("/dashboard")
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    assert "no-store" not in client.get("/static/css/style.css").headers.get("Cache-Control", "")
