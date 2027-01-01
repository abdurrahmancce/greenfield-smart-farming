"""Financial statement: the person's own crop, poultry and cattle & goat money entries added up over a period they choose.

Pure sums of what was typed in. Nothing is estimated, nothing is compared with a "normal" figure, and the statement
says so on its face: it is a summary of the owner's own entries, not an audited document.
SQL is written out in full (no f-string SQL).
"""
from datetime import date, timedelta

import livestock_calc as lc
import poultry_calc as pc
import sections as fs

MAX_DAYS = 1830            # five years
MAX_ROWS = 20000


def _iso(v):
    try:
        return date.fromisoformat(str(v or "").strip()[:10])
    except ValueError:
        return None


def period(preset, start, end, today):
    """(start_date, end_date, preset_name). Bad or reversed dates fall back to the last 12 months."""
    if preset == "year":
        return date(today.year, 1, 1), today, "year"
    if preset == "lastyear":
        return date(today.year - 1, 1, 1), date(today.year - 1, 12, 31), "lastyear"
    if preset == "custom":
        a, b = _iso(start), _iso(end)
        if a and b and a <= b and (b - a).days <= MAX_DAYS:
            return a, min(b, today), "custom"
    return today - timedelta(days=364), today, "12m"


def collect(conn, uid, start, end):
    """Every money entry in the period as plain dicts: date, source (crop|poultry|livestock), section (crop|chicken|duck|cattle|goat|other),
    kind (income|expense), cat, amount, ref."""
    a, b = start.isoformat(), end.isoformat()
    out = []
    for r in conn.execute("SELECT e.date AS d, e.type AS t, e.category AS c, e.amount AS amt, e.description AS note, f.farm_name AS ref, f.area AS area "
                          "FROM expense_log e LEFT JOIN farms f ON f.id=e.farm_id WHERE e.user_id=? AND e.date>=? AND e.date<=? "
                          "ORDER BY e.date LIMIT ?", (uid, a, b, MAX_ROWS)).fetchall():
        out.append({"date": str(r["d"])[:10], "source": "crop", "section": "crop", "kind": "income" if r["t"] == "income" else "expense",
                    "cat": (r["c"] or "Other").strip() or "Other", "cat_key": "", "amount": pc._f(r["amt"]),
                    "ref": r["ref"] or "(farm removed)", "note": r["note"] or ""})
    for r in conn.execute("SELECT m.rec_date AS d, m.type AS t, m.category AS c, m.amount AS amt, m.note AS note, p.name AS ref, p.kind AS k "
                          "FROM poultry_money m LEFT JOIN poultry_batches p ON p.id=m.batch_id WHERE m.user_id=? AND m.rec_date>=? AND m.rec_date<=? "
                          "ORDER BY m.rec_date LIMIT ?", (uid, a, b, MAX_ROWS)).fetchall():
        inc = r["t"] == "income"
        out.append({"date": str(r["d"])[:10], "source": "poultry", "section": fs.section_of_poultry(r["k"]) or "other", "kind": "income" if inc else "expense",
                    "cat": r["c"] or "other", "cat_key": "pi" if inc else "pe", "amount": pc._f(r["amt"]),
                    "ref": r["ref"] or "(batch removed)", "note": r["note"] or ""})
    for r in conn.execute("SELECT h.rec_date AS d, h.cost AS amt, h.name AS note, p.name AS ref, p.kind AS k "
                          "FROM poultry_health h LEFT JOIN poultry_batches p ON p.id=h.batch_id WHERE h.user_id=? AND h.rec_date>=? AND h.rec_date<=? "
                          "AND h.cost>0 ORDER BY h.rec_date LIMIT ?", (uid, a, b, MAX_ROWS)).fetchall():
        out.append({"date": str(r["d"])[:10], "source": "poultry", "section": fs.section_of_poultry(r["k"]) or "other", "kind": "expense", "cat": "health", "cat_key": "ph",
                    "amount": pc._f(r["amt"]), "ref": r["ref"] or "(batch removed)", "note": r["note"] or ""})
    for r in conn.execute("SELECT start_date AS d, name AS ref, chick_cost AS cc, initial_count AS n, kind AS k FROM poultry_batches "
                          "WHERE user_id=? AND start_date>=? AND start_date<=?", (uid, a, b)).fetchall():
        amt = round(pc._f(r["cc"]) * int(r["n"] or 0), 2)
        if amt > 0:
            out.append({"date": str(r["d"])[:10], "source": "poultry", "section": fs.section_of_poultry(r["k"]) or "other", "kind": "expense", "cat": "chicks", "cat_key": "pc",
                        "amount": amt, "ref": r["ref"], "note": "chicks / ducklings bought"})
    for r in conn.execute("SELECT m.rec_date AS d, m.type AS t, m.category AS c, m.amount AS amt, m.note AS note, g.name AS ref, g.kind AS k "
                          "FROM livestock_money m LEFT JOIN livestock_groups g ON g.id=m.group_id WHERE m.user_id=? AND m.rec_date>=? AND m.rec_date<=? "
                          "ORDER BY m.rec_date LIMIT ?", (uid, a, b, MAX_ROWS)).fetchall():
        inc = r["t"] == "income"
        out.append({"date": str(r["d"])[:10], "source": "livestock", "section": fs.section_of_livestock(r["k"]) or "other", "kind": "income" if inc else "expense",
                    "cat": r["c"] or "other", "cat_key": "li" if inc else "le", "amount": pc._f(r["amt"]),
                    "ref": r["ref"] or "(group removed)", "note": r["note"] or ""})
    for r in conn.execute("SELECT h.rec_date AS d, h.cost AS amt, h.name AS note, g.name AS ref, g.kind AS k "
                          "FROM livestock_health h LEFT JOIN livestock_groups g ON g.id=h.group_id WHERE h.user_id=? AND h.rec_date>=? AND h.rec_date<=? "
                          "AND h.cost>0 ORDER BY h.rec_date LIMIT ?", (uid, a, b, MAX_ROWS)).fetchall():
        out.append({"date": str(r["d"])[:10], "source": "livestock", "section": fs.section_of_livestock(r["k"]) or "other", "kind": "expense", "cat": "health", "cat_key": "lh",
                    "amount": pc._f(r["amt"]), "ref": r["ref"] or "(group removed)", "note": r["note"] or ""})
    for r in conn.execute("SELECT start_date AS d, name AS ref, unit_cost AS uc, initial_count AS n, kind AS k FROM livestock_groups "
                          "WHERE user_id=? AND start_date>=? AND start_date<=?", (uid, a, b)).fetchall():
        amt = round(pc._f(r["uc"]) * int(r["n"] or 0), 2)
        if amt > 0:
            out.append({"date": str(r["d"])[:10], "source": "livestock", "section": fs.section_of_livestock(r["k"]) or "other", "kind": "expense", "cat": "animals_bought", "cat_key": "lc",
                        "amount": amt, "ref": r["ref"], "note": "animals bought"})
    return out


