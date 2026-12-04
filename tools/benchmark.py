"""Accuracy benchmark of the detection pipeline under realistic disturbances (synthetic scenes).

    python tools/benchmark.py                 # all conditions
    python tools/benchmark.py verzeichnung    # selected conditions
    python tools/benchmark.py --rounds 20 --no-autocal --no-tracking
"""

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))

from app.bench import CONDITIONS, run  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("conditions", nargs="*", help=f"one or more of: {', '.join(CONDITIONS)}")
    ap.add_argument("--rounds", type=int, default=12, help="3-dart rounds per condition")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--no-autocal", action="store_true", help="only the clicked calibration points")
    ap.add_argument("--no-tracking", action="store_true", help="no drift tracking of the calibration")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()
    names = a.conditions or list(CONDITIONS)
    for n in names:
        t0 = time.time()
        res = run(CONDITIONS[n], rounds=a.rounds, seed=a.seed, autocal=not a.no_autocal,
                  tracking=not a.no_tracking, verbose=a.verbose)
        print(f"{res.row()}   ({time.time() - t0:.0f} s)", flush=True)


if __name__ == "__main__":
    main()
