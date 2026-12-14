"""v52: figures come from the user's own records or a named source, never from made-up tables."""
import os
from datetime import date, timedelta
import realdata as R
import forecast as FC
import farm_tasks as FT
from conftest import A, H
from test_offline_sync import _user

ROOT = os.path.dirname(os.path.dirname(__file__))
def _read(p): return open(os.path.join(ROOT, p), encoding="utf-8").read()
T = date(2026, 12, 14)


def test_growth_progress_from_planting_date():
    g = R.growth_progress("Rice", "2026-11-01", T)                       # Boro: 130 days, planted 43 days ago
    assert (g["day"], g["expected"], g["pct"], g["state"]) == (43, 130, 33, "growing")
    assert R.growth_progress("Wheat", "2026-08-01", T)["state"] == "due"
    assert R.growth_progress("Tomato", "2026-12-20", T)["state"] == "future"
    g = R.growth_progress("Dragon fruit", "2026-11-01", T)
    assert g["pct"] is None and g["day"] == 43                           # no stored duration -> no invented percentage
    assert R.growth_progress("Rice", "not a date", T) is None


def test_rice_duration_follows_season_and_matches_calendar():
    import app
    assert R.expected_days("Rice", "2026-04-10") == 110 and R.expected_days("Rice", "2026-07-10") == 140
    for name, row in app.CROP_CALENDAR.items():
        ck = FT.crop_key(name)
        if ck and ck != "rice":
            assert R.expected_days(ck, "2026-11-01") == row["days"], name


def test_irrigation_status_uses_the_log():
    assert R.irrigation_status("Rice", None, T)["kind"] == "never"
    assert R.irrigation_status("Dragon fruit", "2026-12-01", T)["kind"] == "no_guide"
    assert R.irrigation_status("Rice", "2026-12-14", T)["days_left"] == 3
    assert R.irrigation_status("Rice", "2026-12-12", T)["kind"] == "soon"
    assert R.irrigation_status("Rice", "2026-12-11", T)["kind"] == "today"
    o = R.irrigation_status("Rice", "2026-12-01", T)
    assert o["kind"] == "overdue" and o["days_left"] == -10


def test_sensor_state_freshness():
    from datetime import datetime, timezone
    now = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
    assert R.sensor_state(40, "2026-12-14 09:00:00", now)["fresh"] is True
    assert R.sensor_state(40, "2026-12-13 09:00:00", now)["fresh"] is False
    assert R.sensor_state(None, "2026-12-14 09:00:00", now) is None


def test_yield_and_water_are_not_the_same_for_every_crop():
    assert R.typical_yield_tonnes("Tomato", 5.5) == 33.5 and R.typical_yield_tonnes("Wheat", 8) == 11.9
    assert R.typical_yield_tonnes("Dragon fruit", 5) is None
    rice, wheat = R.weekly_water_litres("Rice", 1), R.weekly_water_litres("Wheat", 1)
    assert rice == 151800 and wheat == 91100 and rice > wheat           # mm per week x 4,046.86 L per acre-mm
    assert R.weekly_water_litres("Garlic", 2) is None


def test_crop_totals_adds_same_crops():
    rows = [{"crop_type": "tomato", "area": 5.5}, {"crop_type": "Tomato", "area": 9}, {"crop_type": "Wheat", "area": 3}]
    assert R.crop_totals(rows) == [("Tomato", 14.5), ("Wheat", 3.0)]


def test_season_of_winter_crops():
    assert FC.season_of("wheat", "2026-10-22")["key"] == "rabi"
    assert FC.season_of("tomato", "2026-10-20")["key"] == "rabi"
    assert FC.season_of("jute", "2026-10-20")["key"] == "kharif2"
    assert FC.season_of("rice", "2026-10-20")["key"] == "aman"


def test_sunrise_uses_the_city_clock():
    import app
    assert app._local_hm(0, 21600) == "06:00" and app._local_hm(0, 0) == "00:00" and app._local_hm(0, None) == "00:00"
    assert app._mock_weather()["sunrise"] == "—"


def test_fertilizer_calculators_share_one_table():
    s = _read("templates/analytics.html")
    assert "const FERT = {\n  rice:" not in s and "fert_npk" in s


def test_pages_render_with_real_values():
    c, _fid = _user("v52@x.co")
    c.post("/farms/add", data={"farm_name": "T1", "crop_type": "Rice", "location": "Dhaka", "area": "2",
                              "planting_date": (date.today() - timedelta(days=30)).isoformat(), "status": "Active"}, headers=H)
    r = c.get("/farms").get_data(as_text=True)
    assert "From your records" in r and "Day 3" in r and "No soil sensor linked" in r and "Not logged" in r
    assert "58%" not in r and "Water Level" not in r                    # the old fixed numbers are gone
    a = c.get("/analytics").get_data(as_text=True)
    assert "Avg. yield (national)" in a and "2.5 t" not in a and "90 L" not in a
    m = c.get("/market").get_data(as_text=True)
    assert "not verified" in m and "Dhaka wholesale market averages" not in m and "Prices last updated" not in m
    assert "5-day" in c.get("/").get_data(as_text=True) and "50+" not in c.get("/").get_data(as_text=True)


def test_community_price_needs_three_people():
    import app
    conn = app.get_db()
    day = R.bd_today().isoformat()
    for uid in (9001, 9002):
        conn.execute("INSERT INTO price_history (crop,price,unit,day,source,user_id) VALUES (?,?,?,?,'manual',?)", ("Onion", 60, "kg", day, uid))
    conn.commit(); conn.close()
    assert "Onion" not in app._community_prices()
    conn = app.get_db()
    conn.execute("INSERT INTO price_history (crop,price,unit,day,source,user_id) VALUES (?,?,?,?,'manual',?)", ("Onion", 70, "kg", day, 9003))
    conn.commit()
    got = app._community_prices()["Onion"]
    conn.execute("DELETE FROM price_history WHERE user_id IN (9001,9002,9003)"); conn.commit(); conn.close()
    assert got["median"] == 60 and got["farmers"] == 3
