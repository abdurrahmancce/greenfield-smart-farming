"""Sign-in security: e-mail ownership proof, Google-only shortcuts, and robot protection."""
import re
from datetime import datetime, timedelta, timezone

import pytest

from conftest import A, H

PW = "Gf-test-pw-91"
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Chrome/130.0 Safari/537.36"}


@pytest.fixture()
def mail(client, monkeypatch):
    """Mail switched on; every message is captured instead of sent."""
    box = []
    monkeypatch.setattr(A, "MAIL_ENABLED", True)
    monkeypatch.setattr(A, "_deliver_mail", lambda to, subj, text, html, tag, link: box.append((to, tag, link)) or True)
    return box


def _signup(client, email="farmer@x.co", pw=PW):
    return client.post("/register", data={"name": "Farm Er", "email": email, "password": pw, "confirm": pw}, headers=H)


def _token(link):
    return link.rsplit("/", 1)[-1]


def _logged_in(client):
    return client.get("/dashboard").status_code == 200


def _row(email):
    return A.get_db().execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()


# ── e-mail ownership ─────────────────────────────────────────────────
def test_signup_gives_no_session_until_the_inbox_is_proven(client, mail):
    r = _signup(client)
    assert r.status_code == 302 and "/login" in r.headers["Location"]
    assert not _logged_in(client)
    assert _row("farmer@x.co")["email_verified"] == 0
    assert mail and mail[0][0] == "farmer@x.co" and "/verify-email/" in mail[0][2]


def test_correct_password_alone_does_not_log_in_an_unconfirmed_account(client, mail):
    _signup(client)
    mail.clear()
    r = client.post("/login", data={"email": "farmer@x.co", "password": PW}, headers=H)
    assert r.status_code == 403 and not _logged_in(client)
    assert len(mail) == 1                                              # a fresh link was sent


def test_link_plus_password_confirms_then_login_works(client, mail):
    _signup(client)
    tok = _token(mail[0][2])
    assert client.get(f"/verify-email/{tok}").status_code == 200       # GET only shows the form: link scanners cannot confirm
    assert _row("farmer@x.co")["email_verified"] == 0
    bad = client.post(f"/verify-email/{tok}", data={"password": "Wrong-pw-123"}, headers=H)
    assert bad.status_code == 403 and _row("farmer@x.co")["email_verified"] == 0
    ok = client.post(f"/verify-email/{tok}", data={"password": PW}, headers=H)
    assert ok.status_code == 302 and _row("farmer@x.co")["email_verified"] == 1
    assert client.post("/login", data={"email": "farmer@x.co", "password": PW}, headers=H).status_code == 302
    assert _logged_in(client)
    assert client.post(f"/verify-email/{tok}", data={"password": PW}, headers=H).status_code == 302   # link is single use
    assert _row("farmer@x.co")["verify_token"] is None


def test_attacker_who_signs_up_with_a_victims_address_cannot_get_in(client, mail):
    """The attacker knows the password but not the victim's inbox; the victim knows the inbox but not the password."""
    _signup(client, "victim@x.co", "Attacker-pw-777!")
    tok = _token(mail[0][2])
    victim = A.app.test_client()
    assert victim.get(f"/verify-email/{tok}").status_code == 200       # the victim even opens the link ...
    assert victim.post(f"/verify-email/{tok}", data={"password": "Victim-guess-1"}, headers=H).status_code == 403
    assert _row("victim@x.co")["email_verified"] == 0                  # ... still unconfirmed
    attacker = A.app.test_client()
    assert attacker.post("/login", data={"email": "victim@x.co", "password": "Attacker-pw-777!"}, headers=H).status_code == 403
    assert not _logged_in(attacker)


def test_forgot_password_link_also_proves_the_inbox(client, mail):
    _signup(client)
    mail.clear()
    client.post("/forgot-password", data={"email": "farmer@x.co"}, headers=H)
    tok = _token([m for m in mail if m[1] != "EMAIL VERIFY"][0][2]) if any(m[1] != "EMAIL VERIFY" for m in mail) else None
    if tok is None:                                                    # reset mail goes through send_reset_email -> _deliver_mail
        pytest.fail("no reset mail captured")
    new = "Brand-new-pw-55!"
    assert client.post(f"/reset-password/{tok}", data={"new_password": new, "confirm_password": new}, headers=H).status_code == 302
    assert _row("farmer@x.co")["email_verified"] == 1
    assert client.post("/login", data={"email": "farmer@x.co", "password": new}, headers=H).status_code == 302


def test_bad_or_expired_link_is_refused(client, mail):
    assert client.get("/verify-email/nonsense").status_code == 302
    _signup(client)
    tok = _token(mail[0][2])
    c = A.get_db()
    c.execute("UPDATE users SET verify_expires=?", ((datetime.now() - timedelta(hours=1)).isoformat(),)); c.commit()
    assert client.get(f"/verify-email/{tok}").status_code == 302