_EXTRA = {"health": ("Vaccines, medicine & vet", "টিকা, ওষুধ ও ডাক্তার"), "chicks": ("Chicks / ducklings bought", "বাচ্চা কেনা"),
          "animals_bought": ("Animals bought", "কেনা পশু")}


def cat_label(e, bn):
    if e["cat_key"] == "pe":
        return pc.label(pc.EXPENSE_LABEL, e["cat"], bn)
    if e["cat_key"] == "pi":
        return pc.label(pc.INCOME_LABEL, e["cat"], bn)
    if e["cat_key"] in ("ph", "pc", "lh", "lc"):
        return pc.label(_EXTRA, e["cat"], bn)
    if e["cat_key"] == "le":
        return pc.label(lc.EXPENSE_LABEL, e["cat"], bn)
    if e["cat_key"] == "li":
        return pc.label(lc.INCOME_LABEL, e["cat"], bn)
    return e["cat"]


def section_totals(entries):
    """Income, expenses and net for each farm section that has any entry, in the fixed section order ('other' last)."""
    acc = {}
    for e in entries:
        d = acc.setdefault(e.get("section") or "other", {"income": 0.0, "expense": 0.0, "entries": 0})
        d[e["kind"]] += e["amount"]; d["entries"] += 1
    out = []
    for k in list(fs.ORDER) + ["other"]:
        if k in acc:
            d = acc[k]
            out.append({"key": k, "income": d["income"], "expense": d["expense"], "net": d["income"] - d["expense"], "entries": d["entries"]})
    return out


