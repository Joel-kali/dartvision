"""Automatic calibration refinement on the board edges, lens distortion and drift tracking."""

import math

import numpy as np
import pytest

from app.autocal import calibrate_with_image, refine_calibration
from app.calibration import CameraCalibration
from app.geometry import apply_h, distort_points, undistort_points
from app.simulation import Scene, bumped, ground_truth_calibration, homography_of, render, ring_camera

SIZE = (1280, 720)
CAL_POINTS = ["D20|1", "D6|10", "D3|19", "D11|14", "D15|2", "D9|12", "Bull"]
GRID = np.array([[r * math.cos(t), r * math.sin(t)] for r in (20, 60, 100, 140, 170)
                 for t in np.linspace(0, 2 * np.pi, 16, endpoint=False)])


def clicked(pose, dist=None, noise=1.5, seed=1, cid="a"):
    pts = ground_truth_calibration(pose, CAL_POINTS, dist=dist)
    rng = np.random.default_rng(seed)
    for p in pts:
        p["x"] += rng.normal(0, noise)
        p["y"] += rng.normal(0, noise)
    return CameraCalibration.from_points(cid, SIZE, pts)


def board_error_mm(cal, pose, dist=None):
    """Error of image -> board for true image positions of a grid of board points (mm)."""
    truth = distort_points(apply_h(homography_of(pose), GRID), pose.K, dist)
    return np.linalg.norm(cal.image_to_board(truth) - GRID, axis=1)


def test_distortion_roundtrip():
    K = np.array([[900.0, 0, 640], [0, 900.0, 360], [0, 0, 1]])
    pts = np.array([[10.0, 20.0], [640, 360], [1270, 700], [300, 650]])
    d = distort_points(pts, K, (-0.3, 0.08))
    assert np.abs(undistort_points(d, K, (-0.3, 0.08)) - pts).max() < 1e-3
    assert np.allclose(distort_points(pts, K, (0.0, 0.0)), pts)


@pytest.mark.parametrize("cam_angle", [-45.0, -135.0])
def test_refine_removes_click_noise(cam_angle):
    pose = ring_camera(cam_angle)
    cal = clicked(pose, noise=2.0)
    img = render(pose, Scene(), SIZE, noise_sigma=3, jpeg_quality=75, blur_sigma=0.8)
    new, res = calibrate_with_image(cal, img)
    assert res.accepted, res.message
    before, after = board_error_mm(cal, pose), board_error_mm(new, pose)
    assert np.median(after) < 0.35
    assert np.median(after) < np.median(before)
    assert abs(new.dist[0]) < 0.06            # no lens distortion here: none invented


@pytest.mark.parametrize("cam_angle", [-45.0, -135.0])
def test_refine_estimates_lens_distortion(cam_angle):
    dist = (-0.3, 0.07)
    pose = ring_camera(cam_angle)
    cal = clicked(pose, dist=dist)
    img = render(pose, Scene(), SIZE, dist=dist, noise_sigma=3, jpeg_quality=75)
    assert np.median(board_error_mm(cal, pose, dist)) > 2.0     # a plain homography is far off
    new, res = calibrate_with_image(cal, img)
    assert res.accepted, res.message
    assert new.distorted and -0.4 < new.dist[0] < -0.2
    err = board_error_mm(new, pose, dist)
    assert np.median(err) < 0.3 and err.max() < 1.5
    assert abs(new.pose.focal / pose.focal - 1) < 0.03
    # the calibration with distortion survives serialisation
    again = CameraCalibration.from_dict(new.to_dict())
    assert np.allclose(again.board_to_image(GRID), new.board_to_image(GRID))


def test_refine_rejects_empty_image():
    pose = ring_camera(-45)
    cal = clicked(pose)
    res = refine_calibration(cal, np.full((720, 1280, 3), 90, np.uint8))
    assert not res.accepted


def test_tracking_follows_knocked_camera():
    pose = ring_camera(-45)
    cal, _ = calibrate_with_image(clicked(pose), render(pose, Scene(), SIZE))
    moved = bumped(pose, yaw_deg=0.6, pitch_deg=-0.4)
    img = render(moved, Scene(), SIZE)
    assert np.median(board_error_mm(cal, moved)) > 2.0
    res = refine_calibration(cal, img, estimate_distortion=False, max_shift_px=40.0, max_click_rms_px=80.0)
    assert res.accepted, res.message
    assert res.shift_px > 3.0
    assert np.median(board_error_mm(res.calibration, moved)) < 0.35
