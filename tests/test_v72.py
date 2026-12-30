"""v72: farm sections (crop, chicken, duck, cattle, goat)."""
import datetime as dt
from conftest import A, H
import realdata
import sections as S
from test_v56 import _login


def _d(n=20):
    return (realdata.bd_today() - dt.timedelta(days=n)).isoformat()


def _batch(c, kind, name):
    c.post("/poultry/add", data={"name": name, "kind": kind, "start_date": _d(), "count": "50", "chick_price": "30"}, headers=H)


def _group(c, kind, name):
    c.post("/livestock/add", data={"name": name, "kind": kind, "start_date": _d(), "count": "5", "unit_cost": "9000"}, headers=H)


def _sections(c, *keys):
    return c.post("/farm/setup", data={"sections": list(keys)}, headers=H)


def test_pure_rules():
    assert S.parse("crop,duck,bogus,duck") == ["crop", "duck"]
    assert S.dump(["duck", "crop"]) == "crop,duck"
    assert S.section_of_poultry("duck_meat") == "duck" and S.section_of_poultry("broiler") == "chicken"
    assert S.section_of_livestock("dairy_goat") == "goat" and S.section_of_livestock("dairy_cow") == "cattle"
    assert S.home_path("crop") == "/dashboard" and S.home_path("goat") == "/livestock"
    assert S.detect(True, ["layer"], ["goat"]) == ["crop", "chicken", "goat"]
    assert S.detect(False, [], []) == []
    assert S.pick_current(["crop", "duck"], "duck") == "duck" and S.pick_current(["crop"], "duck") == "crop"


def test_login_required_and_validation(client):
    assert client.get("/farm").status_code in (302, 401)
    _login(client, "sec1@x.co")
    assert client.get("/farm").status_code == 200
    r = _sections(client)                                   # nothing ticked -> refused, nothing saved
    assert r.status_code in (200, 302)
    cn = A.get_db(); row = cn.execute("SELECT farm_types FROM users WHERE email=?", ("sec1@x.co",)).fetchone(); cn.close()
    assert (row["farm_types"] or "") == ""
    _sections(client, "duck", "nonsense")
    cn = A.get_db(); row = cn.execute("SELECT farm_types FROM users WHERE email=?", ("sec1@x.co",)).fetchone(); cn.close()
    assert row["farm_types"] == "duck"


def test_chicken_and_duck_are_separate(client):
    _login(client, "sec2@x.co")
    _batch(client, "broiler", "ChickenBatch")
    _batch(client, "duck", "DuckBatch")
    _sections(client, "chicken", "duck")
    client.get("/section/duck")
    h = client.get("/poultry").get_data(as_text=True)
    assert "DuckBatch" in h and "ChickenBatch" not in h
    client.get("/section/chicken")
    h = client.get("/poultry").get_data(as_text=True)
    assert "ChickenBatch" in h and "DuckBatch" not in h
    cn = A.get_db(); n = cn.execute("SELECT COUNT(*) FROM poultry_batches").fetchone()[0]; cn.close()
    assert n >= 2                                            # nothing was moved or deleted


def test_cattle_and_goat_are_separate(client):
    _login(client, "sec3@x.co")
    _group(client, "dairy_cow", "CowGroup")
    _group(client, "goat", "GoatGroup")
    _sections(client, "cattle", "goat")
    client.get("/section/goat")
    h = client.get("/livestock").get_data(as_text=True)
    assert "GoatGroup" in h and "CowGroup" not in h
    client.get("/section/cattle")
    h = client.get("/livestock").get_data(as_text=True)
    assert "CowGroup" in h and "GoatGroup" not in h


def test_cannot_switch_to_a_section_you_did_not_choose(client):
    _login(client, "sec4@x.co")
    _sections(client, "crop")
    r = client.get("/section/duck")
    assert r.status_code == 302 and "/farm/setup" in r.headers["Location"]
    assert client.get("/section/not-real").status_code == 302


def test_dashboard_goes_to_the_animal_home(client):
    _login(client, "sec5@x.co")
    _sections(client, "crop", "goat")
    client.get("/section/goat")
    r = client.get("/dashboard")
    assert r.status_code == 302 and r.headers["Location"].endswith("/livestock")
    client.get("/section/crop")
    assert client.get("/dashboard").status_code == 200


def test_sidebar_shows_only_the_current_sections_tools(client):
    _login(client, "sec6@x.co")
    _sections(client, "crop", "duck")
    h = client.get("/dashboard").get_data(as_text=True)
    assert "/irrigation" in h and "/section/duck" in h
    client.get("/section/duck")
    h = client.get("/poultry").get_data(as_text=True)
    assert "/irrigation" not in h and "/statement" in h


def test_adding_a_batch_switches_that_section_on(client):
    _login(client, "sec7@x.co")
    _sections(client, "crop")
    _batch(client, "duck", "Quackers")
    cn = A.get_db(); row = cn.execute("SELECT farm_types FROM users WHERE email=?", ("sec7@x.co",)).fetchone(); cn.close()
    assert "duck" in row["farm_types"].split(",")


def test_existing_records_show_up_before_any_choice(client):
    _login(client, "sec8@x.co")
    _batch(client, "layer", "OldLayers")
    h = client.get("/poultry").get_data(as_text=True)
    assert "OldLayers" in h                                  # nobody loses sight of their data


def test_other_people_cannot_see_my_counts(client):
    _login(client, "sec9@x.co")
    _batch(client, "duck", "MineOnly")
    other = A.app.test_client()
    _login(other, "sec10@x.co")
    assert "MineOnly" not in other.get("/farm").get_data(as_text=True)
