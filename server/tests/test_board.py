import math

import pytest

from app.board import (SEGMENT_ORDER, Hit, calibration_points, distance_to_wire, point_at, score_point,
                       segment_center_angle)


def at(r, ang):
    return score_point(*point_at(r, ang))


@pytest.mark.parametrize("number", SEGMENT_ORDER)
def test_every_segment_centre(number):
    a = segment_center_angle(number)
    assert at(140, a) == Hit(number, 1)
    assert at(103, a) == Hit(number, 3)
    assert at(166, a) == Hit(number, 2)
    assert at(60, a) == Hit(number, 1)


def test_bulls_and_miss():
    assert score_point(0, 0) == Hit(25, 2)
    assert score_point(6.0, 0) == Hit(25, 2)
    assert score_point(10, 0) == Hit(25, 1)
    assert score_point(0, 171) == Hit(0, 0)
    assert score_point(0, 171).score == 0


def test_segment_boundaries():
    # 20 spans 81..99 degrees
    assert at(140, 98.9).number == 20
    assert at(140, 99.1).number == 5
    assert at(140, 81.1).number == 20
    assert at(140, 80.9).number == 1
    assert at(140, 0.0).number == 6
    assert at(140, 180.0).number == 11
    assert at(140, 270.0).number == 3


def test_ring_boundaries():
    a = segment_center_angle(20)
    assert at(98.9, a).multiplier == 1
    assert at(99.1, a).multiplier == 3
    assert at(107.1, a).multiplier == 1
    assert at(161.9, a).multiplier == 1
    assert at(162.1, a).multiplier == 2
    assert at(169.9, a).multiplier == 2


def test_hit_labels_and_parse():
    assert Hit(20, 3).label == "T20" and Hit(20, 3).score == 60
    assert Hit(25, 2).label == "Bull" and Hit(25, 2).score == 50
    assert Hit(25, 1).label == "25"
    for text in ("T20", "D16", "S5", "Bull", "25", "Miss"):
        assert Hit.parse(text).label == text
    assert Hit.parse("50") == Hit(25, 2)
    assert Hit.parse("7") == Hit(7, 1)
    with pytest.raises(ValueError):
        Hit(25, 3)
    with pytest.raises(ValueError):
        Hit(21, 1)


def test_wire_distance():
    a = segment_center_angle(20)
    assert distance_to_wire(*point_at(103, a)) == pytest.approx(4.0, abs=1e-6)
    x, y = point_at(140, 81.0)
    assert distance_to_wire(x, y) < 1e-6


def test_calibration_points():
    pts = calibration_points()
    assert len(pts) == 41
    x, y = pts["D20|1"]
    assert math.hypot(x, y) == pytest.approx(170.0)
    assert math.degrees(math.atan2(y, x)) == pytest.approx(81.0)
    x, y = pts["D3|19"]
    assert math.degrees(math.atan2(y, x)) % 360 == pytest.approx(261.0)