def pick_section(arg, available):
    """The section asked for, if it exists in the person's data; otherwise None (= all sections together)."""
    return arg if arg in available else None


def _months(start, end):
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month):
        yield "%04d-%02d" % (y, m)
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def summarize(entries, start, end, bn=False, farm_areas=None):
    inc = sum(e["amount"] for e in entries if e["kind"] == "income")
    exp = sum(e["amount"] for e in entries if e["kind"] == "expense")
    months = {k: {"income": 0.0, "expense": 0.0} for k in _months(start, end)}
    cats = {"income": {}, "expense": {}}
    farms, batches, groups = {}, {}, {}
    for e in entries:
        k = e["date"][:7]
        if k in months:
            months[k][e["kind"]] += e["amount"]
        c = cat_label(e, bn)
        cats[e["kind"]][c.lower()] = cats[e["kind"]].get(c.lower(), [c, 0.0])
        cats[e["kind"]][c.lower()][1] += e["amount"]
        bucket = farms if e["source"] == "crop" else (groups if e["source"] == "livestock" else batches)
        b = bucket.setdefault(e["ref"], {"name": e["ref"], "income": 0.0, "expense": 0.0})
        b[e["kind"]] += e["amount"]

    def cat_rows(kind, total):
        rows = sorted(cats[kind].values(), key=lambda x: -x[1])
        return [{"cat": c, "amount": a, "pct": round(a / total * 100) if total else 0} for c, a in rows]

    def sidebar(d, areas=None):
        out = []
        for v in sorted(d.values(), key=lambda x: -(x["income"] - x["expense"])):
            v["net"] = v["income"] - v["expense"]
            area = (areas or {}).get(v["name"])
            v["area"] = area
            v["per_acre"] = round(v["net"] / area) if area else None
            out.append(v)
        return out

    from datetime import datetime
    month_rows = [{"m": k, "label": datetime.strptime(k, "%Y-%m").strftime("%b %Y"), "income": v["income"], "expense": v["expense"],
                   "net": v["income"] - v["expense"]} for k, v in months.items()]
    crop = [e for e in entries if e["source"] == "crop"]
    pou = [e for e in entries if e["source"] == "poultry"]
    liv = [e for e in entries if e["source"] == "livestock"]
    part = lambda xs, k: sum(e["amount"] for e in xs if e["kind"] == k)
    return {"start": start.isoformat(), "end": end.isoformat(), "entries": len(entries),
            "income": inc, "expense": exp, "net": inc - exp,
            "months": month_rows, "inc_cats": cat_rows("income", inc), "exp_cats": cat_rows("expense", exp),
            "farms": sidebar(farms, farm_areas), "batches": sidebar(batches), "groups": sidebar(groups),
            "crop": {"income": part(crop, "income"), "expense": part(crop, "expense")},
            "poultry": {"income": part(pou, "income"), "expense": part(pou, "expense")},
            "livestock": {"income": part(liv, "income"), "expense": part(liv, "expense")}}


def card_data(conn, uid, section, today, bn=False):
    """A small income/expense card for one farm section: this month, the last 30 days and this year so far.

    Uses the same entries as the statement (collect), so both always agree. Returns None when the section has no money entry this year.
    """
    start = date(today.year, 1, 1)
    entries = [e for e in collect(conn, uid, start, today) if e["section"] == section]
    if not entries:
        return None
    first = today.replace(day=1).isoformat()
    last30 = (today - timedelta(days=29)).isoformat()
    spans = (("month", first), ("last30", last30), ("year", start.isoformat()))
    out = []
    for key, frm in spans:
        xs = [e for e in entries if e["date"] >= frm]
        i = sum(e["amount"] for e in xs if e["kind"] == "income")
        x = sum(e["amount"] for e in xs if e["kind"] == "expense")
        out.append({"key": key, "income": i, "expense": x, "net": i - x, "entries": len(xs)})
    cats = {}
    for e in entries:
        if e["kind"] == "expense" and e["date"] >= first:
            c = cat_label(e, bn)
            cats[c.lower()] = cats.get(c.lower(), [c, 0.0])
            cats[c.lower()][1] += e["amount"]
    top = sorted(cats.values(), key=lambda v: -v[1])[:3]
    return {"spans": out, "top_expenses": [{"cat": c, "amount": a} for c, a in top]}
