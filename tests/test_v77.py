"""v77: the signed-in user lookup must not download the profile photo (it used up the database's free download allowance)."""
import base64
import io
from conftest import A, H
from test_v56 import _login


def _big_photo():
    from PIL import Image
    buf = io.BytesIO(); Image.effect_noise((900, 900), 90).convert("RGB").save(buf, "JPEG", quality=95)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def test_current_user_reads_only_a_short_tail_of_the_photo(client):
    _login(client, "av77@x.co")
    photo = _big_photo()
    assert len(photo) > 150_000
    cn = A.get_db(); cn.execute("UPDATE users SET avatar_photo=? WHERE email=?", (photo, "av77@x.co")); cn.commit(); cn.close()
    with A.app.test_request_context("/"):
        from flask import session
        cn = A.get_db(); uid = cn.execute("SELECT id FROM users WHERE email=?", ("av77@x.co",)).fetchone()["id"]; cn.close()
        session["user_id"] = uid
        u = A.current_user()
        assert 0 < len(u["avatar_photo"]) <= 200 and u["avatar_len"] == len(photo) and u["avatar_photo"] == photo[-200:]


def test_pages_still_show_the_photo_and_the_image_route_still_serves_it(client):
    _login(client, "av77b@x.co")
    photo = _big_photo()
    cn = A.get_db(); cn.execute("UPDATE users SET avatar_photo=? WHERE email=?", (photo, "av77b@x.co")); cn.commit()
    uid = cn.execute("SELECT id FROM users WHERE email=?", ("av77b@x.co",)).fetchone()["id"]; cn.close()
    html = client.get("/plans").get_data(as_text=True)
    assert "/avatar/%d?v=" % uid in html
    r = client.get("/avatar/%d" % uid)
    assert r.status_code == 200 and r.mimetype.startswith("image/") and len(r.data) < 400_000
    assert client.get("/api/notify").status_code == 200


def test_no_photo_means_no_avatar_url(client):
    _login(client, "av77c@x.co")
    assert "/avatar/" not in client.get("/plans").get_data(as_text=True)
