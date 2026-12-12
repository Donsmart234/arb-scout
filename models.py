from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone


# market codes: "1X2" (football 3-way), "OU" (football over/under, line "2.5"), "BTTS",
# "WIN2" (2-way winner; stakes void/refunded on a draw), "WIN3" (3-way winner incl. draw, e.g. MMA/boxing on some books)
MARKET_LABEL = {"1X2": "Match result (1X2)", "OU": "Over/Under goals", "BTTS": "Both teams to score",
                "WIN2": "Winner (2-way, refunded on a draw)", "WIN3": "Winner (3-way, incl. draw)"}
OUTCOMES = {"1X2": ("1", "X", "2"), "OU": ("O", "U"), "BTTS": ("Y", "N"), "WIN2": ("1", "2"), "WIN3": ("1", "X", "2")}
SWAP = {"1": "2", "2": "1"}


@dataclass
class OddsRec:
    book: str
    event_key: str | None          # "sr:match:<id>" when the book exposes Betradar ids
    sport: str                     # football|mma|tennis|basketball|boxing
    home: str
    away: str
    start_utc: datetime
    market: str
    line: str
    outcome: str
    odds: float
    boosted: bool = False
    boost_max_stake: float | None = None   # in `currency`
    url: str = ""
    currency: str = "NGN"
    orig_odds: float | None = None
    note: str = ""
    tournament: str = ""

    def label(self) -> str:
        if self.market in ("1X2", "WIN2", "WIN3"):
            from sports import display_name
            return display_name({"1": self.home, "2": self.away, "X": "Draw"}[self.outcome])
        if self.market == "OU":
            return ("Over " if self.outcome == "O" else "Under ") + self.line
        if self.market == "BTTS":
            return "Both score: " + ("Yes" if self.outcome == "Y" else "No")
        return self.outcome


@dataclass
class Leg:
    rec: OddsRec
    stake: float = 0.0            # in rec.currency
    stake_ngn: float = 0.0


@dataclass
class Deal:
    kind: str                      # sport | boost | cex | p2p | nft
    key: str                       # dedupe key
    margin: float                  # % worst-case return (sports) / net % (others)
    title: str
    start_utc: datetime | None = None
    legs: list = field(default_factory=list)
    data: dict = field(default_factory=dict)
    found_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    num: int = 0
