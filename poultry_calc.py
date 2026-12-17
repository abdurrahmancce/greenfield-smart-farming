"""Poultry batch arithmetic. Pure functions: rows in, numbers out, no database and no web code.

Everything here is a plain sum or ratio of what the farmer typed. Nothing is a "standard" or a "target":
the app does not know the right vaccine, feed amount or death rate for a flock, so it never says what is normal.
"""
from datetime import date, timedelta

KINDS = ("broiler", "layer", "sonali", "desi", "duck", "duck_meat")
KIND_LABEL = {
    "broiler": ("Broiler (meat)", "ব্রয়লার (মাংস)"),
    "layer": ("Layer (eggs)", "লেয়ার (ডিম)"),
    "sonali": ("Sonali / cross", "সোনালী / ক্রস"),
    "desi": ("Desi (local)", "দেশি মুরগি"),
    "duck": ("Duck (eggs / general)", "হাঁস (ডিম / সাধারণ)"),
    "duck_meat": ("Duck (meat)", "হাঁস (মাংস)"),
}
NO_EGG_KINDS = ("broiler", "duck_meat")        # kept for meat, so no egg fields
MEAT_KINDS = ("broiler", "sonali", "desi", "duck_meat")   # kinds where feed per kg of bird is worked out

EXPENSE_CATS = ("feed", "medicine", "labour", "power", "litter", "transport", "shed", "other")
EXPENSE_LABEL = {
    "feed": ("Feed", "খাবার"), "medicine": ("Medicine & supplements", "ওষুধ ও সম্পূরক"),
    "labour": ("Labour", "শ্রমিক"), "power": ("Electricity & fuel", "বিদ্যুৎ ও জ্বালানি"),
    "litter": ("Litter / bedding", "বিছানা (তুষ ইত্যাদি)"), "transport": ("Transport", "পরিবহন"),
    "shed": ("Shed rent & repair", "ঘরের ভাড়া ও মেরামত"), "other": ("Other", "অন্যান্য"),
}
INCOME_CATS = ("birds", "eggs", "manure", "other")
INCOME_LABEL = {
    "birds": ("Birds sold", "পাখি বিক্রি"), "eggs": ("Eggs sold", "ডিম বিক্রি"),
    "manure": ("Manure / litter sold", "বিষ্ঠা / সার বিক্রি"), "other": ("Other income", "অন্য আয়"),
}
HEALTH_KINDS = ("vaccine", "medicine", "checkup", "disinfect", "other")
HEALTH_LABEL = {
    "vaccine": ("Vaccine", "টিকা"), "medicine": ("Medicine", "ওষুধ"), "checkup": ("Vet visit / check-up", "ডাক্তার / পরীক্ষা"),
    "disinfect": ("Cleaning & disinfection", "পরিষ্কার ও জীবাণুমুক্তকরণ"), "other": ("Other", "অন্যান্য"),
}


def label(table, key, bn):
    pair = table.get(key)
    return (pair[1] if bn else pair[0]) if pair else str(key)


def _d(s):
    try:
        return date.fromisoformat(str(s)[:10])
    except (TypeError, ValueError):
        return None


def _f(v):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _g(row, key):
    """row[key] as a float; 0 when the column is missing (rows saved before the column existed)."""
    try:
        return _f(row[key])
    except (KeyError, IndexError):
        return 0.0


def _div(a, b, nd=2):
    return round(a / b, nd) if b else None


