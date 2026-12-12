"""Event matching across books: Betradar id first, then normalised competitor names + start time (+-30 min)."""
from __future__ import annotations

import re
import unicodedata
from datetime import timedelta
from difflib import SequenceMatcher

STOP = {"fc", "cf", "sc", "afc", "ac", "cd", "fk", "sk", "club", "de", "the", "united", "utd", "city", "sv", "if",
        "bk", "jr", "women", "w", "u21", "u23", "u19"}
ALIASES = {"man": "manchester", "intl": "international", "st": "saint", "ath": "athletic", "atl": "atletico"}


def norm(name: str) -> str:
    s = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\(.*?\)", " ", s)
    if "," in s:                       # "Lamkhanat, Bilal" -> "bilal lamkhanat"
        last, _, first = s.partition(",")
        s = f"{first} {last}"
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    toks = [ALIASES.get(t, t) for t in s.split()]
    toks = [t for t in toks if t not in STOP]
    return " ".join(toks)


def name_sim(a: str, b: str) -> float:
    na, nb = norm(a), norm(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    ta, tb = set(na.split()), set(nb.split())
    if ta == tb:
        return 1.0
    # surname match for fighters/players: "A. Pereira" vs "Alex Pereira"; "Pereira A" etc.
    long_a = {t for t in ta if len(t) > 2}
    long_b = {t for t in tb if len(t) > 2}
    inter = long_a & long_b
    jacc = len(inter) / max(1, len(long_a | long_b))
    seq = SequenceMatcher(None, na, nb).ratio()
    contain = 0.9 if (na in nb or nb in na) and min(len(na), len(nb)) >= 4 else 0.0
    surname = 0.88 if inter and (max(inter, key=len) == sorted(long_a, key=len)[-1]
                                 or max(inter, key=len) == sorted(long_b, key=len)[-1]) else 0.0
    return max(seq, jacc, contain, surname)


def same_event(h1, a1, t1, h2, a2, t2, thresh: float = 0.82, window_min: int = 30):
    """Return 'same', 'swapped' or None."""
    if abs((t1 - t2).total_seconds()) > window_min * 60:
        return None
    if min(name_sim(h1, h2), name_sim(a1, a2)) >= thresh:
        return "same"
    if min(name_sim(h1, a2), name_sim(a1, h2)) >= thresh:
        return "swapped"
    return None


def window(t, minutes=30):
    return t - timedelta(minutes=minutes), t + timedelta(minutes=minutes)
