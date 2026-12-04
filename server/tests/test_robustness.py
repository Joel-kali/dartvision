"""Detection under realistic disturbances, through the real engine (see app/bench.py, tools/benchmark.py)."""

import numpy as np
import pytest

from app.bench import CONDITIONS, run
from app.calibration import CameraCalibration
from app.detector import DetectionParams, change_mask, light_gain
from app.simulation import Scene, SimDart, ground_truth_calibration, render, ring_camera

SIZE = (1280, 720)


@pytest.mark.parametrize("name, min_correct", [
    ("verzeichnung", 14), ("belichtung", 14), ("kamera-verschoben", 14), ("schatten", 13), ("alles", 13),
])
def test_benchmark_conditions(name, min_correct):
    res = run(CONDITIONS[name], rounds=5, seed=7)
    print("\n" + res.row())
    assert res.missing <= 1
    assert res.correct >= min_correct
    assert res.median_mm < 1.5


def test_light_gain_ignores_darts():
    pose = ring_camera(-45)
    before = render(pose, Scene(), SIZE, rng=np.random.default_rng(0))
    after = render(pose, Scene(darts=[SimDart(20, 40)], brightness=0.85, gradient=0.1), SIZE,
                   rng=np.random.default_rng(1))
    g = light_gain(before, after)
    assert g is not None
    # 0.85 overall, darker on the left than on the right
    assert 0.75 < float(np.median(g)) < 0.95
    assert g[:, :100].mean() < g[:, -100:].mean()


def test_exposure_change_keeps_sensitivity():
    """Without light correction a brighter frame raises the noise threshold so much that the dart is lost."""
    from app.detector import find_dart

    pose = ring_camera(-135)
    cal = CameraCalibration.from_points("b", SIZE, ground_truth_calibration(pose, ["D20|1", "D6|10", "D3|19", "D11|14"]))
    before = render(pose, Scene(), SIZE)
    after = render(pose, Scene(darts=[SimDart(-40, 60)], brightness=1.15), SIZE)
    on = change_mask(before, after, cal.roi_mask(), DetectionParams())
    off = change_mask(before, after, cal.roi_mask(), DetectionParams(normalize_light=False))
    assert on.threshold < 40 < 80 < off.threshold
    good = find_dart(on, cal, DetectionParams(), "b")
    bad = find_dart(off, cal, DetectionParams(), "b")
    assert good is not None
    assert bad is None or bad.area_px < 0.5 * good.area_px     # only bits of the flight survive


def test_bool_params_from_dict():
    p = DetectionParams.from_dict({"shadow_suppression": "false", "normalize_light": False, "auto_tracking": 1})
    assert p.shadow_suppression is False and p.normalize_light is False and p.auto_tracking is True
