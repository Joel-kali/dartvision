"""Start the DartVision server locally (default: demo mode with simulated cameras).

    python tools/dev_server.py            # demo mode on http://localhost:8000
    python tools/dev_server.py --real     # use the cameras configured in the app
"""

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--real", action="store_true", help="real cameras instead of the simulation")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--data", default=str(ROOT / "data"))
    args = ap.parse_args()
    os.environ["DV_DATA_DIR"] = args.data
    os.environ["DV_SIMULATION"] = "0" if args.real else "1"
    sys.path.insert(0, str(ROOT / "server"))
    import uvicorn

    uvicorn.run("app.main:app", host="0.0.0.0", port=args.port, log_level="info")


if __name__ == "__main__":
    main()
