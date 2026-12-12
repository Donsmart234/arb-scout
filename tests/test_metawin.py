import json
from pathlib import Path

from books.metawin import parse

FIX = Path(__file__).parent / "fixtures" / "metawin_soccer.json"


def test_parse_soccer():
    recs = parse("football", json.loads(FIX.read_text()))
    liv = [r for r in recs if r.home == "Liverpool"]
    assert liv and liv[0].event_key == "sr:match:72221490"
    assert liv[0].start_utc.isoformat() == "2026-12-12T15:00:00+00:00"   # 12:00 at -03:00
    one = {(r.market, r.line, r.outcome): r.odds for r in liv}
    assert one[("1X2", "", "1")] == 2.03 and one[("1X2", "", "X")] == 3.8
    assert one[("OU", "2.5", "O")] == 1.75 and one[("BTTS", "", "Y")] == 1.66
    assert all(r.currency == "USD" and r.url.startswith("https://metawin.com/sports/matches/") for r in liv)
