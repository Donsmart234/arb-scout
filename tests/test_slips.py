import slips

READ = [{"book": "SportyBet", "home": "Pereira, Alex", "away": "Pavlovich, Sergei", "sport": "mma", "market": "Winner",
         "pick": "Pereira, Alex", "odds": 2.48, "orig_odds": None, "stake": 16100.0, "currency": "NGN", "status": "won",
         "returned": 39928.0, "score": "1:0"},
        {"book": "Stake", "home": "Alex Pereira", "away": "Sergei Pavlovich", "sport": "mma", "market": "Winner",
         "pick": "Sergei Pavlovich", "odds": 2.35, "orig_odds": 1.57, "stake": 12.2469, "currency": "USDT",
         "status": "lost", "returned": 0.0, "score": None},
        {"book": "Stake", "home": "Manchester City", "away": "Chelsea", "sport": "football", "market": "1x2",
         "pick": "Manchester City", "odds": 1.88, "orig_odds": 1.57, "stake": 4.0502, "currency": "USDT",
         "status": "void", "returned": None, "score": "3:3"}]


def test_groups_and_profit():
    bets = slips.build_bets(READ, 1380.0, now=1_000_000)
    assert len(bets) == 2
    ufc, city = bets
    assert len(ufc["legs"]) == 2 and ufc["status"] == "settled" and ufc["won"] == 0
    assert ufc["total_ngn"] == 33001 and ufc["profit"] == 39928 - 33001
    assert city["status"] == "void" and city["profit"] == 0


def test_open_slip_stays_open():
    b = slips.build_bet([dict(READ[0], status="open", returned=None)], 1380.0)
    assert b["status"] == "open" and b["profit"] is None
