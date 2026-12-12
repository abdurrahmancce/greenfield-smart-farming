"""Plan before planting: the arithmetic, the page, input checks and login."""
import forecast as fc
from conftest import A, H
from test_sensors import _user


def test_plan_arithmetic_and_breakdown():
    r = fc.plan_crop("rice", 2, 30.0, {"seed": 4000, "fertilizer": 6000, "labour": 5000})
    assert r["ok"] and r["cost"] == 15000 and r["verdict"] == "profit"
    assert r["revenue"] == [60000, 81600, 105000] and r["profit"] == [45000, 66600, 90000]
    assert [b["key"] for b in r["breakdown"]] == ["seed", "fertilizer", "labour"]
    assert sum(b["share"] for b in r["breakdown"]) in (99, 100, 101)       # rounded shares
    assert r["break_even_price"] == 5.5 and r["break_even_yield"] == 250


def test_price_steps_move_the_typical_profit():
    r = fc.plan_crop("rice", 2, 30.0, {"seed": 15000})
    steps = {p["pct"]: p["profit"] for p in r["price_steps"]}
    assert steps[0] == 66600 and steps[-20] == 81600 * 0.8 - 15000 and steps[20] == 81600 * 1.2 - 15000


def test_no_costs_is_an_upper_bound_not_a_profit_claim():
    r = fc.plan_crop("rice", 1, 30.0, {})
    assert r["ok"] and r["verdict"] == "partial" and not r["costs_known"] and r["cost"] == 0


def test_bad_inputs_give_a_reason():
    assert fc.plan_crop("rice", 0, 30.0, {})["reason"] == "no_area"
    assert fc.plan_crop("quinoa", 1, 30.0, {})["reason"] == "no_reference"
    assert fc.plan_crop("rice", 1, None, {})["reason"] == "no_price"


def test_compare_crops_sorted_and_flags_chilli():
    rows = fc.compare_crops(A._MARKET_FALLBACK)
    assert len(rows) == len(fc.YIELD_KG_PER_ACRE)
    assert [r["income"][1] for r in rows] == sorted((r["income"][1] for r in rows), reverse=True)
    assert [r["key"] for r in rows if r["unverified"]] == ["chilli"]
    assert all(r["income"][0] <= r["income"][1] <= r["income"][2] for r in rows)


def test_planner_page(client):
    c, _ = _user("p@x.co")
    html = c.get("/planner").get_data(as_text=True)
    assert "Plan Before Planting" in html and "not a promise" in html and "Income per acre by crop" in html
    assert "Your plan" in html and "Profit / loss" not in html                 # no result before a crop is chosen
    url = "/planner?crop=rice&area=2&price=30&seed=4000&fertilizer=6000&labour=5000"
    html = c.get(url).get_data(as_text=True)
    assert "Where the money goes" in html and "Even the low yield is in profit" in html and "your number" in html
    assert "to break even you need about" in html.lower()
    html = c.get("/planner?crop=wheat&area=1").get_data(as_text=True)          # no costs entered
    assert "You entered no costs" in html


def test_planner_validation(client):
    c, _ = _user("v@x.co")
    for q, msg in (("crop=quinoa&area=1", "choose a crop"), ("crop=rice&area=0", "land size"),
                   ("crop=rice&area=abc", "land size"), ("crop=rice&area=1&seed=-5", "valid positive"),
                   ("crop=rice&area=1&price=nan", "valid positive"), ("crop=rice&area=1&yield=1e99", "valid positive"),
                   ("crop=rice&area=1e99", "land size")):
        r = c.get("/planner?" + q)
        assert r.status_code == 200 and msg in r.get_data(as_text=True), q


def test_planner_needs_login_and_stores_nothing(client):
    assert A.app.test_client().get("/planner?crop=rice&area=1").status_code in (302, 401)
    c, _ = _user("s@x.co")
    cn = A.get_db(); before = cn.execute("SELECT COUNT(*) AS n FROM forecast_inputs").fetchone()["n"]; cn.close()
    c.get("/planner?crop=rice&area=1&seed=100")
    cn = A.get_db(); after = cn.execute("SELECT COUNT(*) AS n FROM forecast_inputs").fetchone()["n"]; cn.close()
    assert before == after


def test_planner_in_bangla(client):
    c, _ = _user("b@x.co")
    c.get("/set-language/bn")
    html = c.get("/planner?crop=rice&area=2&seed=1000").get_data(as_text=True)
    assert "চাষের আগে লাভের হিসাব" in html and "খরচ কোথায় যাচ্ছে" in html and 'lang="bn"' in html
