"""Event matching across books: Betradar id first, then normalised competitor names + start time.

Strict for team sports (a false join makes a fake arb, e.g. 2026-12-14 "Yangon City (Women)" on 1xBet joined to
"Yangon United" on MSport and showed +90.6%):
- both teams must match (no fighter-style surname shortcut);
- qualifier tokens must agree when both names carry one (City vs United, Town vs County -> different clubs);
- squad markers (women, U17-U23, reserves/II/B, youth) must be the same on both sides, read from the team names and
  the league name;
- kick-off within 10 minutes, or within 30 minutes when both books name the same league."""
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


KIND = {"city", "united", "town", "county", "rovers", "wanderers", "athletic", "albion", "rangers", "borough",
        "hotspur", "olympic", "sporting", "real", "dynamo", "inter"}
KIND_ALIAS = {"utd": "united", "ath": "athletic", "dinamo": "dynamo", "olimpic": "olympic"}
MARKER_RE = (
    ("women", re.compile(r"\b(women|womens|woman|ladies|female|feminin\w*|femenin\w*|frauen|dames|wfc)\b|\(w\)|\sw$")),
    ("youth", re.compile(r"\b(youth|academy|juniors?|jun|primavera)\b")),
    ("reserves", re.compile(r"\b(reserves?|res|ii|b team)\b|\s(b|ii)$")),
)
AGE_RE = re.compile(r"\bu[\s-]?(1[5-9]|2[0-3])\b|\bunder[\s-]?(1[5-9]|2[0-3])\b")
TEAM_SPORTS = ("football", "basketball")
NEAR_MIN = 10        # kick-off must be this close...
LEAGUE_MIN = 30      # ...or this close when both books name the same league


def _raw(name: str) -> str:
    s = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", s.replace("_", " ").replace(".", " ")).strip()


def markers(*texts: str) -> frozenset:
    """Squad markers in team / league names: women, youth, reserves, u19/u21/... ."""
    out = set()
    for t in texts:
        r = _raw(t)
        if not r:
            continue
        for k, rx in MARKER_RE:
            if rx.search(r):
                out.add(k)
        for m in AGE_RE.finditer(r):
            out.add("u" + (m.group(1) or m.group(2)))
    return frozenset(out)


def kinds(name: str) -> set:
    toks = re.sub(r"[^a-z0-9 ]+", " ", _raw(re.sub(r"\(.*?\)", " ", name or ""))).split()
    return {KIND_ALIAS.get(t, t) for t in toks if KIND_ALIAS.get(t, t) in KIND}


def kinds_clash(a: str, b: str) -> bool:
    ka, kb = kinds(a), kinds(b)
    return bool(ka and kb and ka != kb)


def league_match(a: str, b: str) -> bool:
    ta = {t for t in norm(a).split() if len(t) > 2}
    tb = {t for t in norm(b).split() if len(t) > 2}
    if not ta or not tb:
        return False
    return len(ta & tb) / min(len(ta), len(tb)) >= 0.5 and markers(a) == markers(b)


def team_match(a: str, b: str, ta: str = "", tb: str = "", thresh: float = 0.82) -> bool:
    """Strict team-name check for team sports."""
    if kinds_clash(a, b):
        return False
    if markers(a, ta) != markers(b, tb):
        return False
    return name_sim(a, b, strict=True) >= thresh


def name_sim(a: str, b: str, strict: bool = False) -> float:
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
    if strict:
        return max(seq, jacc, contain)
    surname = 0.88 if inter and (max(inter, key=len) == sorted(long_a, key=len)[-1]
                                 or max(inter, key=len) == sorted(long_b, key=len)[-1]) else 0.0
    return max(seq, jacc, contain, surname)


def same_event(h1, a1, t1, h2, a2, t2, thresh: float = 0.82, window_min: int = 30, sport: str = "",
               league1: str = "", league2: str = ""):
    """Return 'same', 'swapped' or None. Team sports use the strict rules in the module docstring."""
    gap = abs((t1 - t2).total_seconds())
    if sport in TEAM_SPORTS:
        if gap > NEAR_MIN * 60 and not (gap <= LEAGUE_MIN * 60 and league_match(league1, league2)):
            return None
        if team_match(h1, h2, league1, league2, thresh) and team_match(a1, a2, league1, league2, thresh):
            return "same"
        if team_match(h1, a2, league1, league2, thresh) and team_match(a1, h2, league1, league2, thresh):
            return "swapped"
        return None
    if gap > window_min * 60:
        return None
    if min(name_sim(h1, h2), name_sim(a1, a2)) >= thresh:
        return "same"
    if min(name_sim(h1, a2), name_sim(a1, h2)) >= thresh:
        return "swapped"
    return None


def window(t, minutes=30):
    return t - timedelta(minutes=minutes), t + timedelta(minutes=minutes)
