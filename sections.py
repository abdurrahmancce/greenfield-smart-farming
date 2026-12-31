"""Farm sections: which kinds of farm a person runs, and which records belong to which section.

Pure rules with no database and no Flask, so they are easy to test.
A section is one of: crop, chicken, duck, cattle, goat.
Poultry batches and livestock groups already carry a 'kind', and that kind alone decides the section,
so splitting Poultry into Chicken/Duck and Cattle & Goats into Cattle/Goat moves no stored record.
"""

ORDER = ("crop", "chicken", "duck", "cattle", "goat")

NAMES = {                      # (English, Bangla, Font Awesome icon)
    "crop":    ("Crop farm",    "ফসলের খামার",  "fa-seedling"),
    "chicken": ("Chicken farm", "মুরগির খামার",  "fa-egg"),
    "duck":    ("Duck farm",    "হাঁসের খামার",  "fa-feather"),
    "cattle":  ("Cattle farm",  "গরুর খামার",    "fa-cow"),
    "goat":    ("Goat farm",    "ছাগলের খামার",  "fa-paw"),
}

POULTRY_KINDS = {"chicken": ("broiler", "layer", "sonali", "desi"), "duck": ("duck", "duck_meat")}
LIVESTOCK_KINDS = {"cattle": ("dairy_cow", "fattening_cattle"), "goat": ("goat", "dairy_goat")}


def parse(csv):
    """'duck,crop,crop,xyz' -> ['crop', 'duck']: known sections only, no repeats, always in the fixed order."""
    want = {p.strip().lower() for p in str(csv or "").split(",")}
    return [s for s in ORDER if s in want]


def dump(keys):
    return ",".join(s for s in ORDER if s in set(keys or ()))


def name(key, bn=False):
    n = NAMES.get(key)
    return (n[1] if bn else n[0]) if n else ""


def icon(key):
    return NAMES.get(key, ("", "", "fa-leaf"))[2]


def module_of(key):
    """Which record module a section uses: 'crop', 'poultry' or 'livestock'."""
    if key in POULTRY_KINDS:
        return "poultry"
    if key in LIVESTOCK_KINDS:
        return "livestock"
    return "crop"


def kinds_of(key):
    """The batch/group kinds that live in this section (empty for crops)."""
    return POULTRY_KINDS.get(key) or LIVESTOCK_KINDS.get(key) or ()


def section_of_poultry(kind):
    for s, ks in POULTRY_KINDS.items():
        if kind in ks:
            return s
    return None


def section_of_livestock(kind):
    for s, ks in LIVESTOCK_KINDS.items():
        if kind in ks:
            return s
    return None


def home_path(key):
    """Where opening a section lands: the crop dashboard, or that animal section's own dashboard."""
    return "/dashboard" if key not in ORDER or key == "crop" else "/section/%s/dashboard" % key


def list_path(key):
    """The page that lists the section's records and holds the form that adds a new one."""
    return {"crop": "/farms", "chicken": "/poultry", "duck": "/poultry", "cattle": "/livestock", "goat": "/livestock"}.get(key, "/dashboard")


def detect(has_farms, poultry_kinds, livestock_kinds):
    """Sections implied by records the person already has (used until they choose for themselves)."""
    found = set()
    if has_farms:
        found.add("crop")
    for k in poultry_kinds or ():
        s = section_of_poultry(k)
        if s:
            found.add(s)
    for k in livestock_kinds or ():
        s = section_of_livestock(k)
        if s:
            found.add(s)
    return [s for s in ORDER if s in found]


def pick_current(enabled, wanted):
    """The section to show: the wanted one if it is switched on, else the first switched-on one, else crop."""
    if wanted in enabled:
        return wanted
    return enabled[0] if enabled else "crop"
