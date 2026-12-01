"""The detection engine running live against simulated cameras."""

import asyncio

import pytest

from app.board import score_point
from app.calibration import CameraCalibration
from app.cameras import extract_jpegs
from app.detector import DetectionParams
from app.engine import DetectionEngine
from app.simcam import SimulatedCamera, SimWorld


async def wait_for(events, kind, timeout=8.0, start=0):
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while loop.time() < end:
        for ev in events[start:]:
            if ev["type"] == kind:
                return ev
        await asyncio.sleep(0.05)
    raise AssertionError(f"no '{kind}' event; got {[e['type'] for e in events[start:]]}")


@pytest.mark.asyncio
async def test_engine_round_with_takeout(tmp_path):
    world = SimWorld(seed=5)
    # cameras stream at a lower resolution than they were calibrated at
    cams = {cid: SimulatedCamera(world, cid, fps=12, output_size=(960, 540)) for cid in world.poses}
    cals = {cid: CameraCalibration.from_points(cid, world.size, world.calibration_points(cid)) for cid in cams}
    events = []

    async def on_event(ev):
        events.append(ev)

    engine = DetectionEngine(cams, cals, DetectionParams(settle_ms=300), on_event, capture_dir=tmp_path)
    for c in cams.values():
        c.start()
    engine.start()
    try:
        await wait_for(events, "reference")
        for k in range(3):
            n = len(events)
            dart = world.throw()
            ev = await wait_for(events, "dart", start=n)
            assert ev["located"]["hit"]["label"] == score_point(dart.x, dart.y).label or \
                ev["located"]["wire_distance_mm"] < 2.0
        assert engine.status.darts_on_board == 3
        n = len(events)
        await world.takeout()
        await wait_for(events, "takeout", start=n)
        assert engine.status.darts_on_board == 0
        assert not [e for e in events[n:] if e["type"] == "dart"]
        # captures were written
        assert list(tmp_path.glob("*_a.jpg"))
    finally:
        await engine.stop()
        for c in cams.values():
            await c.stop()


@pytest.mark.asyncio
async def test_hand_without_change_is_ignored():
    world = SimWorld(seed=1)
    cams = {cid: SimulatedCamera(world, cid, fps=12, output_size=(960, 540)) for cid in world.poses}
    cals = {cid: CameraCalibration.from_points(cid, world.size, world.calibration_points(cid)) for cid in cams}
    events = []

    async def on_event(ev):
        events.append(ev)

    engine = DetectionEngine(cams, cals, DetectionParams(settle_ms=300), on_event)
    for c in cams.values():
        c.start()
    engine.start()
    try:
        await wait_for(events, "reference")
        world.throw(0, 50)
        await wait_for(events, "dart")
        n = len(events)
        world.set_hand((50, 60))
        await asyncio.sleep(1.0)
        world.set_hand(None)
        await asyncio.sleep(1.2)
        kinds = [e["type"] for e in events[n:] if e["type"] != "engine"]
        assert "dart" not in kinds and "takeout" not in kinds
        assert engine.status.darts_on_board == 1
    finally:
        await engine.stop()
        for c in cams.values():
            await c.stop()


def test_extract_jpegs_from_multipart():
    jpg1 = b"\xff\xd8abc\xff\xd9"
    jpg2 = b"\xff\xd8defg\xff\xd9"
    buf = bytearray(b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + jpg1 + b"\r\n--frame\r\n\r\n" + jpg2[:4])
    assert extract_jpegs(buf) == [jpg1]
    buf.extend(jpg2[4:] + b"\r\n")
    assert extract_jpegs(buf) == [jpg2]
