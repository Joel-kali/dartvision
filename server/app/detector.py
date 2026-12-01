"""Image analysis: what changed between two still frames, and where is the new dart in it."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field

import cv2
import numpy as np

from .calibration import CameraCalibration
from .geometry import line_from_point_dir, z_direction_in_image


@dataclass
class DetectionParams:
    blur_sigma: float = 1.0            # pre-blur before differencing
    min_diff: int = 22                 # minimum per-pixel colour difference counted as change
    noise_factor: float = 6.0          # threshold = max(min_diff, noise_factor * median diff)
    min_dart_area: float = 0.00005     # fraction of image area
    max_dart_area: float = 0.03        # above this the change is a hand / person, not a dart
    min_dart_length: float = 0.035     # fraction of image diagonal
    min_elongation: float = 2.5        # length / width of the blob
    merge_distance: float = 0.012      # fraction of diagonal: blobs this close to the dart axis belong to it
    tip_percentile: float = 0.3        # % of blob pixels allowed beyond the reported tip
    min_axis_alignment: float = 0.5    # |cos| between blob axis and the image of the board normal
    motion_pixel_diff: int = 25        # low-res motion detection: per pixel threshold
    motion_fraction: float = 0.0015    # fraction of ROI pixels that must change to count as motion
    settle_ms: int = 450               # board must be still this long before analysing
    empty_fraction: float = 0.0015     # diff to empty board below this = board is empty

    @classmethod
    def from_dict(cls, d: dict | None) -> "DetectionParams":
        if not d:
            return cls()
        out = cls()
        for k, v in d.items():
            if k in cls.__dataclass_fields__:
                setattr(out, k, type(getattr(out, k))(v))
        return out

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ChangeMask:
    mask: np.ndarray            # uint8 0/255
    fraction: float             # changed pixels / ROI pixels
    threshold: float


@dataclass
class DartObservation:
    cam_id: str
    tip: tuple[float, float]              # image px
    direction: tuple[float, float]        # unit vector from tip towards the flight
    line: tuple[float, float, float]      # homogeneous image line of the dart axis
    length_px: float
    width_px: float
    area_px: int
    tip_side_method: str                  # 'pose' or 'width'
    quality: float                        # 0..1
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["tip"] = [round(v, 2) for v in self.tip]
        d["direction"] = [round(v, 4) for v in self.direction]
        d["line"] = [float(v) for v in self.line]
        return d


# --------------------------------------------------------------------------- helpers

def prepare(img: np.ndarray, sigma: float) -> np.ndarray:
    """Blurred float32 copy; colour images keep their channels (colour changes matter)."""
    f = img.astype(np.float32)
    if sigma > 0:
        f = cv2.GaussianBlur(f, (0, 0), sigma)
    return f


def average_frames(frames: list[np.ndarray]) -> np.ndarray:
    if len(frames) == 1:
        return frames[0]
    acc = np.zeros_like(frames[0], dtype=np.float32)
    for f in frames:
        acc += f
    return np.clip(acc / len(frames), 0, 255).astype(np.uint8)


def change_mask(before: np.ndarray, after: np.ndarray, roi: np.ndarray | None,
                params: DetectionParams) -> ChangeMask:
    a = prepare(before, params.blur_sigma)
    b = prepare(after, params.blur_sigma)
    diff = cv2.absdiff(a, b)
    if diff.ndim == 3:
        diff = diff.max(axis=2)
    roi_bool = roi > 0 if roi is not None else np.ones(diff.shape, bool)
    vals = diff[roi_bool]
    if vals.size == 0:
        return ChangeMask(np.zeros(diff.shape, np.uint8), 0.0, float(params.min_diff))
    noise = float(np.median(vals))
    thr = max(float(params.min_diff), params.noise_factor * noise)
    mask = ((diff > thr) & roi_bool).astype(np.uint8) * 255
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
    frac = float(np.count_nonzero(mask)) / float(max(np.count_nonzero(roi_bool), 1))
    return ChangeMask(mask, frac, thr)


def motion_score(prev_small: np.ndarray, cur_small: np.ndarray, roi_small: np.ndarray | None,
                 pixel_diff: int) -> float:
    """Fraction of ROI pixels that changed between two downscaled grey frames."""
    d = cv2.absdiff(prev_small, cur_small)
    m = d > pixel_diff
    if roi_small is not None:
        m &= roi_small > 0
        denom = max(int(np.count_nonzero(roi_small)), 1)
    else:
        denom = m.size
    return float(np.count_nonzero(m)) / denom


def _pca(points: np.ndarray) -> tuple[np.ndarray, np.ndarray, float, float]:
    c = points.mean(axis=0)
    cov = np.cov((points - c).T)
    evals, evecs = np.linalg.eigh(cov)
    d = evecs[:, 1]
    n = np.array([-d[1], d[0]])
    proj = (points - c) @ d
    perp = (points - c) @ n
    length = float(proj.max() - proj.min())
    width = float(4.0 * perp.std())  # ~full width of a uniformly filled bar
    return c, d, length, width


def _width_profile_tip_side(points: np.ndarray, c: np.ndarray, d: np.ndarray) -> float:
    """+1 if the narrow end is at +d, -1 if at -d (flights are wide, the steel point is thin)."""
    n = np.array([-d[1], d[0]])
    proj = (points - c) @ d
    perp = np.abs((points - c) @ n)
    lo, hi = proj.min(), proj.max()
    span = hi - lo
    if span <= 0:
        return 0.0
    near_lo = perp[proj < lo + 0.25 * span]
    near_hi = perp[proj > hi - 0.25 * span]
    if near_lo.size == 0 or near_hi.size == 0:
        return 0.0
    w_lo, w_hi = np.percentile(near_lo, 90), np.percentile(near_hi, 90)
    return 1.0 if w_hi < w_lo else -1.0


# --------------------------------------------------------------------------- dart finding

def find_dart(cm: ChangeMask, calib: CameraCalibration | None, params: DetectionParams,
              cam_id: str = "") -> DartObservation | None:
    """Locate one new dart in a change mask. Returns None if the change does not look like a dart."""
    mask = cm.mask
    h, w = mask.shape
    diag = math.hypot(w, h)
    area_img = w * h
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    if n <= 1:
        return None
    min_area = max(12, params.min_dart_area * area_img)
    comps = [i for i in range(1, n) if stats[i, cv2.CC_STAT_AREA] >= min_area * 0.25]
    if not comps:
        return None
    comps.sort(key=lambda i: -stats[i, cv2.CC_STAT_AREA])

    def pts_of(i):
        ys, xs = np.nonzero(labels == i)
        return np.column_stack([xs, ys]).astype(np.float64)

    main = pts_of(comps[0])
    if len(main) < 5:
        return None
    pts = main
    c, d, length, width = _pca(pts)
    merge_dist = params.merge_distance * diag
    notes: list[str] = []
    # merge fragments that lie on the same axis (thin black shafts often vanish against dark board)
    for i in comps[1:]:
        q = pts_of(i)
        nrm = np.array([-d[1], d[0]])
        perp = np.abs((q - c) @ nrm)
        along = (q - c) @ d
        proj_main = (pts - c) @ d
        gap = max(0.0, along.min() - proj_main.max(), proj_main.min() - along.max())
        if np.median(perp) < merge_dist + width / 2 and gap < max(0.6 * length, 40):
            pts = np.vstack([pts, q])
            c, d, length, width = _pca(pts)
            notes.append(f"merged fragment {len(q)} px")

    area = len(pts)
    if area > params.max_dart_area * area_img:
        return None
    if area < min_area:
        return None
    if length < params.min_dart_length * diag:
        return None
    elongation = length / max(width, 1.0)
    if elongation < params.min_elongation:
        return None

    # refine the axis with a robust line fit (less influenced by the flights)
    line = cv2.fitLine(pts.astype(np.float32), cv2.DIST_HUBER, 0, 0.01, 0.01).reshape(-1)
    d = np.array([line[0], line[1]], dtype=np.float64)
    d /= np.linalg.norm(d)
    c = np.array([line[2], line[3]], dtype=np.float64)

    # which end is the tip?
    proj = (pts - c) @ d
    lo, hi = float(proj.min()), float(proj.max())
    end_lo, end_hi = c + d * lo, c + d * hi
    tip_sign = 0.0
    method = "width"
    if calib is not None:
        # Hypothesis "tip at end_lo": lifting the tip out of the board (+z) must move it towards end_hi.
        # Only the true tip lies on the board plane, so its z-direction is the reliable one; the other
        # end usually maps behind the horizon (None) or gives a contradicting sign.
        scale = np.array(calib.image_size, float) / np.array([w, h], float)
        z_lo = z_direction_in_image(calib.pose, calib.H, end_lo * scale)
        z_hi = z_direction_in_image(calib.pose, calib.H, end_hi * scale)
        score_lo = float(np.dot(z_lo, d)) if z_lo is not None else -1.0
        score_hi = float(np.dot(z_hi, -d)) if z_hi is not None else -1.0
        best = max(score_lo, score_hi)
        alignment = max(abs(score_lo) if z_lo is not None else 0.0, abs(score_hi) if z_hi is not None else 0.0)
        if (z_lo is not None or z_hi is not None) and alignment < params.min_axis_alignment:
            # a dart sticks out of the board; this blob lies along the board surface (hand, cable, shadow)
            return None
        if best > 0.3 and abs(score_lo - score_hi) > 0.3:
            tip_sign = -1.0 if score_lo >= score_hi else 1.0
            method = "pose"
    width_sign = _width_profile_tip_side(pts, c, d)
    if method == "pose" and width_sign != 0 and width_sign != tip_sign:
        notes.append("Spitze: Pose und Breitenprofil uneinig")
    if tip_sign == 0.0:
        tip_sign = width_sign or -1.0

    # tip = the extreme of the blob at the tip side, robust to a few stray pixels
    if tip_sign < 0:
        t_tip = float(np.percentile(proj, params.tip_percentile))
    else:
        t_tip = float(np.percentile(proj, 100 - params.tip_percentile))
    # take the centre of the thin tip section rather than the pure axis (handles slight fit bias)
    nrm = np.array([-d[1], d[0]])
    near = pts[np.abs(proj - t_tip) < max(3.0, 0.03 * length)]
    offset = float(np.median((near - c) @ nrm)) if len(near) else 0.0
    tip = c + d * t_tip + nrm * offset
    direction = -d * tip_sign  # from tip towards the flight

    l_img = line_from_point_dir(tip, direction)
    quality = float(np.clip(min(elongation / 6.0, 1.0) * min(length / (0.12 * diag), 1.0), 0.05, 1.0))
    if method == "width":
        quality *= 0.7
    return DartObservation(cam_id=cam_id, tip=(float(tip[0]), float(tip[1])),
                           direction=(float(direction[0]), float(direction[1])),
                           line=tuple(float(v) for v in l_img), length_px=length, width_px=width,
                           area_px=int(area), tip_side_method=method, quality=quality, notes=notes)


def classify_change(cm: ChangeMask, image_shape, params: DetectionParams) -> str:
    """'none' (noise only), 'small' (up to dart size) or 'large' (person, lighting change, ...)."""
    h, w = image_shape[:2]
    n_px = int(np.count_nonzero(cm.mask))
    if n_px < max(12, params.min_dart_area * w * h * 0.5):
        return "none"
    if n_px > params.max_dart_area * w * h:
        return "large"
    return "small"


def split_new_and_removed(cm_baseline: ChangeMask, cm_empty: ChangeMask) -> tuple[ChangeMask, ChangeMask]:
    """Separate what appeared from what disappeared since the baseline.

    cm_baseline: baseline -> current, cm_empty: empty board -> current.
    Pixels that changed since the baseline *and* differ from the empty board show something new
    (a new dart). Pixels that changed but now look like the empty board again had something removed.
    """
    changed = cm_baseline.mask > 0
    differs_from_empty = cm_empty.mask > 0
    new = (changed & differs_from_empty).astype(np.uint8) * 255
    removed = (changed & ~differs_from_empty).astype(np.uint8) * 255
    new = cv2.morphologyEx(new, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    removed = cv2.morphologyEx(removed, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    total = max(int(np.count_nonzero(changed)), 1)
    return (ChangeMask(new, cm_baseline.fraction * np.count_nonzero(new) / total, cm_baseline.threshold),
            ChangeMask(removed, cm_baseline.fraction * np.count_nonzero(removed) / total, cm_baseline.threshold))


def annotate(img: np.ndarray, cm: ChangeMask | None, obs: DartObservation | None,
             calib: CameraCalibration | None, label: str = "") -> np.ndarray:
    """Debug image: changed pixels in magenta, fitted axis in yellow, tip as a cyan cross."""
    out = img.copy()
    if cm is not None:
        tint = out.copy()
        tint[cm.mask > 0] = (255, 0, 255)
        out = cv2.addWeighted(out, 0.6, tint, 0.4, 0)
    if calib is not None:
        H = calib.scaled_H((img.shape[1], img.shape[0]))
        for r in (6.35, 15.9, 99, 107, 162, 170):
            pts = []
            for k in range(73):
                a = 2 * math.pi * k / 72
                v = H @ np.array([r * math.cos(a), r * math.sin(a), 1.0])
                if v[2] > 0:
                    pts.append((v[0] / v[2], v[1] / v[2]))
            if len(pts) > 2:
                cv2.polylines(out, [np.round(np.array(pts)).astype(np.int32)], False, (0, 200, 0), 1, cv2.LINE_AA)
    if obs is not None:
        tip = np.array(obs.tip)
        dd = np.array(obs.direction)
        p1 = tip + dd * obs.length_px
        cv2.line(out, tuple(np.round(tip).astype(int)), tuple(np.round(p1).astype(int)), (0, 255, 255), 1, cv2.LINE_AA)
        x, y = np.round(tip).astype(int)
        cv2.drawMarker(out, (int(x), int(y)), (255, 255, 0), cv2.MARKER_CROSS, 18, 2)
    if label:
        cv2.putText(out, label, (10, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 0), 4, cv2.LINE_AA)
        cv2.putText(out, label, (10, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2, cv2.LINE_AA)
    return out
