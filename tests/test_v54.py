"""v54: the dashboard must not say 'no rain' while it also says 'do not spray because of rain'."""
import datetime as dt
import farm_tasks as ft
from conftest import A, H
from test_offline_sync import _user

FARM = {"id": 1, "farm_name": "A", "crop_type": "Rice", "planting_date": "2026-09-01"}
TODAY = dt.date(2026, 11, 22)


def _detail(wx):
    ts = ft.build_tasks(FARM, last_irrigation="2026-11-01", wx=wx, today=TODAY)
    return [t for t in ts if t["kind"] == "irrigate"][0]["detail"], [t for t in ts if t["kind"] == "spray_wait"]


def test_rain_likely_never_reads_as_no_rain():
    wx = {"rain_mm": 0, "pop": 0.7, "temp_max": 30, "temp_min": 24, "wind_kmh": 10, "humidity": 60}
    detail, spray = _detail(wx)
    assert spray                                   # spraying is blocked because rain is likely
    assert "no rain is expected" not in detail and "light rain" in detail


def test_dry_day_still_says_no_rain_and_allows_spraying():
    wx = {"rain_mm": 0, "pop": 0.1, "temp_max": 30, "temp_min": 24, "wind_kmh": 10, "humidity": 60}
    detail, spray = _detail(wx)
    assert "no rain is expected" in detail and not spray


def test_disease_footer_no_longer_mentions_a_percentage_estimate():
    c, _ = _user("v54a@x.co")
    html = c.get("/disease").data.decode()
    assert "The % is the AI" not in html and "certainty level is the AI" in html


def test_disease_page_lists_the_users_farms_for_linking():
    c, fid = _user("v54b@x.co")
    html = c.get("/disease").data.decode()
    assert 'id="farmLink"' in html


def test_disease_level_helper_is_defined_where_both_scripts_can_use_it():
    """v53 bug: LVL lived inside the photo-diagnosis closure, so the symptom checker threw 'LVL is not defined'."""
    c, _ = _user("v54c@x.co")
    html = c.get("/disease").data.decode()
    first_use = html.index("LVL(")
    definition = html.index("const LVL=")
    assert definition < first_use
    assert html.count("const LVL=") == 1
    assert html.index("function addSymptom") > definition          # top-level script, not inside the (function(){...})() closure


def test_keyword_result_is_labelled_as_a_keyword_match_with_a_label_reminder():
    c, _ = _user("v54d@x.co")
    html = c.get("/disease").data.decode()
    assert ">Keyword match<" in html and ">Confidence<" not in html
    assert "Follow the product label for the dose" in html
    bn = c.get("/set-language/bn", follow_redirects=True).data.decode()
    assert "কীওয়ার্ড মিলের মাত্রা" in c.get("/disease").data.decode()
