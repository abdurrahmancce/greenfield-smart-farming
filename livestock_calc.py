"""Cattle and goat group arithmetic. Pure functions: rows in, numbers out, no database and no web code.

Everything here is a plain sum or ratio of what the farmer typed. Nothing is a "standard" or a "target": the app does
not know the right vaccine, feed amount, milk yield or weight gain for an animal, so it never says what is normal.
The reminder, label and number helpers are shared with the poultry module (they are not about birds).
"""
from datetime import timedelta

from poultry_calc import _d, _div, _f, _g, label, reminders      # noqa: F401  (re-exported for the routes and templates)

KINDS = ("dairy_cow", "fattening_cattle", "goat", "dairy_goat")
KIND_LABEL = {
    "dairy_cow": ("Dairy cow (milk)", "দুধেল গাই"),
    "fattening_cattle": ("Fattening cattle (beef)", "মোটাতাজা গরু"),
    "goat": ("Goat (meat / breeding)", "ছাগল (মাংস / প্রজনন)"),
    "dairy_goat": ("Dairy goat (milk)", "দুধেল ছাগল"),
}
NO_MILK_KINDS = ("fattening_cattle", "goat")       # kept for meat or breeding, so no milk fields
GAIN_KINDS = ("fattening_cattle", "goat")          # kinds where weight gain per day is worked out

EXPENSE_CATS = ("feed", "medicine", "labour", "shed", "transport", "other")
EXPENSE_LABEL = {
    "feed": ("Feed & fodder", "খাবার ও খড়/ঘাস"), "medicine": ("Medicine & supplements", "ওষুধ ও সম্পূরক"),
    "labour": ("Labour", "শ্রমিক"), "shed": ("Shed rent & repair", "গোয়ালের ভাড়া ও মেরামত"),
    "transport": ("Transport", "পরিবহন"), "other": ("Other", "অন্যান্য"),
}
INCOME_CATS = ("animals", "milk", "manure", "other")
INCOME_LABEL = {
    "animals": ("Animals sold", "পশু বিক্রি"), "milk": ("Milk sold", "দুধ বিক্রি"),
    "manure": ("Dung / manure sold", "গোবর / সার বিক্রি"), "other": ("Other income", "অন্য আয়"),
}
HEALTH_KINDS = ("vaccine", "deworm", "treatment", "checkup", "other")
HEALTH_LABEL = {
    "vaccine": ("Vaccine", "টিকা"), "deworm": ("Deworming", "কৃমিনাশক"), "treatment": ("Treatment / medicine", "চিকিৎসা / ওষুধ"),
    "checkup": ("Vet visit / check-up", "ডাক্তার / পরীক্ষা"), "other": ("Other", "অন্যান্য"),
}


