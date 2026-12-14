import re
import changelog as C
from conftest import A, H
from test_offline_sync import _user


def test_rice_dose_matches_sourced_per_hectare_figures():
    r = A.CROP_NPK["rice"]
    # BRRI 2010 HYV Boro: N 120, P 52.5, K 80.5 kg/ha averages -> per acre
    assert abs(r["N"] - 120 / 2.471) < 1.0 and abs(r["P"] - 52.5 / 2.471) < 1.0 and abs(r["K"] - 80.5 / 2.471) < 1.0
    assert A.CROP_NPK_SOURCED == {"rice"}


def test_certainty_label_is_a_level_not_a_percentage():
    assert A._certainty_label(85) == "High" and A._certainty_label(60) == "Medium" and A._certainty_label(20) == "Low"
    assert A._certainty_label(None) == "Low" and A._certainty_label(85, True) == "উচ্চ"


def test_disease_page_has_no_percentage_certainty():
    c, _ = _user("v53a@x.co")
    html = c.get("/disease").data.decode()
    assert "% match" not in html and "confidenceBar" not in html.split("<script")[0]
    assert "'%)'" not in html and "+'%'" not in html.replace("width:100%", "")


def test_map_has_builtin_places_and_cache():
    c, _ = _user("v53b@x.co")
    html = c.get("/farms").data.decode()
    assert "BD_PLACES" in html and "geo2_" in html and "localStorage" in html
    for d in ("'dhaka'", "'rajshahi'", "'sylhet'", "'khulna'"):
        assert d in html


def test_changelog_has_v53_entries():
    last = [r["title"] for r in C.RELEASES[-3:]]
    assert "Rice fertilizer dose now has a named source" in last and "Farm map places pins more reliably" in last
