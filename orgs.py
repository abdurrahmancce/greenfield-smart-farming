"""Organisation groups: rules with no database and no Flask.

A dealer, cooperative or NGO gets an organisation account (switched on by the owner). It has a join code. A farmer who types that code
and ticks the consent box shares a SUMMARY with the organisation: name, which farm sections have money entries, and income, expenses and
net per section. Nothing else. The farmer can stop sharing at any time and it takes effect at once.
"""
import re
import secrets

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"        # no 0/O, 1/I: easy to read out over the phone
CODE_LEN = 10
MAX_FARMERS = 200                                      # one organisation's panel stays quick and the page small
MAX_NAME = 80


def new_code():
    """Ten characters from a 32-letter alphabet (50 bits), shown as XXXXX-XXXXX."""
    raw = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LEN))
    return raw[:5] + "-" + raw[5:]


def clean_code(text):
    """What a person typed -> the stored form, or '' if it cannot be a code. Spaces, dashes and case do not matter."""
    raw = re.sub(r"[\s\-_.]", "", str(text or "")).upper()
    if len(raw) != CODE_LEN or any(ch not in ALPHABET for ch in raw):
        return ""
    return raw[:5] + "-" + raw[5:]


def clean_name(text):
    """A single plain line, at most MAX_NAME characters."""
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f<>]", " ", str(text or ""))).strip()[:MAX_NAME]