def summarize(group, logs, health, money, weights, today):
    """All the numbers for one group.

    group   : row with kind, start_date, initial_count, unit_cost (price of ONE animal), status, closed_date
    logs    : rows with log_date, deaths, births, feed_kg, milk_l
    health  : rows with cost
    money   : rows with type ('expense'|'income'), category, qty, weight_kg, amount, rec_date
    weights : rows with rec_date, sample_n, avg_kg
    today   : date
    """
    start = _d(group["start_date"]) or today
    closed = group["status"] == "closed"
    end = (_d(group["closed_date"]) if closed else None) or today
    age = max((end - start).days, 0)
    n0 = int(group["initial_count"] or 0)
    milk_kind = group["kind"] not in NO_MILK_KINDS

    deaths = sum(int(r["deaths"] or 0) for r in logs)
    births = sum(int(_g(r, "births")) for r in logs)
    feed_kg = round(sum(_f(r["feed_kg"]) for r in logs), 2)
    milk_l = round(sum(_g(r, "milk_l") for r in logs), 2) if milk_kind else 0.0

    sold = sum(int(_f(m["qty"])) for m in money if m["type"] == "income" and m["category"] == "animals")
    milk_sold_l = round(sum(_f(m["qty"]) for m in money if m["type"] == "income" and m["category"] == "milk"), 2)
    ever = n0 + births
    alive = ever - deaths - sold

    # Cost
    purchase_total = round(_f(group["unit_cost"]) * n0, 2)
    by_cat = {c: 0.0 for c in EXPENSE_CATS}
    for m in money:
        if m["type"] == "expense":
            c = m["category"] if m["category"] in by_cat else "other"
            by_cat[c] += _f(m["amount"])
    health_cost = round(sum(_f(h["cost"]) for h in health), 2)
    expenses = round(sum(by_cat.values()), 2)
    running_cost = round(expenses + health_cost, 2)          # everything except the price paid for the animals
    total_cost = round(purchase_total + running_cost, 2)

    # Income
    inc = {c: 0.0 for c in INCOME_CATS}
    for m in money:
        if m["type"] == "income":
            c = m["category"] if m["category"] in inc else "other"
            inc[c] += _f(m["amount"])
    revenue = round(sum(inc.values()), 2)
    profit = round(revenue - total_cost, 2)

    # Head-days: how many animals were on the farm on each day that has a record. Used for per-animal averages.
    d_by, b_by, s_by = {}, {}, {}
    for r in logs:
        k = r["log_date"]
        d_by[k] = d_by.get(k, 0) + int(r["deaths"] or 0)
        b_by[k] = b_by.get(k, 0) + int(_g(r, "births"))
    for m in money:
        if m["type"] == "income" and m["category"] == "animals":
            s_by[m["rec_date"]] = s_by.get(m["rec_date"], 0) + int(_f(m["qty"]))
    log_days = sorted({r["log_date"] for r in logs})
    log_set = set(log_days)
    head_days, c_dead, c_born, c_sold = 0, 0, 0, 0
    for d in sorted(set(d_by) | set(b_by) | set(s_by) | log_set):
        c_dead += d_by.get(d, 0)
        c_born += b_by.get(d, 0)
        c_sold += s_by.get(d, 0)
        if d in log_set:
            head_days += max(n0 + c_born - c_dead - c_sold, 0)

    # Weight gain (from the farmer's own first and last weighing; an estimate and said so on the page)
    ws = sorted((w for w in weights if _g(w, "avg_kg") > 0), key=lambda w: str(w["rec_date"]))
    latest_kg = _g(ws[-1], "avg_kg") if ws else None
    gain_per_day = None
    if len(ws) >= 2 and group["kind"] in GAIN_KINDS:
        span = ((_d(ws[-1]["rec_date"]) or today) - (_d(ws[0]["rec_date"]) or today)).days
        if span > 0:
            gain_per_day = round((_g(ws[-1], "avg_kg") - _g(ws[0], "avg_kg")) / span, 3)

    # Animals sold by weight: the real kg and money beat a guess.
    wrows = [m for m in money if m["type"] == "income" and m["category"] == "animals" and _g(m, "weight_kg") > 0]
    sold_kg = round(sum(_g(m, "weight_kg") for m in wrows), 2)
    sold_kg_heads = sum(int(_f(m["qty"])) for m in wrows)
    price_per_kg = _div(sum(_f(m["amount"]) for m in wrows), sold_kg)
    price_per_head = _div(inc["animals"], sold) if sold else None

    feed_bought = round(sum(_f(m["qty"]) for m in money if m["type"] == "expense" and m["category"] == "feed"), 2)
    feed_left = round(feed_bought - feed_kg, 2) if feed_bought > 0 else None
    milk_left = round(milk_l - milk_sold_l, 2) if milk_l > 0 else None
    milk_income = inc["milk"]

    unsold_cost = max(total_cost - revenue, 0)
    return {
        "age_days": age, "closed": closed, "initial": n0, "births": births, "alive": alive, "deaths": deaths,
        "sold_animals": sold, "counts_off": alive < 0, "milk_kind": milk_kind,
        "mortality_pct": _div(deaths * 100.0, ever, 1),
        "feed_kg": feed_kg, "feed_kg_per_head_day": _div(feed_kg, head_days, 2),
        "milk_l": milk_l, "milk_sold_l": milk_sold_l, "milk_left_l": milk_left,
        "milk_per_day": _div(milk_l, len(log_days), 1) if milk_kind else None,
        "milk_per_head_day": _div(milk_l, head_days, 2) if (milk_kind and milk_l) else None,
        "milk_price": _div(milk_income, milk_sold_l) if milk_sold_l else None,
        "log_days": len(log_days),
        "purchase_total": purchase_total, "by_cat": {k: round(v, 2) for k, v in by_cat.items()},
        "health_cost": health_cost, "expenses": expenses, "running_cost": running_cost, "total_cost": total_cost,
        "income": {k: round(v, 2) for k, v in inc.items()}, "revenue": revenue, "profit": profit,
        "cost_per_head": _div(total_cost, n0),
        "running_cost_per_litre": _div(running_cost, milk_l) if (milk_kind and milk_l) else None,
        "latest_weight_kg": latest_kg, "gain_per_day": gain_per_day, "weighings": len(ws),
        "sold_kg": sold_kg, "weighed_sold": sold_kg_heads, "price_per_kg": price_per_kg, "price_per_head": price_per_head,
        "cost_per_kg_sold": _div(total_cost, sold_kg) if sold_kg else None,
        "feed_bought_kg": feed_bought, "feed_left_kg": feed_left,
        "profit_per_head": _div(profit, n0),
        "series": daily_series(logs, end, milk_kind),
        "breakeven_per_head": _div(unsold_cost, alive) if (not closed and alive > 0 and unsold_cost > 0) else None,
    }


def daily_series(logs, end, milk_kind=True, days=30):
    """Deaths, feed and milk for each of the last `days` days up to `end` (days with no record are 0)."""
    by = {}
    for r in logs:
        d = by.setdefault(str(r["log_date"])[:10], [0, 0.0, 0.0])
        d[0] += int(r["deaths"] or 0)
        d[1] += _f(r["feed_kg"])
        d[2] += _g(r, "milk_l") if milk_kind else 0.0
    out = {"labels": [], "deaths": [], "feed": [], "milk": []}
    for i in range(days - 1, -1, -1):
        day = end - timedelta(days=i)
        v = by.get(day.isoformat(), [0, 0.0, 0.0])
        out["labels"].append(day.strftime("%d %b"))
        out["deaths"].append(v[0])
        out["feed"].append(round(v[1], 2))
        out["milk"].append(round(v[2], 1))
    return out
