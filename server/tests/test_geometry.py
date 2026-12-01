import math

import numpy as np
import pytest

from app.calibration import CalibrationError, CameraCalibration
from app.geometry import (BoardObservation, apply_h, fuse, intersect, line_through, pose_from_homography,
                          transform_line_to_board)
from app.simulation import ground_truth_calibration, homography_of, ring_camera


@pytest.mark.parametrize("angle,height", [(-45, 70), (-135, 70), (-90, 40), (200, 120), (10, 90)])
def test_pose_recovered_from_homography(angle, height):
    pose = ring_camera(angle, height_mm=height)
    H = homography_of(pose)
    rec = pose_from_homography(H, (1280, 720))
    assert rec.focal_estimated
    assert rec.focal == pytest.approx(pose.focal, rel=1e-3)
    assert np.allclose(rec.center, pose.center, atol=0.5)


def test_board_line_passes_through_impact_point():
    pose = ring_camera(-45)
    H = homography_of(pose)
    tip = np.array([40.0, 80.0, 0.0])
    flight = tip + np.array([10.0, -5.0, 120.0])
    l_img = line_through(pose.project(tip), pose.project(flight))
    l_b = transform_line_to_board(H, l_img)
    assert abs(l_b[0] * 40 + l_b[1] * 80 + l_b[2]) < 1e-6


def test_two_camera_lines_intersect_at_tip():
    tip = np.array([-73.0, 22.0, 0.0])
    flight = tip + np.array([15.0, 8.0, 130.0])
    lines = []
    for ang in (-45, -135):
        pose = ring_camera(ang)
        H = homography_of(pose)
        lines.append(transform_line_to_board(H, line_through(pose.project(tip), pose.project(flight))))
    p = intersect(*lines)
    assert np.allclose(p, tip[:2], atol=1e-6)


def test_fuse_rejects_outlier_and_prefers_lines():
    truth = np.array([10.0, 50.0])
    l1 = np.array([1.0, 0.0, -10.0])                         # x = 10
    l2 = np.array([0.0, 1.0, -50.0])                         # y = 50
    o1 = BoardObservation("a", l1, truth + [0, 6], np.array([0.0, 1.0]))
    o2 = BoardObservation("b", l2, truth + [5, 0], np.array([1.0, 0.0]))
    res = fuse([o1, o2])
    assert np.allclose(res.point, truth, atol=0.5)
    assert res.method == "triangulation"
    bad = BoardObservation("c", np.array([1.0, 0.0, 60.0]), np.array([-60.0, 0.0]), np.array([1.0, 0.0]))
    res = fuse([o1, o2, bad])
    assert "c" in res.rejected
    assert np.allclose(res.point, truth, atol=0.5)


def test_calibration_from_clicked_points():
    pose = ring_camera(-45)
    pts = ground_truth_calibration(pose, ["D20|1", "D6|10", "D3|19", "D11|14", "Bull", "T13|6"])
    cal = CameraCalibration.from_points("a", (1280, 720), pts)
    assert cal.rms_px < 1e-3
    assert np.allclose(cal.pose.center, pose.center, atol=0.5)
    assert np.allclose(cal.image_to_board([pts[4]["x"], pts[4]["y"]]), [0, 0], atol=1e-3)
    d = CameraCalibration.from_dict(cal.to_dict())
    assert np.allclose(d.H, cal.H)
    assert cal.roi_mask().shape == (720, 1280)


def test_calibration_with_click_noise_still_reasonable():
    rng = np.random.default_rng(1)
    pose = ring_camera(-135)
    pts = ground_truth_calibration(pose, ["D20|1", "D6|10", "D3|19", "D11|14", "D15|2", "D9|12", "Bull"])
    for p in pts:
        p["x"] += rng.normal(0, 1.0)
        p["y"] += rng.normal(0, 1.0)
    cal = CameraCalibration.from_points("b", (1280, 720), pts)
    assert cal.rms_px < 3
    assert np.linalg.norm(cal.pose.center - pose.center) < 40


def test_calibration_errors():
    with pytest.raises(CalibrationError):
        CameraCalibration.from_points("a", (1280, 720), [{"name": "Bull", "x": 1, "y": 1}])
    with pytest.raises(CalibrationError):
        CameraCalibration.from_points("a", (1280, 720), [{"name": "Nope", "x": 1, "y": 1}] * 4)


def test_apply_h_roundtrip():
    pose = ring_camera(-45)
    H = homography_of(pose)
    pts = np.array([[0.0, 0.0], [100.0, -50.0], [-170.0, 20.0]])
    back = apply_h(np.linalg.inv(H), apply_h(H, pts))
    assert np.allclose(back, pts, atol=1e-6)
    assert math.isfinite(back[0, 0])