def summarize(batch, logs, health, money, weights, today):
    """All the numbers for one batch.

    batch   : row with kind, start_date, initial_count, chick_cost (price of ONE chick), status, closed_date
    logs    : rows with log_date, deaths, feed_kg, eggs
    health  : rows with cost
    money   : rows with type ('expense'|'income'), category, qty, amount, rec_date
    weights : rows with rec_date, avg_g
    today   : date
    """
    start = _d(batch["start_date"]) or today
    closed = batch["status"] == "closed"
    end = (_d(batch["closed_date"]) if closed else None) or today
    age = max((end - start).days, 0)
    n0 = int(batch["initial_count"] or 0)

    deaths = sum(int(r["deaths"] or 0) for r in logs)
    feed_kg = round(sum(_f(r["feed_kg"]) for r in logs), 2)
    eggs = sum(int(r["eggs"] or 0) for r in logs)

    sold = sum(int(_f(m["qty"])) for m in money if m["type"] == "income" and m["category"] == "birds")
    eggs_sold = sum(int(_f(m["qty"])) for m in money if m["type"] == "income" and m["category"] == "eggs")
    alive = n0 - deaths - sold

    # Cost
    chicks_total = round(_f(batch["chick_cost"]) * n0, 2)
    by_cat = {c: 0.0 for c in EXPENSE_CATS}
    for m in money:
        if m["type"] == "expense":
            c = m["category"] if m["category"] in by_cat else "other"
            by_cat[c] += _f(m["amount"])
    health_cost = round(sum(_f(h["cost"]) for h in health), 2)
    expenses = round(sum(by_cat.values()), 2)
    total_cost = round(chicks_total + expenses + health_cost, 2)

    # Income
    inc = {c: 0.0 for c in INCOME_CATS}
    for m in money:
        if m["type"] == "income":
            c = m["category"] if m["category"] in inc else "other"
            inc[c] += _f(m["amount"])
    revenue = round(sum(inc.values()), 2)
    profit = round(revenue - total_cost, 2)

    # Bird-days: how many birds were alive on each day that has a log. Used for per-bird averages.
    deaths_by_day, sold_by_day = {}, {}
    for r in logs:
        deaths_by_day[r["log_date"]] = deaths_by_day.get(r["log_date"], 0) + int(r["deaths"] or 0)
    for m in money:
        if m["type"] == "income" and m["category"] == "birds":
            sold_by_day[m["rec_date"]] = sold_by_day.get(m["rec_date"], 0) + int(_f(m["qty"]))
    log_days = sorted({r["log_date"] for r in logs})
    bird_days = 0
    cum_dead = cum_sold = 0
    events = sorted(set(deaths_by_day) | set(sold_by_day) | set(log_days))
    log_set = set(log_days)
    for d in events:
        cum_dead += deaths_by_day.get(d, 0)
        cum_sold += sold_by_day.get(d, 0)
        if d in log_set:
            bird_days += max(n0 - cum_dead - cum_sold, 0)

    # Weight and feed conversion (an estimate, and said so on the page)
    ws = sorted((w for w in weights if _f(w["avg_g"]) > 0), key=lambda w: str(w["rec_date"]))
    latest_g = _f(ws[-1]["avg_g"]) if ws else None

    # Birds sold by weight: the real figures (kg and money) beat a sample-based guess.
    wrows = [m for m in money if m["type"] == "income" and m["category"] == "birds" and _g(m, "weight_kg") > 0]
    sold_kg = round(sum(_g(m, "weight_kg") for m in wrows), 2)
    sold_kg_birds = sum(int(_f(m["qty"])) for m in wrows)
    price_per_kg = _div(sum(_f(m["amount"]) for m in wrows), sold_kg)
    avg_sold_g = _div(sold_kg * 1000.0, sold_kg_birds, 0)

    fcr, fcr_basis = None, None
    if feed_kg > 0 and batch["kind"] in MEAT_KINDS:
        if sold_kg > 0 and sold_kg_birds >= sold:        # every bird sold was weighed, so the kg are complete
            on_farm_kg = (alive * latest_g / 1000.0) if (latest_g and alive > 0) else 0.0
            fcr, fcr_basis = _div(feed_kg, sold_kg + on_farm_kg), "sold"
        elif latest_g and (n0 - deaths) > 0:
            fcr, fcr_basis = _div(feed_kg, latest_g / 1000.0 * (n0 - deaths)), "sample"

    feed_bought = round(sum(_f(m["qty"]) for m in money if m["type"] == "expense" and m["category"] == "feed"), 2)
    feed_left = round(feed_bought - feed_kg, 2) if feed_bought > 0 else None
    eggs_left = (eggs - eggs_sold) if eggs > 0 else None

    unsold_cost = max(total_cost - revenue, 0)
    return {
        "age_days": age, "closed": closed, "initial": n0, "alive": alive, "deaths": deaths, "sold_birds": sold,
        "counts_off": alive < 0,
        "mortality_pct": _div(deaths * 100.0, n0, 1),
        "feed_kg": feed_kg, "feed_g_per_bird_day": _div(feed_kg * 1000.0, bird_days, 1),
        "eggs": eggs, "eggs_sold": eggs_sold,
        "hen_day_pct": _div(eggs * 100.0, bird_days, 1) if batch["kind"] not in NO_EGG_KINDS else None,
        "log_days": len(log_days),
        "chicks_total": chicks_total, "by_cat": {k: round(v, 2) for k, v in by_cat.items()},
        "health_cost": health_cost, "expenses": expenses, "total_cost": total_cost,
        "income": {k: round(v, 2) for k, v in inc.items()}, "revenue": revenue, "profit": profit,
        "cost_per_bird": _div(total_cost, n0),
        "cost_per_egg": _div(total_cost, eggs) if eggs and batch["kind"] not in NO_EGG_KINDS else None,
        "latest_weight_g": latest_g, "fcr": fcr, "fcr_basis": fcr_basis,
        "sold_kg": sold_kg, "weighed_birds": sold_kg_birds, "price_per_kg": price_per_kg, "avg_sold_g": avg_sold_g,
        "cost_per_kg_sold": _div(total_cost, sold_kg) if sold_kg else None,
        "feed_bought_kg": feed_bought, "feed_left_kg": feed_left, "eggs_left": eggs_left,
        "egg_price": _div(inc_amt_eggs(money), eggs_sold) if eggs_sold else None,
        "profit_per_bird": _div(profit, n0),
        "series": daily_series(logs, end),
        "breakeven_per_bird": _div(unsold_cost, alive) if (not closed and alive > 0 and unsold_cost > 0) else None,
    }


