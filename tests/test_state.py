from state import State, mark_sent, should_alert


def test_dedupe_requires_one_point_improvement():
    sent = {}
    assert should_alert(sent, "k", 3.0)
    mark_sent(sent, "k", 3.0, now=1000)
    assert not should_alert(sent, "k", 3.5)
    assert not should_alert(sent, "k", 3.99)
    assert should_alert(sent, "k", 4.0)
    assert should_alert(sent, "other", 2.0)


def test_dedupe_prunes_old_and_caps():
    sent = {}
    mark_sent(sent, "old", 2.0, now=0)
    mark_sent(sent, "new", 2.0, now=10 * 86400)
    assert "old" not in sent
    for i in range(120):
        mark_sent(sent, f"k{i}", 2.0, now=10 * 86400 + i)
    assert len(sent) <= 50 and "k119" in sent


def test_state_roundtrip_text():
    s = State()
    s["bank"], s["min"], s["crypto"] = 50000, 3, False
    mark_sent(s["sent"], "a", 2.5)
    t = s.compact()
    s2 = State()
    assert s2.load_text(t)
    assert s2["bank"] == 50000 and s2["min"] == 3 and s2["crypto"] is False and "a" in s2["sent"]
    assert not s2.load_text("random pinned text")
    assert len(t) < 4096


def test_full_dedupe_fits_one_telegram_message():
    s = State()
    for i in range(200):
        mark_sent(s["sent"], f"boost|sr:match:{77426592 + i}|WIN2|2.5", 12.34, now=1797000000 + i)
    assert len(s.compact()) < 4096


def test_min_margin_is_one_percent_and_old_saved_two_percent_migrates():
    import config
    assert config.MIN_MARGIN == 1 and config.MAX_EDGE_PCT == 15 and config.MAX_BOOST_EDGE_PCT == 30
    assert State()["min"] == 1
    old = State()
    assert old.load_dict({"bank": 70000, "min": 2}) is None   # saved before the 1% change: no min_v
    assert old["min"] == 1 and old["min_v"] == 1 and old["bank"] == 70000
    s = State()
    s["min"] = 3                                             # an owner setting saved after the change is kept
    s2 = State()
    s2.load_text(s.compact())
    assert s2["min"] == 3
