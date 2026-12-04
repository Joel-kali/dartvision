"""Replay a DartVision test recording through the current detection and compare it with the truth.

    python tools/replay.py aufnahme.zip                     # recorded settings, report as text
    python tools/replay.py aufnahme.zip --defaults          # current default settings instead
    python tools/replay.py aufnahme.zip --set min_diff=18 --set noise_factor=5
    python tools/replay.py aufnahme.zip --basis --set min_diff=18   # replay vs. replay (like with like)
    python tools/replay.py aufnahme.zip --autocal           # redo the automatic calibration refinement
    python tools/replay.py aufnahme.zip --captures out/     # annotated images of every wrong event
    python tools/replay.py aufnahme.zip --json report.json  # full report incl. every event
    python tools/replay.py data/recordings/<id>             # a recording folder works too

Several recordings can be given; each gets its own report and a total at the end.
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))

from app.detector import DetectionParams  # noqa: E402
from app.replay import Recording, ReplayError, Tally, replay  # noqa: E402


def _value(text: str):
    low = text.lower()
    if low in ("true", "an", "on", "yes", "ja"):
        return True
    if low in ("false", "aus", "off", "no", "nein"):
        return False
    try:
        return int(text)
    except ValueError:
        return float(text)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("recordings", nargs="+", help="exported .zip file(s) or recording folder(s)")
    ap.add_argument("--defaults", action="store_true", help="current default detection settings")
    ap.add_argument("--set", action="append", default=[], metavar="NAME=WERT", help="change one setting")
    ap.add_argument("--autocal", action="store_true", help="redo the automatic calibration refinement")
    ap.add_argument("--track", action="store_true", help="allow drift tracking on takeouts")
    ap.add_argument("--basis", action="store_true",
                    help="compare with a replay using the recorded settings instead of the live results "
                         "(recommended when tuning: JPEG frames differ slightly from what the live run saw)")
    ap.add_argument("--event", action="append", default=[], metavar="ID", help="replay only these analyses")
    ap.add_argument("--captures", type=Path, help="folder for annotated images of wrong events")
    ap.add_argument("--json", type=Path, help="write the full report as JSON")
    ap.add_argument("-q", "--quiet", action="store_true", help="no event lists")
    a = ap.parse_args()

    known = set(DetectionParams().to_dict())
    overrides = {}
    for item in a.set:
        if "=" not in item:
            ap.error(f"--set erwartet NAME=WERT, nicht {item!r}")
        k, v = item.split("=", 1)
        if k not in known:
            ap.error(f"unbekannte Einstellung {k!r} (bekannt: {', '.join(sorted(known))})")
        overrides[k] = _value(v)

    reports = []
    total_rec, total_new = Tally(), Tally()
    for path in a.recordings:
        try:
            rec = Recording(path)
        except (ReplayError, OSError) as e:
            print(f"{path}: {e}", file=sys.stderr)
            return 2
        with rec:
            def progress(i, n):
                if sys.stderr.isatty():
                    print(f"\r  {i}/{n} Analysen", end="", file=sys.stderr, flush=True)

            captures = a.captures / rec.dir.name if a.captures and len(a.recordings) > 1 else a.captures
            only = set(a.event) or None
            baseline = replay(rec, only=only, progress=progress) if a.basis else None
            report = replay(rec, params=DetectionParams() if a.defaults else None, overrides=overrides or None,
                            autocal=a.autocal, tracking=a.track, only=only,
                            capture_dir=captures, progress=progress, baseline=baseline)
            if sys.stderr.isatty():
                print("\r" + " " * 30 + "\r", end="", file=sys.stderr)
        print(report.text(details=not a.quiet))
        print()
        reports.append(report)
        for src, dst in ((report.recorded, total_rec), (report.replay, total_new)):
            for f in ("correct", "wrong", "missed", "false_alarm", "unconfirmed"):
                setattr(dst, f, getattr(dst, f) + getattr(src, f))
            dst.errors_mm += src.errors_mm
    if len(reports) > 1:
        print("Gesamt")
        print(f"  Aufnahme   {total_rec.line()}")
        print(f"  Replay     {total_new.line()}")
    if a.json:
        data = [r.to_dict() for r in reports]
        a.json.write_text(json.dumps(data[0] if len(data) == 1 else data, ensure_ascii=False, indent=1),
                          encoding="utf-8")
        print(f"JSON: {a.json}")
    if a.captures:
        print(f"Bilder: {a.captures}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
