"""A simulated world (board + darts + hand) with virtual cameras, as FrameSources or as JPEG streams."""

from __future__ import annotations

import asyncio
import math
import random
import time

import cv2
import numpy as np

from .cameras import Frame, FrameSource
from .geometry import CameraPose
from .simulation import DEFAULT_SIM_CAMERAS, Scene, SimDart, ground_truth_calibration, render, ring_camera


class SimWorld:
    def __init__(self, size=(1280, 720), cameras: dict[str, dict] | None = None, seed: int | None = None):
        self.size = size
        self.poses: dict[str, CameraPose] = {
            cid: ring_camera(image_size=size, **kw) for cid, kw in (cameras or DEFAULT_SIM_CAMERAS).items()}
        self.scene = Scene()
        self.version = 0
        self.rng = random.Random(seed)
        self.thrown: list[SimDart] = []

    def throw(self, x: float | None = None, y: float | None = None) -> SimDart:
        if x is None or y is None:
            r = 175 * math.sqrt(self.rng.random())
            a = self.rng.uniform(0, 2 * math.pi)
            x, y = r * math.cos(a), r * math.sin(a)
        d = SimDart.random(float(x), float(y), self.rng)
        self.scene.darts.append(d)
        self.thrown.append(d)
        self.version += 1
        return d

    def set_hand(self, at: tuple[float, float] | None) -> None:
        self.scene.hand_at = at
        self.version += 1

    def clear(self) -> None:
        self.scene.darts.clear()
        self.version += 1

    def remove_last(self) -> None:
        if self.scene.darts:
            self.scene.darts.pop()
            self.version += 1

    async def takeout(self, hand_time: float = 0.8) -> None:
        """Hand comes in, darts disappear, hand leaves."""
        self.set_hand((0.0, 30.0))
        await asyncio.sleep(hand_time / 2)
        self.clear()
        await asyncio.sleep(hand_time / 2)
        self.set_hand(None)

    def render(self, cid: str, rng: np.random.Generator | None = None) -> np.ndarray:
        return render(self.poses[cid], self.scene, self.size, rng=rng)

    def calibration_points(self, cid: str, names: list[str] | None = None) -> list[dict]:
        names = names or ["D20|1", "D6|10", "D3|19", "D11|14", "D15|2", "D9|12", "Bull"]
        return ground_truth_calibration(self.poses[cid], names)


class SimulatedCamera(FrameSource):
    """Renders frames only when the scene changed; re-publishes with fresh noise at `fps`."""

    def __init__(self, world: SimWorld, cid: str, fps: float = 10.0, output_size: tuple[int, int] | None = None):
        self.world = world
        self.id = cid
        self.fps = fps
        self.output_size = output_size
        self._latest: Frame | None = None
        self._seq = 0
        self._cond = asyncio.Condition()
        self._task: asyncio.Task | None = None
        self._cache_version = -1
        self._cache: np.ndarray | None = None
        self._rng = np.random.default_rng(hash(cid) % 1000)

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    def _frame(self) -> np.ndarray:
        if self.world.version != self._cache_version:
            self._cache_version = self.world.version
            img = render(self.world.poses[self.id], self.world.scene, self.world.size, noise_sigma=0)
            if self.output_size and self.output_size != self.world.size:
                img = cv2.resize(img, self.output_size, interpolation=cv2.INTER_AREA)
            self._cache = img
        noisy = self._cache.astype(np.float32) + self._rng.normal(0, 2.0, self._cache.shape).astype(np.float32)
        return np.clip(noisy, 0, 255).astype(np.uint8)

    async def _run(self) -> None:
        period = 1.0 / self.fps
        while True:
            t0 = time.monotonic()
            img = await asyncio.to_thread(self._frame)
            self._seq += 1
            async with self._cond:
                self._latest = Frame(self._seq, time.monotonic(), img, b"")
                self._cond.notify_all()
            await asyncio.sleep(max(0.0, period - (time.monotonic() - t0)))

    def latest(self) -> Frame | None:
        return self._latest

    async def next_frames(self, n: int, after_seq: int, timeout: float) -> list[Frame]:
        out: list[Frame] = []
        last = after_seq
        deadline = time.monotonic() + timeout
        while len(out) < n and time.monotonic() < deadline:
            async with self._cond:
                try:
                    await asyncio.wait_for(self._cond.wait_for(lambda: self._latest and self._latest.seq > last),
                                           deadline - time.monotonic())
                except asyncio.TimeoutError:
                    break
                out.append(self._latest)
                last = self._latest.seq
        return out

    @property
    def connected(self) -> bool:
        return self._latest is not None

    def status(self) -> dict:
        f = self._latest
        return {"id": self.id, "name": f"Simulation {self.id.upper()}", "connected": self.connected,
                "fps": self.fps, "simulated": True,
                "resolution": [int(f.image.shape[1]), int(f.image.shape[0])] if f else None}
