"""Bet9ja desktop feapi (Nigeria only: reached through the user's phone relay).

1) GetSports lists the soccer tournaments with their event counts; 2) GetEventsInGroup returns each tournament's
events with the main odds (S_1X2_*, S_OU@2.5_*, BTTS). EXTID is the Sportradar id, so events match other books
exactly. Start times are Lagos time."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from books.base import Book
from models import OddsRec

BASE = "https://sports.bet9ja.com/desktop/feapi/PalimpsestAjax/"
CV = "1.301.2.225"
SPORTS_URL = f"{BASE}GetSports?DISP=0&v_cache_version={CV}"
GROUP_URL = BASE + "GetEventsInGroup?GROUPID={gid}&DISP=0&v_cache_version=" + CV
MAX_GROUPS = 45
WAT = timezone(timedelta(hours=1))
KEYS = {"S_1X2_1": ("1X2", "", "1"), "S_1X2_X": ("1X2", "", "X"), "S_1X2_2": ("1X2", "", "2"),
        "S_OU@2.5_O": ("OU", "2.5", "O"), "S_OU@2.5_U": ("OU", "2.5", "U"),
        "S_GGNG_Y": ("BTTS", "", "Y"), "S_GGNG_N": ("BTTS", "", "N"),
        "S_GGNG_GG": ("BTTS", "", "Y"), "S_GGNG_NG": ("BTTS", "", "N")}


def _has_num(node) -> bool:
    if isinstance(node, dict):
        return any((isinstance(v, (dict, list)) and (_is_group(v) or _has_num(v))) for v in node.values())
    if isinstance(node, list):
        return any(_is_group(v) or _has_num(v) for v in node)
    return False


def _is_group(n) -> bool:
    return isinstance(n, dict) and bool(n.get("NUM"))


def tournaments(data) -> list[tuple[str, int]]:
    """(group id, events) for soccer tournaments (leaf nodes with an event count), biggest first."""
    pal = ((data or {}).get("D") or {}).get("PAL") or {}
    soccer = pal.get("1") or {}
    out: dict[str, int] = {}

    def walk(node, key=None):
        if isinstance(node, dict):
            gid = str(node.get("ID") or node.get("G_ID") or key or "")
            if _is_group(node) and gid.isdigit() and not _has_num(node) and node is not soccer:
                out[gid] = int(node["NUM"])
            for k, v in node.items():
                if isinstance(v, (dict, list)):
                    walk(v, k)
        elif isinstance(node, list):
            for v in node:
                walk(v)
    walk(soccer)
    return sorted(out.items(), key=lambda x: -x[1])


def _start(s):
    try:
        return datetime.fromisoformat(str(s).replace("T", " ")).replace(tzinfo=WAT).astimezone(timezone.utc)
    except ValueError:
        return None


def parse_events(data) -> list[OddsRec]:
    d = (data or {}).get("D") or {}
    evs = d.get("E") or []
    if isinstance(evs, dict):
        evs = list(evs.values())
    out = []
    for ev in evs:
        ds = str(ev.get("DS") or "")
        if " - " not in ds or not isinstance(ev.get("O"), dict):
            continue
        home, away = [x.strip() for x in ds.split(" - ", 1)]
        start = _start(ev.get("STARTDATE"))
        if not start:
            continue
        key = f"sr:match:{ev['EXTID']}" if str(ev.get("EXTID") or "").isdigit() else None
        for k, v in ev["O"].items():
            if k not in KEYS:
                continue
            try:
                odds = float(v.get("v") if isinstance(v, dict) else v)
            except (TypeError, ValueError):
                continue
            if odds <= 1.0:
                continue
            m, line, oc = KEYS[k]
            out.append(OddsRec("Bet9ja", key, "football", home, away, start, m, line, oc, odds,
                               url="https://sports.bet9ja.com/", currency="NGN", tournament=str(ev.get("GN") or "")))
    return out


class Bet9ja(Book):
    name = "Bet9ja"

    async def fetch(self, http, sports=None):
        if sports and "football" not in sports:
            return []
        groups = tournaments(await http.get(SPORTS_URL))[:MAX_GROUPS]
        if not groups:
            self.note = "reachable, but no soccer tournaments found"
            return []
        self.note = ""
        out = []
        for gid, _n in groups:
            try:
                out += parse_events(await http.get(GROUP_URL.format(gid=gid)))
            except Exception:  # noqa: BLE001
                continue
        return out
