import pytest

from app.board import Hit
from app.games import GameOver, checkout, create_game, load_game

H = Hit.parse


def throw(game, *labels):
    for lab in labels:
        game.add_dart(H(lab))


def test_x01_basic_turns_and_average():
    g = create_game("x01", ["Anna", "Ben"], {"start": 501})
    throw(g, "T20", "T20", "T20")
    assert g.to_dict()["players"][0]["score"] == 321
    assert g.current_player == 1
    throw(g, "S1", "S5", "S20")
    assert g.to_dict()["players"][1]["score"] == 475
    assert g.current_player == 0
    assert g.to_dict()["players"][0]["stats"]["average"] == 180.0


def test_x01_bust_reverts_turn():
    g = create_game("x01", ["A", "B"], {"start": 101})
    throw(g, "T20", "S1", "S20")                # 101 -> 20
    throw(g, "S1", "S1", "S1")
    throw(g, "S10", "S20")                      # 20 - 10 = 10, then -10 -> bust
    view = g.to_dict()
    assert view["players"][0]["score"] == 20
    assert view["last_turn"]["bust"] is True
    assert g.current_player == 1


def test_x01_double_out_rules():
    g = create_game("x01", ["A"], {"start": 40, "out": "double"})
    throw(g, "S20", "S20")                      # reaches 0 without a double -> bust
    assert g.to_dict()["players"][0]["score"] == 40
    throw(g, "S19", "S19", "Miss")              # 40 - 38 = 2
    assert g.to_dict()["players"][0]["score"] == 2
    throw(g, "S1")                              # would leave 1 -> bust (cannot finish on a double)
    assert g.to_dict()["players"][0]["score"] == 2
    assert g.to_dict()["last_turn"]["bust"] is True
    throw(g, "D1")
    assert g.winner == 0
    with pytest.raises(GameOver):
        g.add_dart(H("S1"))


def test_x01_straight_and_master_out():
    g = create_game("x01", ["A"], {"start": 60, "out": "straight"})
    throw(g, "S20", "S20", "S20")
    assert g.winner == 0
    g = create_game("x01", ["A"], {"start": 60, "out": "master"})
    throw(g, "T20")
    assert g.winner == 0


def test_x01_double_in():
    g = create_game("x01", ["A"], {"start": 301, "in": "double"})
    throw(g, "T20", "S5", "D10")
    view = g.to_dict()
    assert view["players"][0]["score"] == 281
    assert [d["counted"] for d in view["last_turn"]["darts"]] == [False, False, True]


def test_undo_and_correct():
    g = create_game("x01", ["A", "B"], {"start": 501})
    throw(g, "T20", "S20", "S5")
    assert g.to_dict()["players"][0]["score"] == 416
    # the second dart was really a T20
    g.correct(1, H("T20"))
    assert g.to_dict()["players"][0]["score"] == 376
    assert g.events[1]["meta"]["corrected"] is True
    g.undo()
    assert g.to_dict()["players"][0]["score"] == 381
    assert g.current_player == 0
    assert len(g.current_turn.darts) == 2


def test_next_ends_turn_early_and_skips_empty_turn():
    g = create_game("x01", ["A", "B"], {"start": 501})
    throw(g, "S20")
    g.end_turn()
    assert g.current_player == 1
    g.end_turn()                                # B misses all three
    assert g.current_player == 0
    assert g.to_dict()["players"][1]["score"] == 501


def test_legs():
    g = create_game("x01", ["A", "B"], {"start": 40, "legs": 2})
    throw(g, "D20")
    assert g.winner is None
    v = g.to_dict()
    assert v["players"][0]["legs"] == 1 and v["leg"] == 2
    assert v["players"][0]["score"] == 40
    assert g.current_player == 1                # B starts leg 2
    throw(g, "S1", "S1", "S1")
    throw(g, "D20")
    assert g.winner == 0


def test_serialize_roundtrip():
    g = create_game("x01", ["A", "B"], {"start": 301, "out": "double"})
    throw(g, "T20", "T19", "D5")
    g2 = load_game(g.serialize())
    assert g2.to_dict()["players"] == g.to_dict()["players"]


def test_checkout_suggestions():
    assert [h.label for h in checkout(170, 3, "double")] == ["T20", "T20", "Bull"]
    assert [h.label for h in checkout(100, 3, "double")] == ["T20", "D20"]
    assert [h.label for h in checkout(40, 1, "double")] == ["D20"]
    assert checkout(169, 3, "double") is None
    assert checkout(171, 3, "double") is None
    assert checkout(41, 1, "double") is None
    assert len(checkout(41, 2, "double")) == 2


def test_cricket_marks_points_and_win():
    g = create_game("cricket", ["A", "B"])
    throw(g, "T20", "S20", "S20")               # A closes 20 and scores 40
    v = g.to_dict()
    assert v["players"][0]["marks"]["20"] == 3
    assert v["players"][0]["score"] == 40
    throw(g, "T20", "Miss", "Miss")             # B closes 20
    throw(g, "S20")                             # nobody open -> no points
    assert g.to_dict()["players"][0]["score"] == 40


def test_cricket_full_game():
    g = create_game("cricket", ["A", "B"])
    for t in ("T20", "T19", "T18", "T17", "T16", "T15"):
        g.add_dart(H(t))
        if g.current_turn is None and g.current_player == 1:
            throw(g, "Miss", "Miss", "Miss")
    throw(g, "Bull")
    assert g.winner is None
    throw(g, "25")
    assert g.winner == 0


def test_cricket_cutthroat():
    g = create_game("cricket", ["A", "B"], {"variant": "cutthroat"})
    throw(g, "T20", "S20", "Miss")
    v = g.to_dict()
    assert v["players"][0]["score"] == 0 and v["players"][1]["score"] == 20


def test_practice():
    g = create_game("practice", ["Solo"])
    throw(g, "T20", "Bull", "Miss", "S1")
    assert g.to_dict()["players"][0]["score"] == 111


def test_invalid():
    with pytest.raises(ValueError):
        create_game("x01", [])
    with pytest.raises(ValueError):
        create_game("x01", ["A"], {"out": "triple"})
    with pytest.raises(ValueError):
        create_game("golf", ["A"])
