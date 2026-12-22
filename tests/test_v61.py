"""v61: the owner gets an e-mail when somebody asks for Pro (so it is not missed while the site is closed)."""
from conftest import A, H


def _user(email, name="N"):
    c = A.app.test_client()
    c.post("/register", data={"name": name, "email": email, "password": "Gf-test-pw-91", "confirm": "Gf-test-pw-91"}, headers=H)
    return c


def _capture(monkeypatch, admins=("boss@x.co",)):
    sent = []
    monkeypatch.setattr(A, "ADMIN_EMAILS", set(admins))
    monkeypatch.setattr(A, "_throttle_hits", {})
    monkeypatch.setattr(A, "_run_bg_real", A.__dict__.get("_run_bg_real") or A._run_bg, raising=False)
    monkeypatch.setattr(A, "_run_bg", lambda fn, *a: fn(*a))                                   # no thread in tests
    monkeypatch.setattr(A, "_deliver_mail", lambda to, subj, text, html, tag, link: sent.append(dict(to=to, subj=subj, text=text, html=html, link=link)) or True)
    return sent


def test_request_sends_one_mail_to_each_owner_address(client, monkeypatch):
    sent = _capture(monkeypatch, ("boss@x.co", "second@x.co"))
    _user("boss@x.co"); f = _user("farmer@x.co", "Rahim")
    f.post("/plans/request", data={"note": "I run 4 sheds"}, headers=H)
    assert sorted(m["to"] for m in sent) == ["boss@x.co", "second@x.co"]
    m = sent[0]
    assert m["subj"] == "New Pro request on GreenField"
    assert "Rahim" in m["text"] and "farmer@x.co" in m["text"] and "I run 4 sheds" in m["text"] and m["link"].endswith("/admin#plans")
    f.post("/plans/request", data={"note": "again"}, headers=H)                                # already waiting -> no second mail
    assert len(sent) == 2


def test_nothing_a_visitor_typed_can_reach_the_subject_or_break_the_html(client, monkeypatch):
    sent = _capture(monkeypatch)
    _user("boss@x.co"); f = _user("evil@x.co", "<script>alert(1)</script>")
    f.post("/plans/request", data={"note": "x\r\nBcc: attacker@x.co\r\n<img src=x onerror=alert(1)>"}, headers=H)
    m = sent[0]
    assert "\n" not in m["subj"] and "Bcc" not in m["subj"] and "evil" not in m["subj"]
    assert "<script>" not in m["html"] and "<img" not in m["html"] and "&lt;script&gt;" in m["html"]
    assert "\r" not in m["text"].split("\n\n")[1]                                               # note collapsed to one line


def test_no_mail_without_an_owner_address_and_a_flood_is_capped(client, monkeypatch):
    sent = _capture(monkeypatch, ())
    f = _user("farmer@x.co"); f.post("/plans/request", data={}, headers=H)
    assert sent == []                                                                          # request still saved, just no mail
    assert A.get_db().execute("SELECT COUNT(*) FROM plan_requests").fetchone()[0] == 1
    sent = _capture(monkeypatch)
    for i in range(25):
        assert A.send_plan_request_email("N%d" % i, "n%d@x.co" % i, "") in (True, False)
    assert len(sent) == 20                                                                     # 20 an hour, however many requests


def test_a_mail_failure_never_breaks_the_request(client, monkeypatch):
    import time
    sent = _capture(monkeypatch)
    monkeypatch.setattr(A, "_run_bg", A._run_bg_real)                                          # the real background runner
    def boom(*a, **k): raise RuntimeError("mail down")
    monkeypatch.setattr(A, "_deliver_mail", boom)
    _user("boss@x.co"); f = _user("farmer@x.co")
    r = f.post("/plans/request", data={}, headers=H)
    assert r.status_code == 302
    time.sleep(0.3)                                                                            # the thread fails quietly
    assert A.get_db().execute("SELECT COUNT(*) FROM plan_requests WHERE status='open'").fetchone()[0] == 1


def test_the_mail_runs_after_the_page_is_answered():
    import threading, time
    seen = {}
    def job(): seen["thread"] = threading.current_thread().name; seen["main"] = threading.main_thread().name
    A._run_bg_real(job)
    for _ in range(40):
        if seen: break
        time.sleep(0.05)
    assert seen and seen["thread"] != seen["main"]
