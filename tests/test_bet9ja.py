from books.bet9ja import parse_events, tournaments

SPORTS = {"R": "OK", "D": {"PAL": {"1": {"S_DESC": "Soccer", "NUM": 900, "SG": {
    "11": {"SG_DESC": "England", "NUM": 60, "G": {"170880": {"G_DESC": "Premier League", "NUM": 20},
                                                 "170881": {"G_DESC": "Championship", "NUM": 40}}},
    "12": {"SG_DESC": "Spain", "NUM": 10, "G": [{"ID": 180001, "G_DESC": "LaLiga", "NUM": 10}]}}},
    "2": {"S_DESC": "Basketball", "NUM": 50, "SG": {"21": {"NUM": 50, "G": {"999": {"NUM": 50}}}}}}}}

EVENTS = {"R": "OK", "D": {"E": [
    {"DS": "Arsenal - Chelsea", "GN": "Premier League", "STARTDATE": "2026-12-20 16:00:00", "EXTID": "61300607",
     "O": {"S_1X2_1": "2.1", "S_1X2_X": "3.4", "S_1X2_2": 3.2, "S_OU@2.5_O": "1.8", "S_OU@2.5_U": "2.0",
           "S_DC_1X": "1.3", "S_GGNG_Y": "1.7"}}]}}


def test_tournaments_leaf_groups_soccer_only():
    t = tournaments(SPORTS)
    assert t == [("170881", 40), ("170880", 20), ("180001", 10)]


def test_parse_events():
    recs = parse_events(EVENTS)
    assert {(r.market, r.line, r.outcome, r.odds) for r in recs} == {
        ("1X2", "", "1", 2.1), ("1X2", "", "X", 3.4), ("1X2", "", "2", 3.2),
        ("OU", "2.5", "O", 1.8), ("OU", "2.5", "U", 2.0), ("BTTS", "", "Y", 1.7)}
    r = recs[0]
    assert r.home == "Arsenal" and r.away == "Chelsea" and r.event_key == "sr:match:61300607"
    assert r.start_utc.hour == 15
