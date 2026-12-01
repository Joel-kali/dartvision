"""Turn per-camera dart observations into one scored position on the board."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from .board import DEFAULT_SPEC, BoardSpec, Hit, distance_to_wire, score_point
from .calibration import CameraCalibration
from .detector import DartObservation
from .geometry import BoardObservation, apply_h, fuse, transform_line_to_board

# pixel-level error assumptions (converted to mm per camera and position)
TIP_SIGMA_PX = 3.0
LINE_SIGMA_PX = 1.2


@dataclass
class Located:
    x: float
    y: float
    hit: Hit
    confidence: float
    uncertainty_mm: float
    wire_distance_mm: float
    method: str
    cams_used: list[str]
    cams_rejected: list[str]
    per_cam: dict[str, dict] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "x": round(self.x, 2), "y": round(self.y, 2), "hit": self.hit.to_dict(),
            "confidence": round(self.confidence, 3), "uncertainty_mm": round(self.uncertainty_mm, 2),
            "wire_distance_mm": round(self.wire_distance_mm, 2), "method": self.method,
            "cams_used": self.cams_used, "cams_rejected": self.cams_rejected, "per_cam": self.per_cam,
        }


def board_observation(obs: DartObservation, calib: CameraCalibration,
                      image_size: tuple[int, int]) -> BoardObservation | None:
    H = calib.scaled_H(image_size)
    G = np.linalg.inv(H)
    tip_b = apply_h(G, obs.tip)
    if not np.all(np.isfinite(tip_b)):
        return None
    l_b = transform_line_to_board(H, np.array(obs.line))
    pose = calib.pose
    nadir = pose.nadir
    v = tip_b - nadir
    dist = float(np.linalg.norm(v))
    view_dir = v / dist if dist > 1e-6 else np.array([1.0, 0.0])
    height = max(abs(pose.height), 5.0)
    rng = math.hypot(dist, height)
    # px -> mm on the board at that range; scale for the actual (maybe reduced) resolution
    scale = image_size[0] / calib.image_size[0]
    mm_per_px = rng / (pose.focal * scale)
    q = max(obs.quality, 0.1)
    sigma_across = TIP_SIGMA_PX * mm_per_px / q
    sigma_along = sigma_across * max(rng / height, 1.0)
    sigma_line = LINE_SIGMA_PX * mm_per_px / q
    return BoardObservation(cam_id=obs.cam_id, line=l_b, tip=tip_b, view_dir=view_dir,
                            sigma_line=sigma_line, sigma_across=sigma_across, sigma_along=sigma_along)


def locate(observations: list[tuple[DartObservation, CameraCalibration, tuple[int, int]]],
           spec: BoardSpec = DEFAULT_SPEC) -> Located | None:
    board_obs = []
    per_cam: dict[str, dict] = {}
    for obs, calib, size in observations:
        bo = board_observation(obs, calib, size)
        if bo is None:
            continue
        board_obs.append(bo)
        per_cam[obs.cam_id] = {
            "tip_board": [round(float(v), 2) for v in bo.tip],
            "tip_hit": score_point(float(bo.tip[0]), float(bo.tip[1]), spec).label,
            "sigma_along_mm": round(bo.sigma_along, 2),
            "quality": round(obs.quality, 3),
        }
    if not board_obs:
        return None
    res = fuse(board_obs)
    if res is None:
        return None
    x, y = float(res.point[0]), float(res.point[1])
    hit = score_point(x, y, spec)
    wire = distance_to_wire(x, y, spec)
    sigma = max(res.uncertainty_mm, 0.3)
    # probability that the true point is on the same side of the nearest wire
    conf = 0.5 + 0.5 * math.erf(wire / (sigma * math.sqrt(2)))
    if len(res.used) < 2:
        conf *= 0.75
    if res.rejected:
        conf *= 0.8
    if math.hypot(x, y) > spec.double_outer + 40:
        conf *= 0.5   # far off the board: probably something else
    return Located(x=x, y=y, hit=hit, confidence=conf, uncertainty_mm=res.uncertainty_mm,
                   wire_distance_mm=wire, method=res.method, cams_used=res.used,
                   cams_rejected=res.rejected, per_cam=per_cam)
