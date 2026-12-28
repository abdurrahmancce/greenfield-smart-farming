"""The green "New" pills: which screens and sections changed recently, and not yet looked at by this person.

Pure functions only (no Flask, no database), so the rules are easy to test.

HOW IT WORKS
  * Each changelog entry may say which screens it touched:  screens=["poultry"]  and, optionally, which part of a
    screen is new:  sections=["plans:statement"]  (a section key is  <screen>:<name>).
    A screen key is the first part of its address: /poultry/5 -> "poultry", /farm-report -> "farm-report".
  * A pill shows while the entry is recent (FRESH_DAYS) and newer than the last time this person opened that screen.
  * Opening the screen records "seen up to update N" in a cookie of THAT browser (per device, not per account), so the
    pill never comes back after a reload or after signing in again, while another phone still shows it until it is opened there.
  * An entry that is older than the person's account never makes a pill: it was not new to them.
"""
from datetime import date

FRESH_DAYS = 14          # a pill is only shown for updates younger than this


def screen_of(path_or_key):
    """'/poultry/5?tab=daily' -> 'poultry'; 'poultry' -> 'poultry'; '/' -> ''."""
    s = str(path_or_key or "").split("?", 1)[0].split("#", 1)[0].strip("/")
    return s.split("/", 1)[0].lower()[:40]


def section_screen(key):
    """'plans:statement' -> 'plans'."""
    return str(key).split(":", 1)[0].lower()[:40]


def known_screens(releases):
    """Every screen any update mentions (so the 'seen' call can ignore anything else)."""
    out = set()
    for r in releases:
        out.update(r.get("screens") or ())
        out.update(section_screen(k) for k in (r.get("sections") or ()))
    return out


def _day(value):
    return str(value or "")[:10]


MAX_SEEN = 40


def parse_seen(text):
    """Cookie text 'poultry:57|plans:57' -> {'poultry': 57, 'plans': 57}. Anything odd is dropped; never raises."""
    out = {}
    for part in str(text or "")[:900].split("|"):
        name, _, num = part.partition(":")
        name = name.strip().lower()
        if not name or len(name) > 40 or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789-" for c in name):
            continue
        if not num.isdigit() or len(num) > 6:
            continue
        out[name] = int(num)
        if len(out) >= MAX_SEEN:
            break
    return out


def dump_seen(seen):
    """{'poultry': 57} -> 'poultry:57' (sorted, at most MAX_SEEN screens)."""
    items = sorted((str(k), int(v)) for k, v in seen.items())[:MAX_SEEN]
    return "|".join(f"{k}:{v}" for k, v in items)


def pending(releases, seen, today, signup_day="", fresh_days=FRESH_DAYS):
    """What is new for this person right now.

    releases    changelog entries, oldest first (an entry's number is its position, starting at 1)
    seen        {screen: number of the latest update already acknowledged on that screen}
    today       a date
    signup_day  'YYYY-MM-DD' of the person's account ('' = unknown -> no cut-off)
    returns     (set of screen keys, set of section keys)
    """
    screens, sections = set(), set()
    signup_day = _day(signup_day)
    for n, r in enumerate(releases, 1):
        sc, se = r.get("screens") or (), r.get("sections") or ()
        if not (sc or se):
            continue
        try:
            age = (today - date.fromisoformat(r["date"])).days
        except (KeyError, ValueError):
            continue
        if age > fresh_days or age < 0:
            continue
        if signup_day and r["date"] < signup_day:      # existed before they joined: not new to them
            continue
        for s in sc:
            if n > int(seen.get(s, 0)):
                screens.add(s)
        for k in se:
            if n > int(seen.get(section_screen(k), 0)):
                sections.add(k)
    return screens, sections
