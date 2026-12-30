"""Free and Pro plans: which limits each plan has, and whether a Pro plan is still running.

Nothing here takes money. A person asks for Pro on the Plans page; the owner switches it on from the admin page
(for a pilot partner, a paid customer, or anyone else) for a number of days. The limits are product choices, not
facts about farming, so they can be changed with environment variables without touching the code:
    FREE_SCANS_PER_DAY, PRO_SCANS_PER_DAY, FREE_POULTRY_BATCHES, PRO_POULTRY_BATCHES, FREE_SAVED_PLANS, PRO_SAVED_PLANS,
    FREE_LIVESTOCK_GROUPS, PRO_LIVESTOCK_GROUPS
Nobody loses data when a plan ends: limits only stop NEW items (a new AI photo check, a new open poultry batch, a new open cattle & goat group, a new saved plan).
"""
import os


def _env_int(name, default, lo=0, hi=100000):
    try:
        return max(lo, min(hi, int(os.environ.get(name, default))))
    except (TypeError, ValueError):
        return default


FREE = {"scans_per_day": _env_int("FREE_SCANS_PER_DAY", 5), "poultry_batches": _env_int("FREE_POULTRY_BATCHES", 3),
        "saved_plans": _env_int("FREE_SAVED_PLANS", 3),
        "livestock_groups": _env_int("FREE_LIVESTOCK_GROUPS", 3)}
PRO = {"scans_per_day": _env_int("PRO_SCANS_PER_DAY", 50), "poultry_batches": _env_int("PRO_POULTRY_BATCHES", 100),
       "saved_plans": _env_int("PRO_SAVED_PLANS", 50),
       "livestock_groups": _env_int("PRO_LIVESTOCK_GROUPS", 100)}

# One Pro plan per farm section. The old single Pro plan (users.plan) stays and means "all sections".
SECTIONS = ("crop", "chicken", "duck", "cattle", "goat")
SECTION_LIMIT_KEY = {"crop": None, "chicken": "poultry_batches", "duck": "poultry_batches",
                     "cattle": "livestock_groups", "goat": "livestock_groups"}


def unit_limit(pro, section):
    """How many open batches / groups the Free or Pro plan of ONE section allows (None for the crop section)."""
    key = SECTION_LIMIT_KEY.get(section)
    return limits_for(pro)[key] if key else None


GRANT_CHOICES = (30, 90, 365)            # days the admin can switch Pro on for from the buttons
MAX_GRANT_DAYS = 1100


def pro_active(plan, plan_until, today_iso):
    """True while a Pro plan is running. A Pro plan with no end date runs until the owner switches it off."""
    if (plan or "") != "pro":
        return False
    return not plan_until or str(plan_until) >= today_iso


def limits_for(pro):
    return dict(PRO if pro else FREE)


def extend_until(plan_until, today_iso, days):
    """New end date: `days` more days counted from today, or from the current end date if that is later."""
    from datetime import date, timedelta
    try:
        base = date.fromisoformat(today_iso)
        if plan_until and str(plan_until) > today_iso:
            base = date.fromisoformat(str(plan_until))
        return (base + timedelta(days=int(days))).isoformat()
    except (ValueError, TypeError):
        return plan_until