def test_resend_never_reveals_whether_an_address_exists(client, mail):
    _signup(client)
    mail.clear()
    a = client.post("/resend-verification", data={"email": "farmer@x.co"}, headers=H, follow_redirects=True)
    b = client.post("/resend-verification", data={"email": "nobody@x.co"}, headers=H, follow_redirects=True)
    assert len(mail) == 1 and mail[0][0] == "farmer@x.co"
    msg = lambda r: re.search(rb"If that address[^<]*", r.data).group(0)
    assert msg(a) == msg(b)


def test_changing_email_needs_the_new_inbox(client, mail):
    _signup(client)
    client.post(f"/verify-email/{_token(mail[0][2])}", data={"password": PW}, headers=H)
    client.post("/login", data={"email": "farmer@x.co", "password": PW}, headers=H)
    mail.clear()
    client.post("/profile", data={"action": "change_email", "new_email": "new@x.co", "password_confirm": PW}, headers=H)
    assert _row("farmer@x.co") is not None and _row("new@x.co") is None          # unchanged so far
    assert mail[0][0] == "new@x.co"
    other = A.app.test_client()
    assert other.post(f"/verify-email/{_token(mail[0][2])}", data={"password": "nope-nope-1"}, headers=H).status_code == 403
    assert other.post(f"/verify-email/{_token(mail[0][2])}", data={"password": PW}, headers=H).status_code == 302
    assert _row("new@x.co") is not None and _row("farmer@x.co") is None


def test_unconfirmed_admin_address_has_no_admin_powers(client, mail, monkeypatch):
    monkeypatch.setattr(A, "ADMIN_EMAILS", {"boss@x.co"})
    _signup(client, "boss@x.co")
    assert A.is_admin(_row("boss@x.co")) is False
    c = A.get_db(); c.execute("UPDATE users SET email_verified=1 WHERE email='boss@x.co'"); c.commit()
    assert A.is_admin(_row("boss@x.co")) is True


def test_an_old_session_of_an_unconfirmed_account_is_signed_out(client, mail):
    _signup(client)
    with client.session_transaction() as s:
        s["user_id"] = _row("farmer@x.co")["id"]; s["sv"] = 0
    assert client.get("/dashboard").status_code == 302


def test_google_and_demo_accounts_need_no_mail_link(client, mail):
    c = A.get_db()
    c.execute("INSERT INTO users (name,email,password,google_id) VALUES ('G','g@x.co','x','sub123')")
    c.execute("INSERT INTO users (name,email,password,role) VALUES ('D','d@demo.invalid','x','demo')")
    c.commit()
    A.init_db()
    assert _row("g@x.co")["email_verified"] == 1 and _row("d@demo.invalid")["email_verified"] == 1


def test_unconfirmed_signups_expire_but_old_accounts_do_not(client, mail):
    _signup(client, "stale@x.co")
    c = A.get_db()
    old = (datetime.now(timezone.utc) - timedelta(days=5)).strftime("%Y-%m-%d %H:%M:%S")
    c.execute("UPDATE users SET created_at=? WHERE email='stale@x.co'", (old,))
    c.execute("INSERT INTO users (name,email,password,created_at) VALUES ('L','legacy@x.co','x',?)", (old,))   # pre-feature account
    c.commit()
    _signup(client, "someone@x.co")                      # registering triggers the clean-up
    assert _row("stale@x.co") is None and _row("legacy@x.co") is not None


def test_without_a_mailer_signup_still_works_locally(client):
    assert _signup(client).headers["Location"].endswith("/dashboard") and _logged_in(client)


def test_bad_and_throwaway_addresses_are_refused(client, mail):
    for bad in ("not-an-email", "x@mailinator.com", "a b@x.co"):
        r = _signup(client, bad)
        assert r.status_code == 200
    assert A.get_db().execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0


# ── robots ───────────────────────────────────────────────────────────
@pytest.fixture()
def bots_on(client, monkeypatch):
    monkeypatch.setitem(A.app.config, "BOT_CHECK", True)
    return client


def _form_token(c, path="/login"):
    return re.search(rb'name="ft" value="([^"]+)"', c.get(path, headers=UA).data).group(1).decode()


def _login_post(c, **extra):
    data = {"email": "a@x.co", "password": "whatever-pw-1"}; data.update(extra)
    return c.post("/login", data=data, headers={**H, **UA})


def test_forms_carry_the_robot_traps(bots_on):
    html = bots_on.get("/login", headers=UA).data
    assert b'name="homepage_url"' in html and b'name="ft"' in html
    assert b'name="ft"' in bots_on.get("/register", headers=UA).data and b'name="ft"' in bots_on.get("/forgot-password", headers=UA).data


def test_a_post_without_the_form_token_is_refused(bots_on):
    assert _login_post(bots_on).status_code == 400
    assert _login_post(bots_on, ft="garbage").status_code == 400


