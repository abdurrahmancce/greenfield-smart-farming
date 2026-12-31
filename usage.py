"""Which feature a page belongs to, for the owner's "who uses what" page.

Pure functions only. A page address (and its ?tab=) maps to ONE feature key, and a feature key to an English and a Bengali
name. Unknown addresses map to None and are never stored, so nobody can write an arbitrary label into the table.
Only the address is used. Nothing the person types or reads on the page is ever looked at.
"""
import re

SECTIONS = ("crop", "chicken", "duck", "cattle", "goat")

# key -> (English, Bengali)
FEATURES = {
    "dashboard": ("Dashboard", "ড্যাশবোর্ড"),
    "see_farm": ("See your farm", "আপনার খামার"),
    "farms": ("Farm management", "খামার ব্যবস্থাপনা"),
    "irrigation": ("Irrigation log", "সেচ"),
    "fertilizer": ("Fertilizer calculator", "সার হিসাব"),
    "disease": ("Disease detector", "রোগ সনাক্তকারী"),
    "market": ("Market prices", "বাজারদর"),
    "analytics": ("Analytics", "বিশ্লেষণ"),
    "growth": ("Growth tracking", "বৃদ্ধি"),
    "notes": ("Farm notes", "নোট"),
    "expenses": ("Income & expenses", "আয়-ব্যয়"),
    "planner": ("Plan before planting", "চাষের আগে হিসাব"),
    "forecast": ("Profit forecast", "লাভের পূর্বাভাস"),
    "farm_report": ("Farm report", "খামার রিপোর্ট"),
    "sensors": ("Soil sensors", "মাটির সেন্সর"),
    "calendar": ("Calendar", "ক্যালেন্ডার"),
    "weather": ("Weather", "আবহাওয়া"),
    "statement": ("Financial statement", "আর্থিক বিবরণী"),
    "plans": ("Plans", "প্ল্যান"),
    "profile": ("My profile", "আমার প্রোফাইল"),
    "updates": ("What's new", "নতুন কী"),
    "batches": ("Batches / groups list", "ব্যাচ / দলের তালিকা"),
    "batch_overview": ("Batch / group overview", "ব্যাচ / দলের সারসংক্ষেপ"),
    "daily": ("Daily records", "দৈনিক হিসাব"),
    "money": ("Costs & sales", "খরচ ও বিক্রি"),
    "health": ("Health & vaccines", "টিকা ও স্বাস্থ্য"),
    "weights": ("Weights", "ওজন"),
    "unit_report": ("Printable report", "প্রিন্টযোগ্য রিপোর্ট"),
}
_MILK = ("cattle", "goat")

_EXACT = {
    "/dashboard": "dashboard", "/farm": "see_farm", "/farms": "farms", "/irrigation": "irrigation", "/fertilizer": "fertilizer",
    "/disease": "disease", "/market": "market", "/analytics": "analytics", "/growth": "growth", "/notes": "notes",
    "/expenses": "expenses", "/planner": "planner", "/forecast": "forecast", "/report": "farm_report", "/sensors": "sensors",
    "/calendar": "calendar", "/weather": "weather", "/statement": "statement", "/statement/print": "statement",
    "/plans": "plans", "/profile": "profile", "/updates": "updates", "/poultry": "batches", "/livestock": "batches",
}
_RE_SECTION_DASH = re.compile(r"^/section/(?:chicken|duck|cattle|goat)/dashboard$")
_RE_UNIT = re.compile(r"^/(?:poultry|livestock)/\d{1,9}$")
_RE_UNIT_REPORT = re.compile(r"^/(?:poultry|livestock)/\d{1,9}/report$")
_TABS = {"daily": "daily", "money": "money", "health": "health", "weights": "weights"}


def classify(path, tab=""):
    """The feature key for a page address, or None when it is not a page we count."""
    p = (path or "")[:200]
    if not p.startswith("/") or "//" in p:
        return None
    p = p.rstrip("/") or "/"
    if p in _EXACT:
        return _EXACT[p]
    if _RE_SECTION_DASH.match(p):
        return "dashboard"
    if _RE_UNIT.match(p):
        return _TABS.get((tab or "").lower(), "batch_overview")
    if _RE_UNIT_REPORT.match(p):
        return "unit_report"
    return None


def feature_name(key, section, bn=False):
    """The name to show. Daily records are 'Daily & milk records' for cattle and goats."""
    en, b = FEATURES.get(key, (key, key))
    if key == "daily" and section in _MILK:
        en, b = "Daily & milk records", "দৈনিক ও দুধের হিসাব"
    return b if bn else en


def fmt_secs(secs):
    """Seconds as '1 h 5 min', '12 min' or '40 s'."""
    s = int(secs or 0)
    if s < 60:
        return "%d s" % s
    m = s // 60
    if m < 60:
        return "%d min" % m
    return "%d h %d min" % (m // 60, m % 60)