def reminders(health_rows, today, soon_days=7):
    """Vaccines / treatments the farmer planned (a 'next due' date) and has not marked done.
    Returns [(row, status, days)] with status 'overdue' | 'today' | 'soon', nearest first."""
    out = []
    horizon = today + timedelta(days=soon_days)
    for h in health_rows:
        if int(h["done"] or 0) or not h["next_due"]:
            continue
        due = _d(h["next_due"])
        if due is None or due > horizon:
            continue
        diff = (due - today).days
        out.append((h, "overdue" if diff < 0 else "today" if diff == 0 else "soon", diff))
    out.sort(key=lambda t: t[2])
    return out


def inc_amt_eggs(money):
    return sum(_f(m["amount"]) for m in money if m["type"] == "income" and m["category"] == "eggs")


def daily_series(logs, end, days=30):
    """Deaths, feed and eggs for each of the last `days` days up to `end` (days with no record are 0)."""
    by = {}
    for r in logs:
        d = by.setdefault(str(r["log_date"])[:10], [0, 0.0, 0])
        d[0] += int(r["deaths"] or 0); d[1] += _f(r["feed_kg"]); d[2] += int(r["eggs"] or 0)
    out = {"labels": [], "deaths": [], "feed": [], "eggs": []}
    for i in range(days - 1, -1, -1):
        day = end - timedelta(days=i)
        v = by.get(day.isoformat(), [0, 0.0, 0])
        out["labels"].append(day.strftime("%d %b")); out["deaths"].append(v[0]); out["feed"].append(round(v[1], 2)); out["eggs"].append(v[2])
    return out
