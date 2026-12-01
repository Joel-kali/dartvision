# DartVision

Automatic dart scoring with networked ESP32-S3 cameras and a Raspberry Pi 5 (Umbrel). No PC in the dart room:
the cameras only stream JPEG frames over WLAN, all image processing runs on the Pi.

**Aufbau & Inbetriebnahme (Deutsch): [docs/aufbau.md](docs/aufbau.md)**

```
[ESP32-S3 Cam A] ─┐  WLAN, MJPEG (:81/stream)
[ESP32-S3 Cam B] ─┴──► Pi 5 / Umbrel: Docker container "dartvision"
                         ├─ camera readers (auto reconnect)
                         ├─ detection engine: motion → still → diff → dart axis + tip
                         ├─ geometry: homography + camera pose per camera, triangulation of the impact point
                         ├─ game rules: X01, Cricket, practice (event sourced: undo/correction always consistent)
                         └─ FastAPI + WebSocket + SQLite + web app (phone/tablet)
```

## How detection works

1. Each camera looks flat across the board from below (≈ 90° apart). A calibration (≥ 4 clicked board points)
   gives the homography board → image; from it the camera pose and focal length are recovered.
2. When the board has been still for `settle_ms`, a few frames are averaged and compared with the previous still image.
   Pixels that changed **and** differ from the empty-board reference are "new"; those that now look like the empty
   board again were "removed" (pulled dart).
3. The new blob is checked for dart shape (length, slenderness, alignment with the image of the board normal) and a
   robust line is fitted. The camera pose tells which end is the tip.
4. Each camera's dart axis, projected onto the board plane, is a line through the impact point. All lines and tips are
   fused by weighted least squares (tips have large uncertainty along the viewing direction, lines are precise across it)
   with outlier rejection. The result gives the segment, an uncertainty in mm and a confidence (chance of being on the
   right side of the nearest wire).

In the synthetic test bench (rendered board, 3D darts, 2 cameras, 1.5 px calibration click noise) the median position
error is ≈ 0.5 mm and the segment is correct for 36/36 random throws. Real cameras will be worse (lighting, blur,
lens distortion); the app logs corrections, so you can see the real hit rate under *Statistik*.

## Repository layout

| Path | Content |
|---|---|
| `server/app/` | Python server (FastAPI). `board.py` scoring, `geometry.py` homography/pose/fusion, `detector.py` image analysis, `locate.py` per-camera → board position, `engine.py` state machine, `games/` rules, `simulation.py`/`simcam.py` virtual board + cameras |
| `server/web/` | Web app (plain ES modules, no build step) |
| `server/tests/` | pytest: scoring, geometry, full vision pipeline on rendered images, engine with live simulated cameras, games, API |
| `firmware/DartCam/` | ESP32-S3 camera firmware (Arduino, esp32 core 3.x) |
| `umbrel-store/` | Umbrel community app store (put its content into its own repository) |
| `tools/dev_server.py` | Run the server locally, demo mode by default |

## Development

```bash
cd server
python -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
python -m pytest -q
python ../tools/dev_server.py          # http://localhost:8000, simulated cameras
```

Demo mode (simulated cameras, "throw" buttons in the game view) can also be switched on in the app settings,
e.g. to try the app on Umbrel before the cameras arrive.

## Firmware HTTP API (port 80, stream on port 81)

| Endpoint | |
|---|---|
| `GET /stream` (port 81) | MJPEG stream, frame rate limited by `max_fps` |
| `GET /capture` | single JPEG |
| `GET /status` | device, sensor, WLAN, stream statistics |
| `GET /settings`, `POST /settings` | image settings as JSON (partial updates), stored in flash |
| `POST /lock` `{"lock": true}` | freeze exposure, gain and white balance (OV5640: register level) |
