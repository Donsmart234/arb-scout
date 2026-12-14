from __future__ import annotations

import re
from datetime import datetime, timezone

SPORTS = ("football", "mma", "tennis", "basketball", "boxing")
# Betradar market / outcome ids shared by SportyBet, MSport and Stake (provider betradar)
BR_MARKETS = {"1": "1X2", "18": "OU", "29": "BTTS", "186": "WIN2", "219": "WIN2"}
BR_OUTCOMES = {
    "1X2": {"1": "1", "2": "X", "3": "2"},
    "OU": {"12": "O", "13": "U"},
    "BTTS": {"74": "Y", "76": "N"},
    "WIN2": {"4": "1", "5": "2"},
}
OU_LINE = "2.5"


def ms_to_dt(ms) -> datetime:
    return datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc)


def slug_us(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "_", s or "")


class Book:
    name = "?"
    currency = "NGN"
    sports = SPORTS

    def __init__(self):
        self.status = "not tried"
        self.ok = None          # True working / False blocked or failing / None not tried
        self.count = 0
        self.events = 0
        self.last_error = ""
        self.last_scan = None
        self.boosts = 0

    async def fetch(self, http, sports=SPORTS) -> list:
        raise NotImplementedError
