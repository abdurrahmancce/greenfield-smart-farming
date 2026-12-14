"""Numbers GreenField shows about a farm, worked out from the user's OWN records - never invented.

Before this module the Crop Monitor showed fixed percentages picked by row number, Analytics multiplied every farm by
2.5 t/acre and 45 L/acre, and the irrigation page promised the same "next in N days" whatever had been logged.
Everything here comes from: the planting date, the irrigation log, the latest soil-sensor reading, and the same
reference tables the dashboard tasks and the Forecast page already use (farm_tasks.py, forecast.py).
When the data needed is missing the function returns None and the page says so instead of guessing.
"""
from datetime import date, datetime, timedelta, timezone

import farm_tasks as ft
import forecast as fc

BD_TZ = timezone(timedelta(hours=6))          # Bangladesh has no daylight saving: always UTC+6
LITRES_PER_ACRE_MM = 4046.86                  # 1 mm of water over 1 acre = 4,046.86 litres (1 acre = 4,046.86 m2)

# typical irrigation need in mm per week (general guide; the same figures the Farms page has always shown)
WATER_MM_WEEK = {"rice": (35, 40), "wheat": (20, 25), "maize": (25, 30), "tomato": (30, 35),
                 "potato": (28, 32), "jute": (15, 20), "mustard": (18, 22)}
RICE_DAYS = {"aus": 110, "aman": 140, "boro": 130}        # same figures as the Crop Calendar page


def bd_now():
    return datetime.now(BD_TZ)


def bd_today():
    return bd_now().date()


def _d(value):
    """A date from 'YYYY-MM-DD...' text, a date or a datetime; None when unreadable."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def expected_days(crop_name, planting_date):
    """Usual days from planting to harvest for this crop, or None when we have no figure for it.
    Rice depends on the season (Aus / Aman / Boro) taken from the planting month."""
    ck = ft.crop_key(crop_name)
    if not ck:
        return None
    if ck == "rice":
        se = fc.season_of("rice", str(planting_date or ""))
        return RICE_DAYS.get(se["key"]) if se else ft.EXPECTED_DAYS.get("rice")
    return ft.EXPECTED_DAYS.get(ck)


def growth_progress(crop_name, planting_date, today=None, expected=None):
    """{'day', 'expected', 'pct', 'state'} from the planting date, or None when there is no readable date.
    state: 'future' (not planted yet), 'growing', 'due' (past the usual harvest time).
    pct is None when the crop has no known duration (then only the day count is shown)."""
    p = _d(planting_date)
    if p is None:
        return None
    today = today or bd_today()
    day = (today - p).days
    exp = expected or expected_days(crop_name, planting_date)
    if day < 0:
        return {"day": day, "expected": exp, "pct": 0 if exp else None, "state": "future"}
    if not exp:
        return {"day": day, "expected": None, "pct": None, "state": "growing"}
    pct = min(100, round(day / exp * 100))
    return {"day": day, "expected": exp, "pct": pct, "state": "due" if day >= exp else "growing"}


def irrigation_status(crop_name, last_irrigation, today=None):
    """What the irrigation log says about when the next watering is due. Always a dict:
    kind: 'no_guide' (we have no interval for this crop), 'never' (nothing logged yet),
          'overdue' / 'today' / 'soon' / 'ok'.  Rain is NOT considered here (the dashboard task handles that)."""
    ck = ft.crop_key(crop_name)
    every = ft.IRRIGATION_DAYS.get(ck) if ck else None
    if not every:
        return {"kind": "no_guide", "every": None, "last": None, "days_left": None}
    last = _d(last_irrigation)
    if last is None:
        return {"kind": "never", "every": every, "last": None, "days_left": None}
    today = today or bd_today()
    left = (last + timedelta(days=every) - today).days
    kind = "overdue" if left < 0 else "today" if left == 0 else "soon" if left <= 1 else "ok"
    return {"kind": kind, "every": every, "last": last.isoformat(), "days_left": left,
            "days_ago": (today - last).days}


def sensor_state(moisture, created_at, now=None, fresh_hours=None):
    """Describe the latest soil-sensor reading for a farm: {'moisture','age_h','fresh'} or None."""
    if moisture is None or not created_at:
        return None
    fresh_hours = fresh_hours or ft.SOIL_FRESH_HOURS
    try:
        t = datetime.strptime(str(created_at)[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    now = now or datetime.now(timezone.utc)
    age = max(0.0, (now - t).total_seconds() / 3600)
    return {"moisture": float(moisture), "age_h": age, "fresh": age <= fresh_hours,
            "when": t.astimezone(BD_TZ).strftime("%d %b %H:%M")}


def typical_yield_tonnes(crop_name, acres):
    """National-average (BBS) yield for this crop and area in tonnes, or None when we have no figure."""
    ck = ft.crop_key(crop_name)
    row = fc.YIELD_KG_PER_ACRE.get(ck)
    if not row or not acres or acres <= 0:
        return None
    return round(row[1] * float(acres) / 1000, 1)


def weekly_water_litres(crop_name, acres):
    """Typical irrigation need in litres per week for this crop and area, or None when we have no figure."""
    mm = WATER_MM_WEEK.get(ft.crop_key(crop_name))
    if not mm or not acres or acres <= 0:
        return None
    return round(sum(mm) / 2 * float(acres) * LITRES_PER_ACRE_MM, -2)


def crop_totals(farms):
    """[(crop label, total acres)] with farms of the same crop added together, largest first."""
    tot = {}
    for f in farms:
        label = (f["crop_type"] or "").strip().title() or "Other"
        tot[label] = round(tot.get(label, 0.0) + float(f["area"] or 0), 2)
    return sorted(tot.items(), key=lambda kv: -kv[1])


def median(values):
    v = sorted(values)
    n = len(v)
    if not n:
        return None
    return v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2
