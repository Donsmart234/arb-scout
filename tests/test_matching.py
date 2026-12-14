from datetime import datetime, timedelta, timezone

from matching import name_sim, norm, same_event

T = datetime(2026, 12, 13, 3, 0, tzinfo=timezone.utc)


def test_norm_comma_names_and_clubs():
    assert norm("Pereira, Alex") == "alex pereira"
    assert norm("Manchester City FC") == "manchester"
    assert norm("Sunderland AFC (Thug)") == "sunderland"


def test_name_sim():
    assert name_sim("Pereira, Alex", "Alex Pereira") == 1.0
    assert name_sim("Man City", "Manchester City") >= 0.82
    assert name_sim("Atl. Madrid", "Atletico Madrid") >= 0.82
    assert name_sim("Chelsea", "Arsenal") < 0.6


def test_same_event_time_window_and_swap():
    assert same_event("Alex Pereira", "Sergei Pavlovich", T, "Pereira, Alex", "Pavlovich, Sergei",
                      T + timedelta(minutes=20)) == "same"
    assert same_event("Alex Pereira", "Sergei Pavlovich", T, "Pavlovich, Sergei", "Pereira, Alex", T) == "swapped"
    assert same_event("Alex Pereira", "Sergei Pavlovich", T, "Alex Pereira", "Sergei Pavlovich",
                      T + timedelta(minutes=45)) is None
    assert same_event("Chelsea", "Arsenal", T, "Chelsea U21", "Everton", T) is None
    assert same_event("Chelsea", "Arsenal", T, "Chelsea U21", "Arsenal U21", T, sport="football") is None