def test_filled_honeypot_is_refused(bots_on, monkeypatch):
    monkeypatch.setattr(A, "BOT_MIN_SECONDS", 0)
    assert _login_post(bots_on, ft=_form_token(bots_on), homepage_url="http://spam").status_code == 400


def test_instant_submit_is_refused_but_a_human_pace_is_fine(bots_on, monkeypatch):
    tok = _form_token(bots_on)
    assert _login_post(bots_on, ft=tok).status_code == 400            # sent back in well under a second
    monkeypatch.setattr(A, "BOT_MIN_SECONDS", 0)
    assert _login_post(bots_on, ft=tok).status_code == 200            # normal wrong-password page


def test_scripts_and_scanners_are_refused(bots_on, monkeypatch):
    monkeypatch.setattr(A, "BOT_MIN_SECONDS", 0)
    tok = _form_token(bots_on)
    for ua in ("python-requests/2.32", "curl/8.5.0", "sqlmap/1.8", "", "x"):
        r = bots_on.post("/login", data={"email": "a@x.co", "password": "p", "ft": tok}, headers={**H, "User-Agent": ua})
        assert r.status_code == 400, ua


def test_turnstile_is_enforced_when_configured(bots_on, monkeypatch):
    monkeypatch.setattr(A, "BOT_MIN_SECONDS", 0)
    monkeypatch.setattr(A, "TURNSTILE_ON", True); monkeypatch.setattr(A, "TURNSTILE_SITE", "site"); monkeypatch.setattr(A, "TURNSTILE_SECRET", "sec")
    assert b'class="cf-turnstile"' in bots_on.get("/login", headers=UA).data
    assert "https://challenges.cloudflare.com" in bots_on.get("/login", headers=UA).headers["Content-Security-Policy"]
    monkeypatch.setattr(A, "_turnstile_ok", lambda tok, ip: tok == "good")
    tok = _form_token(bots_on)
    assert _login_post(bots_on, ft=tok).status_code == 400
    assert _login_post(bots_on, ft=tok, **{"cf-turnstile-response": "bad"}).status_code == 400
    assert _login_post(bots_on, ft=tok, **{"cf-turnstile-response": "good"}).status_code == 200


def test_turnstile_fails_closed_when_cloudflare_is_unreachable(monkeypatch):
    monkeypatch.setattr(A, "TURNSTILE_SECRET", "sec")
    def boom(*a, **k): raise OSError("down")
    monkeypatch.setattr(A.requests, "post", boom)
    assert A._turnstile_ok("anything", "1.2.3.4") is False and A._turnstile_ok("", "1.2.3.4") is False


def test_csp_without_turnstile_stays_closed(client):
    csp = client.get("/login").headers["Content-Security-Policy"]
    assert "cloudflare" not in csp and "frame-src 'none'" in csp


def test_robots_txt_keeps_private_pages_out_of_search(client):
    r = client.get("/robots.txt")
    assert r.status_code == 200 and b"Disallow: /admin" in r.data and b"Disallow: /api/" in r.data


def test_visitor_is_told_what_to_do_when_the_robot_check_did_not_finish(bots_on, monkeypatch):
    monkeypatch.setattr(A, "BOT_MIN_SECONDS", 0)
    monkeypatch.setattr(A, "TURNSTILE_ON", True); monkeypatch.setattr(A, "TURNSTILE_SITE", "site"); monkeypatch.setattr(A, "TURNSTILE_SECRET", "sec")
    monkeypatch.setattr(A, "_turnstile_ok", lambda tok, ip: False)
    tok = _form_token(bots_on)
    missing = _login_post(bots_on, ft=tok)
    assert missing.status_code == 400 and b"security check did not finish" in missing.data
    failed = _login_post(bots_on, ft=tok, **{"cf-turnstile-response": "x"})
    assert failed.status_code == 400 and b"security check did not finish" in failed.data
    stale = _login_post(bots_on, ft="old-token")
    assert b"open for too long" in stale.data or b"security check did not finish" in stale.data


def test_turnstile_reason_codes_reach_the_log_but_not_the_secret(monkeypatch, capsys):
    class R:
        ok = True; status_code = 200
        def json(self): return {"success": False, "error-codes": ["invalid-input-secret"]}
    monkeypatch.setattr(A, "TURNSTILE_SECRET", "sup3r-s3cret")
    monkeypatch.setattr(A.requests, "post", lambda *a, **k: R())
    assert A._turnstile_ok("tok", "1.2.3.4") is False
    out = capsys.readouterr().out
    assert "invalid-input-secret" in out and "sup3r-s3cret" not in out


def test_the_form_script_waits_for_the_token_and_is_served_from_this_site(bots_on, monkeypatch):
    monkeypatch.setattr(A, "TURNSTILE_ON", True); monkeypatch.setattr(A, "TURNSTILE_SITE", "site")
    html = bots_on.get("/login", headers=UA).data
    assert b'data-callback="gfTsDone"' in html and b"/static/js/botguard.js" in html
    assert bots_on.get("/static/js/botguard.js").status_code == 200
