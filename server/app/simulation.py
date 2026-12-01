"""Synthetic camera renderer: a dartboard on the wall, seen by virtual cameras, with 3D darts.

Used by the unit tests (ground truth for the whole detection pipeline) and by tools/fakecam.py
(develop and demo the system without any hardware).
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

import cv2
import numpy as np

from .board import DEFAULT_SPEC, SEGMENT_ORDER, BoardSpec, boundary_angle, calibration_points
from .geometry import CameraPose

TEX_SCALE = 3.0          # texture pixels per mm
TEX_HALF_MM = 240.0      # texture covers +-240 mm


# --------------------------------------------------------------------------- board texture

def _board_texture(spec: BoardSpec = DEFAULT_SPEC) -> np.ndarray:
    size = int(2 * TEX_HALF_MM * TEX_SCALE)
    img = np.full((size, size, 3), (25, 25, 25), np.uint8)
    c = size / 2

    def to_px(x, y):
        return int(round(c + x * TEX_SCALE)), int(round(c - y * TEX_SCALE))

    black, cream = (30, 30, 30), (190, 225, 235)
    red, green = (40, 40, 200), (60, 150, 40)
    rings = [
        (spec.double_outer, spec.double_inner, "double"),
        (spec.double_inner, spec.triple_outer, "single"),
        (spec.triple_outer, spec.triple_inner, "triple"),
        (spec.triple_inner, spec.bull_outer, "single"),
    ]
    for i in range(20):
        a1 = boundary_angle(i)              # clockwise wire after segment i
        a0 = a1 + 18.0                      # wire before segment i
        dark = i % 2 == 0                   # 20 is black
        for r_out, r_in, kind in rings:
            if kind == "single":
                col = black if dark else cream
            else:
                col = red if dark else green
            pts = []
            for a in np.linspace(a0, a1, 12):
                pts.append(to_px(r_out * math.cos(math.radians(a)), r_out * math.sin(math.radians(a))))
            for a in np.linspace(a1, a0, 12):
                pts.append(to_px(r_in * math.cos(math.radians(a)), r_in * math.sin(math.radians(a))))
            cv2.fillPoly(img, [np.array(pts, np.int32)], col, lineType=cv2.LINE_AA)
    cv2.circle(img, to_px(0, 0), int(spec.bull_outer * TEX_SCALE), green, -1, cv2.LINE_AA)
    cv2.circle(img, to_px(0, 0), int(spec.bull_inner * TEX_SCALE), red, -1, cv2.LINE_AA)

    wire = (175, 175, 175)
    for r in (spec.double_outer, spec.double_inner, spec.triple_outer, spec.triple_inner,
              spec.bull_outer, spec.bull_inner):
        cv2.circle(img, to_px(0, 0), int(r * TEX_SCALE), wire, 1, cv2.LINE_AA)
    for i in range(20):
        a = math.radians(boundary_angle(i))
        p0 = to_px(spec.bull_outer * math.cos(a), spec.bull_outer * math.sin(a))
        p1 = to_px(spec.double_outer * math.cos(a), spec.double_outer * math.sin(a))
        cv2.line(img, p0, p1, wire, 1, cv2.LINE_AA)
    for i, n in enumerate(SEGMENT_ORDER):
        a = math.radians(90 - 18 * i)
        x, y = to_px(197 * math.cos(a), 197 * math.sin(a))
        txt = str(n)
        (tw, th), _ = cv2.getTextSize(txt, cv2.FONT_HERSHEY_SIMPLEX, 1.6, 3)
        cv2.putText(img, txt, (x - tw // 2, y + th // 2), cv2.FONT_HERSHEY_SIMPLEX, 1.6, (235, 235, 235), 3, cv2.LINE_AA)
    # a little texture so the board is not perfectly flat in colour (like real sisal)
    rng = np.random.default_rng(7)
    noise = rng.normal(0, 6, img.shape[:2]).astype(np.float32)
    noise = cv2.GaussianBlur(noise, (0, 0), 1.2)
    return np.clip(img.astype(np.float32) + noise[..., None], 0, 255).astype(np.uint8)


_TEXTURE_CACHE: dict[BoardSpec, np.ndarray] = {}


def board_texture(spec: BoardSpec = DEFAULT_SPEC) -> np.ndarray:
    if spec not in _TEXTURE_CACHE:
        _TEXTURE_CACHE[spec] = _board_texture(spec)
    return _TEXTURE_CACHE[spec]


def mm_from_texture() -> np.ndarray:
    """Homography texture px -> board mm."""
    c = TEX_HALF_MM * TEX_SCALE
    return np.array([[1 / TEX_SCALE, 0, -c / TEX_SCALE], [0, -1 / TEX_SCALE, c / TEX_SCALE], [0, 0, 1]])


# --------------------------------------------------------------------------- cameras

def look_at_pose(position, target=(0.0, 0.0, 0.0), image_size=(1280, 720), hfov_deg=68.0,
                 up=(0.0, 0.0, 1.0)) -> CameraPose:
    w, h = image_size
    f = (w / 2) / math.tan(math.radians(hfov_deg / 2))
    K = np.array([[f, 0, w / 2], [0, f, h / 2], [0, 0, 1.0]])
    C = np.asarray(position, float)
    fwd = np.asarray(target, float) - C
    fwd /= np.linalg.norm(fwd)
    right = np.cross(fwd, np.asarray(up, float))
    right /= np.linalg.norm(right)
    down = np.cross(fwd, right)
    R = np.vstack([right, down, fwd])
    return CameraPose(K=K, R=R, t=-R @ C, focal_estimated=False)


def ring_camera(clock_angle_deg: float, radius_mm: float = 320.0, height_mm: float = 70.0,
                image_size=(1280, 720), hfov_deg=68.0, target_z: float = 20.0) -> CameraPose:
    """A camera mounted on a ring around the board, at polar angle `clock_angle_deg` (0 = right, -90 = bottom)."""
    a = math.radians(clock_angle_deg)
    pos = (radius_mm * math.cos(a), radius_mm * math.sin(a), height_mm)
    return look_at_pose(pos, (0.0, 0.0, target_z), image_size, hfov_deg)


def homography_of(pose: CameraPose) -> np.ndarray:
    """board mm (z=0) -> image px."""
    H = pose.K @ np.column_stack([pose.R[:, 0], pose.R[:, 1], pose.t])
    return H / H[2, 2]


# --------------------------------------------------------------------------- darts

@dataclass
class SimDart:
    x: float
    y: float
    tilt_deg: float = 8.0          # angle between dart axis and board normal
    tilt_dir_deg: float = 90.0     # direction (in board plane) the flight leans towards
    spin_deg: float = 0.0          # rotation of the flights around the axis
    flight_color: tuple[int, int, int] = (40, 40, 210)

    @property
    def axis(self) -> np.ndarray:
        t, d = math.radians(self.tilt_deg), math.radians(self.tilt_dir_deg)
        return np.array([math.sin(t) * math.cos(d), math.sin(t) * math.sin(d), math.cos(t)])

    @classmethod
    def random(cls, x: float, y: float, rng: random.Random | None = None) -> "SimDart":
        rng = rng or random.Random()
        colors = [(40, 40, 210), (200, 90, 30), (40, 170, 40), (30, 200, 220), (180, 40, 160)]
        return cls(x, y, tilt_deg=rng.uniform(2, 18), tilt_dir_deg=rng.uniform(0, 360),
                   spin_deg=rng.uniform(0, 90), flight_color=rng.choice(colors))


# (start mm, end mm, radius mm, BGR colour) along the axis, measured from the tip
_DART_PARTS = [
    (0.0, 26.0, 1.1, (165, 165, 170)),     # steel point
    (26.0, 72.0, 3.6, (95, 95, 100)),      # tungsten barrel
    (72.0, 104.0, 2.0, (25, 25, 25)),      # shaft
]
_FLIGHT = [(98.0, 2.5), (118.0, 16.0), (138.0, 16.0), (138.0, 2.0)]  # (axis pos, half width)


def _perp_basis(axis: np.ndarray, spin_deg: float) -> tuple[np.ndarray, np.ndarray]:
    ref = np.array([1.0, 0, 0]) if abs(axis[0]) < 0.9 else np.array([0, 1.0, 0])
    e1 = np.cross(axis, ref)
    e1 /= np.linalg.norm(e1)
    e2 = np.cross(axis, e1)
    s = math.radians(spin_deg)
    return math.cos(s) * e1 + math.sin(s) * e2, -math.sin(s) * e1 + math.cos(s) * e2


def _draw_dart(img: np.ndarray, pose: CameraPose, dart: SimDart, ss: int) -> None:
    P0 = np.array([dart.x, dart.y, 0.0])
    ax = dart.axis
    e1, e2 = _perp_basis(ax, dart.spin_deg)
    f = pose.focal

    def proj(X):
        p = pose.project(X)
        return None if p is None else p * ss

    # flights first when they are further away than the barrel (painter's algorithm, roughly)
    polys = []
    for e in (e1, e2):
        quad = []
        for s, hw in _FLIGHT:
            quad.append(P0 + ax * s + e * hw)
        for s, hw in reversed(_FLIGHT):
            quad.append(P0 + ax * s - e * hw)
        pts = [proj(q) for q in quad]
        if all(p is not None for p in pts):
            polys.append((np.mean([pose.depth(q) for q in quad]), np.array(pts), dart.flight_color))
    parts = []
    for s0, s1, r, col in _DART_PARTS:
        A, B = P0 + ax * s0, P0 + ax * s1
        pa, pb = proj(A), proj(B)
        if pa is None or pb is None:
            continue
        ra = max(f * r / pose.depth(A), 0.4) * ss
        rb = max(f * r / pose.depth(B), 0.4) * ss
        d = pb - pa
        n = np.linalg.norm(d)
        if n < 1e-6:
            continue
        nrm = np.array([-d[1], d[0]]) / n
        quad = np.array([pa + nrm * ra, pb + nrm * rb, pb - nrm * rb, pa - nrm * ra])
        parts.append(((pose.depth(A) + pose.depth(B)) / 2, quad, col, (pa, ra), (pb, rb)))
    items = [(d, "poly", q, c) for d, q, c in polys] + [(d, "part", (q, ea, eb), c) for d, q, c, ea, eb in parts]
    items.sort(key=lambda it: -it[0])
    for _, kind, geom, col in items:
        if kind == "poly":
            cv2.fillPoly(img, [np.round(geom).astype(np.int32)], col, cv2.LINE_AA)
        else:
            quad, (pa, ra), (pb, rb) = geom
            cv2.fillPoly(img, [np.round(quad).astype(np.int32)], col, cv2.LINE_AA)
            cv2.circle(img, tuple(np.round(pb).astype(int)), int(round(rb)), col, -1, cv2.LINE_AA)


def _draw_hand(img: np.ndarray, pose: CameraPose, center_xy, ss: int) -> None:
    """A crude hand/arm in front of the board (used to simulate pulling darts)."""
    cx, cy = center_xy
    skin = (120, 150, 200)
    # fist / palm as a few spheres, forearm as a fat cylinder towards the player
    blobs = [((cx, cy, 50.0), 45.0), ((cx + 25, cy + 30, 45.0), 30.0), ((cx - 20, cy - 40, 80.0), 40.0)]
    arm_pts = [(cx - 20 + k * 10, cy - 60 - k * 70, 90.0 + k * 45) for k in range(8)]
    blobs += [(p, 38.0) for p in arm_pts]
    blobs.sort(key=lambda b: -pose.depth(b[0]))
    for X, r in blobs:
        p = pose.project(X)
        if p is None:
            continue
        rad = pose.focal * r / pose.depth(X) * ss
        cv2.circle(img, tuple(np.round(p * ss).astype(int)), int(round(rad)), skin, -1, cv2.LINE_AA)


# --------------------------------------------------------------------------- rendering

_ROOM_CACHE: dict[tuple, tuple[np.ndarray | None, np.ndarray | None]] = {}


def _room_layer(pose: CameraPose, w: int, h: int, ss: int):
    key = (pose.R.tobytes(), pose.t.tobytes(), pose.K.tobytes(), w, h, ss)
    if key not in _ROOM_CACHE:
        Kinv = np.linalg.inv(pose.K)
        rays_z = (pose.R.T @ Kinv)[2]
        us = (np.arange(w * ss, dtype=np.float32) + 0.5) / ss
        vs = (np.arange(h * ss, dtype=np.float32) + 0.5) / ss
        dz = rays_z[0] * us[None, :] + rays_z[1] * vs[:, None] + rays_z[2]
        room = dz >= -1e-4
        if room.any():
            grad = (np.linspace(150, 110, h * ss)[:, None] * np.ones((1, w * ss))).astype(np.uint8)
            _ROOM_CACHE[key] = (room, np.stack([grad, grad + 5, grad + 10], -1))
        else:
            _ROOM_CACHE[key] = (None, None)
        if len(_ROOM_CACHE) > 16:
            _ROOM_CACHE.pop(next(iter(_ROOM_CACHE)))
    return _ROOM_CACHE[key]


@dataclass
class Scene:
    darts: list[SimDart] = field(default_factory=list)
    hand_at: tuple[float, float] | None = None
    brightness: float = 1.0


def render(pose: CameraPose, scene: Scene, image_size=(1280, 720), spec: BoardSpec = DEFAULT_SPEC,
           noise_sigma: float = 2.0, rng: np.random.Generator | None = None, supersample: int = 2) -> np.ndarray:
    w, h = image_size
    ss = supersample
    tex = board_texture(spec)
    H = homography_of(pose)
    S = np.diag([ss, ss, 1.0])
    M = S @ H @ mm_from_texture()
    big = cv2.warpPerspective(tex, M, (w * ss, h * ss), flags=cv2.INTER_LINEAR,
                              borderMode=cv2.BORDER_CONSTANT, borderValue=(70, 80, 85))

    # pixels whose viewing ray never reaches the wall show the room instead
    room, room_img = _room_layer(pose, w, h, ss)
    if room is not None:
        big[room] = room_img[room]

    darts = sorted(scene.darts, key=lambda d: -pose.depth([d.x, d.y, 60.0]))
    for d in darts:
        _draw_dart(big, pose, d, ss)
    if scene.hand_at is not None:
        _draw_hand(big, pose, scene.hand_at, ss)

    img = cv2.resize(big, (w, h), interpolation=cv2.INTER_AREA).astype(np.float32)
    img *= scene.brightness
    if noise_sigma > 0:
        rng = rng or np.random.default_rng()
        img += rng.normal(0, noise_sigma, img.shape).astype(np.float32)
    return np.clip(img, 0, 255).astype(np.uint8)


def ground_truth_calibration(pose: CameraPose, names: list[str] | None = None,
                             spec: BoardSpec = DEFAULT_SPEC) -> list[dict]:
    pts = calibration_points(spec)
    H = homography_of(pose)
    out = []
    for name in names or list(pts):
        x, y = pts[name]
        v = H @ np.array([x, y, 1.0])
        out.append({"name": name, "x": float(v[0] / v[2]), "y": float(v[1] / v[2])})
    return out


DEFAULT_SIM_CAMERAS = {
    "a": dict(clock_angle_deg=-45.0),
    "b": dict(clock_angle_deg=-135.0),
}
