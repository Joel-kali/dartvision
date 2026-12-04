"""Replay a test recording through the current detection and compare with the truth.

Every analysis of the recording is replayed on its own ("open loop"): the engine gets exactly the images,
references, calibration and dart count it had at that moment, so one changed result does not change the
following ones. The result says, for the recorded run and for the replay, how many darts were right, wrong,
missed or false alarms, broken down by test condition, and which events got better or worse.

Used by tools/replay.py and the tests.
"""

from __future__ import annotations

import json
import shutil
import tempfile
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from .board import BoardSpec
from .calibration import CameraCalibration
from .detector import DetectionParams
from .recorder import FORMAT, load_events

DART_VERDICTS = ("correct", "wrong", "missed")
BAD = {"wrong", "missed", "false_alarm", "lost", "changed", "new"}

VERDICT_TEXT = {
    "correct": "richtig", "wrong": "falsches Feld", "missed": "nicht erkannt", "false_alarm": "Fehlalarm",
    "ok": "ok (kein Dart)", "unconfirmed": "unbestätigt", "same": "unverändert", "changed": "anderes Feld",
    "lost": "nicht mehr erkannt", "new": "neu erkannt (Fehlalarm?)", "skipped": "übersprungen",
}


class ReplayError(ValueError):
    pass


# =========================================================================== loading

class Recording:
    """A recording folder or exported ZIP file."""

    def __init__(self, path: Path | str):
        path = Path(path)
        self._tmp: Path | None = None
        if path.is_file() and zipfile.is_zipfile(path):
            self._tmp = Path(tempfile.mkdtemp(prefix="dv-replay-"))
            with zipfile.ZipFile(path) as z:
                for info in z.infolist():
                    target = (self._tmp / info.filename).resolve()
                    if not str(target).startswith(str(self._tmp.resolve())):
                        raise ReplayError(f"Unsicherer Pfad im ZIP: {info.filename}")
                z.extractall(self._tmp)
            found = sorted(self._tmp.rglob("manifest.json"))
            if not found:
                raise ReplayError("Keine manifest.json im ZIP")
            path = found[0].parent
        if not (path / "manifest.json").is_file():
            raise ReplayError(f"{path} ist keine DartVision-Aufnahme (manifest.json fehlt)")
        self.dir = path
        self.manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
        if self.manifest.get("format") != FORMAT:
            raise ReplayError("Unbekanntes Aufnahmeformat")
        self.events = load_events(path / "events.jsonl")
        self.spec = BoardSpec.from_dict(self.manifest.get("board_spec"))
        self._images: dict[str, np.ndarray | None] = {}
        self._calibs: dict[str, CameraCalibration] = {}

    def close(self) -> None:
        if self._tmp is not None:
            shutil.rmtree(self._tmp, ignore_errors=True)
            self._tmp = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    @property
    def name(self) -> str:
        return self.manifest.get("name") or self.dir.name

    def image(self, image_id: str) -> np.ndarray | None:
        if not image_id:
            return None
        if image_id not in self._images:
            img = None
            for ext in (".png", ".jpg"):
                p = self.dir / "frames" / f"{image_id}{ext}"
                if p.is_file():
                    img = cv2.imread(str(p), cv2.IMREAD_COLOR)
                    break
            if len(self._images) > 64:        # keep memory bounded on long recordings
                self._images.pop(next(iter(self._images)))
            self._images[image_id] = img
        return self._images[image_id]

    def calibration(self, ref: str | None) -> CameraCalibration | None:
        if not ref:
            return None
        if ref not in self._calibs:
            p = self.dir / "calibrations" / f"{ref}.json"
            if not p.is_file():
                return None
            self._calibs[ref] = CameraCalibration.from_dict(json.loads(p.read_text(encoding="utf-8")))
        return self._calibs[ref]

    def truth(self) -> tuple[dict[str, dict], dict[str, list[dict]]]:
        """Latest truth per analysis id, and the missed darts per analysis id (without retracted entries)."""
        retracted = {e["uid"] for e in self.events if e.get("type") == "retract" and e.get("uid")}
        truth: dict[str, dict] = {}
        missed: dict[str, list[dict]] = {}
        for e in self.events:
            if e.get("uid") in retracted:
                continue
            if e.get("type") == "truth" and e.get("event"):
                truth[e["event"]] = e
            elif e.get("type") == "missed" and e.get("event"):
                missed.setdefault(e["event"], []).append(e)
        return truth, missed


# =========================================================================== judging

def _point(e: dict) -> tuple[float, float] | None:
    return (e["x"], e["y"]) if "x" in e and "y" in e else None


def expectation(rec_kind: str, truth: dict | None, missed: list[dict]) -> tuple[str | None, tuple | None, int]:
    """What one analysis should have reported: (label, "-" for no dart or None if unknown; exact point if
    known; number of further darts that one analysis cannot report).

    A "missed" entry is attached to the latest analysis when the user pressed "not detected". If that
    analysis reported a dart itself, the missed dart came without an analysis of its own (no motion
    detected, or two darts within one analysis): it is counted as missed, but cannot be replayed."""
    if truth is not None:
        if not truth.get("dart", True):
            return "-", None, len(missed)
        return truth.get("label"), _point(truth), len(missed)
    if missed and rec_kind != "dart":
        return missed[0].get("label"), _point(missed[0]), len(missed) - 1
    return None, None, len(missed)


def judge(kind: str, located: dict | None, expected: str | None, point: tuple | None) -> tuple[str, float | None]:
    """Verdict of one analysis result against the expectation, plus the position error in mm (if known)."""
    is_dart = kind == "dart" and bool(located)
    if expected == "-":
        return ("false_alarm" if is_dart else "ok"), None
    if expected is None:
        return ("unconfirmed" if is_dart else "ok"), None
    if not is_dart:
        return "missed", None
    err = float(np.hypot(located["x"] - point[0], located["y"] - point[1])) if point is not None else None
    return ("correct" if located["hit"]["label"] == expected else "wrong"), err


def compare_unconfirmed(rec_kind: str, rec_loc: dict | None, new_kind: str, new_loc: dict | None) -> str:
    """No truth for this event: compare the replay with what the recorded run said."""
    rl = ((rec_loc or {}).get("hit") or {}).get("label") if rec_kind == "dart" else None
    nl = ((new_loc or {}).get("hit") or {}).get("label") if new_kind == "dart" else None
    if rl is None and nl is None:
        return "ok"
    if rl is None:
        return "new"
    if nl is None:
        return "lost"
    return "same" if rl == nl else "changed"


@dataclass
class EventResult:
    id: str
    ts: float
    condition: str
    truth: str | None              # expected label, "-" for "no dart", None if unknown
    rec_kind: str
    rec_label: str | None
    rec_verdict: str
    new_kind: str = ""
    new_label: str | None = None
    new_located: dict | None = None
    new_verdict: str = "skipped"
    rec_err_mm: float | None = None
    new_err_mm: float | None = None
    extra_missed: int = 0          # more darts than one analysis can report
    analysis_ms: float = 0.0
    skipped: str = ""
    cam_info: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return dict(self.__dict__)


@dataclass
class Tally:
    correct: int = 0
    wrong: int = 0
    missed: int = 0
    false_alarm: int = 0
    unconfirmed: int = 0
    errors_mm: list[float] = field(default_factory=list)

    def add(self, verdict: str, err: float | None, extra_missed: int = 0) -> None:
        if verdict in ("correct", "wrong", "missed", "false_alarm", "unconfirmed"):
            setattr(self, verdict, getattr(self, verdict) + 1)
        self.missed += extra_missed
        if err is not None:
            self.errors_mm.append(err)

    @property
    def darts(self) -> int:
        return self.correct + self.wrong + self.missed

    @property
    def accuracy(self) -> float | None:
        return self.correct / self.darts if self.darts else None

    def to_dict(self) -> dict:
        e = self.errors_mm
        return {"darts": self.darts, "correct": self.correct, "wrong": self.wrong, "missed": self.missed,
                "false_alarm": self.false_alarm, "unconfirmed": self.unconfirmed,
                "accuracy": round(self.accuracy, 4) if self.accuracy is not None else None,
                "median_mm": round(float(np.median(e)), 2) if e else None,
                "p90_mm": round(float(np.percentile(e, 90)), 2) if e else None}

    def line(self) -> str:
        acc = f"{self.accuracy * 100:5.1f} %" if self.accuracy is not None else "    – "
        mm = f"  Median {np.median(self.errors_mm):4.1f} mm" if self.errors_mm else ""
        return (f"{self.correct:>4}/{self.darts:<4} richtig {acc}  falsch {self.wrong:>3}  "
                f"verpasst {self.missed:>3}  Fehlalarm {self.false_alarm:>3}{mm}")


@dataclass
class ReplayReport:
    name: str
    app_version_recorded: str
    events: list[EventResult]
    recorded: Tally
    replay: Tally
    per_condition: dict[str, tuple[Tally, Tally]]
    kinds: dict[str, dict[str, int]]          # recorded kind -> replay kind -> count
    unconfirmed_cmp: dict[str, int]
    settings: dict
    seconds: float
    reference: str = "Aufnahme"               # what the "recorded" column is: the live run or a baseline replay

    @property
    def improved(self) -> list[EventResult]:
        return [e for e in self.events if _rank(e.new_verdict) < _rank(e.rec_verdict)]

    @property
    def worse(self) -> list[EventResult]:
        return [e for e in self.events if _rank(e.new_verdict) > _rank(e.rec_verdict)]

    def to_dict(self) -> dict:
        return {
            "name": self.name, "app_version_recorded": self.app_version_recorded, "settings": self.settings,
            "reference": self.reference,
            "recorded": self.recorded.to_dict(), "replay": self.replay.to_dict(),
            "per_condition": {c: {"recorded": a.to_dict(), "replay": b.to_dict()}
                              for c, (a, b) in self.per_condition.items()},
            "kinds": self.kinds, "unconfirmed": self.unconfirmed_cmp,
            "improved": [e.id for e in self.improved], "worse": [e.id for e in self.worse],
            "analysis_ms": _timing([e.analysis_ms for e in self.events if not e.skipped]),
            "events": [e.to_dict() for e in self.events], "seconds": round(self.seconds, 1),
        }

    def text(self, details: bool = True) -> str:
        out = [f"Aufnahme: {self.name}  (aufgenommen mit {self.app_version_recorded}, "
               f"{len(self.events)} Analysen, Replay {self.seconds:.0f} s)",
               f"Einstellungen: {', '.join(f'{k}={v}' for k, v in self.settings.items())}", "",
               f"  {self.reference:<10} {self.recorded.line()}",
               f"  {'Replay':<10} {self.replay.line()}"]
        if self.recorded.unconfirmed:
            u = self.unconfirmed_cmp
            out.append(f"  Unbestätigte Darts: {self.recorded.unconfirmed} – im Replay gleich {u.get('same', 0)}, "
                       f"anderes Feld {u.get('changed', 0)}, nicht mehr erkannt {u.get('lost', 0)}")
        if u_new := self.unconfirmed_cmp.get("new", 0):
            out.append(f"  Neu erkannte Darts ohne Wahrheit (wahrscheinlich Fehlalarme): {u_new}")
        t = _timing([e.analysis_ms for e in self.events if not e.skipped])
        if t:
            out.append(f"  Analysezeit Replay: Median {t['median']:.0f} ms, p90 {t['p90']:.0f} ms")
        skipped = sum(1 for e in self.events if e.skipped)
        if skipped:
            out.append(f"  Übersprungen (Bilder fehlen): {skipped}")
        if len(self.per_condition) > 1 or (self.per_condition and next(iter(self.per_condition)) != "–"):
            out += ["", f"Nach Bedingung ({self.reference} → Replay):"]
            for c, (a, b) in self.per_condition.items():
                out.append(f"  {c[:22]:<22} {_acc(a)} → {_acc(b)}   ({b.darts} Darts, Fehlalarme {a.false_alarm} → "
                           f"{b.false_alarm})")
        changed_kinds = {(a, b): n for a, row in self.kinds.items() for b, n in row.items() if a != b}
        if changed_kinds:
            out += ["", f"Geänderte Ergebnisse ({self.reference} → Replay):"]
            for (a, b), n in sorted(changed_kinds.items(), key=lambda x: -x[1]):
                out.append(f"  {a:>11} → {b:<11} {n}")
        if details:
            ref = "in der Aufnahme" if self.reference == "Aufnahme" else "im Basis-Replay"
            for title, items in ((f"Besser als {ref}", self.improved),
                                 (f"Schlechter als {ref}", self.worse),
                                 ("Weiterhin falsch", [e for e in self.events if e.new_verdict in BAD
                                                       and e.rec_verdict == e.new_verdict])):
                if items:
                    out += ["", f"{title} ({len(items)}):"]
                    for e in items[:40]:
                        out.append("  " + _event_line(e))
                    if len(items) > 40:
                        out.append(f"  … und {len(items) - 40} weitere")
        return "\n".join(out)


def _rank(v: str) -> int:
    return {"correct": 0, "ok": 0, "same": 0, "unconfirmed": 0, "skipped": 0,
            "changed": 2, "wrong": 2, "new": 2, "false_alarm": 2, "lost": 3, "missed": 3}.get(v, 1)


def _acc(t: Tally) -> str:
    return f"{t.accuracy * 100:5.1f} %" if t.accuracy is not None else "    – "


def _timing(ms: list[float]) -> dict | None:
    if not ms:
        return None
    return {"median": round(float(np.median(ms)), 1), "p90": round(float(np.percentile(ms, 90)), 1),
            "max": round(float(max(ms)), 1)}


def _event_line(e: EventResult) -> str:
    truth = "kein Dart" if e.truth == "-" else (e.truth or "?")
    err = f"  {e.new_err_mm:.1f} mm" if e.new_err_mm is not None else ""
    cond = f"  [{e.condition}]" if e.condition else ""
    return (f"{e.id}  Wahrheit {truth:<6} Aufnahme {e.rec_label or e.rec_kind:<11} "
            f"({VERDICT_TEXT.get(e.rec_verdict, e.rec_verdict)})  Replay {e.new_label or e.new_kind:<11} "
            f"({VERDICT_TEXT.get(e.new_verdict, e.new_verdict)}){err}{cond}")


# =========================================================================== replay

class _Still:
    connected = True

    def __init__(self, cid: str):
        self.id = cid


def _timeline(rec: Recording, kind: str, key: str, initial: dict | None) -> list[tuple[float, dict]]:
    out = [(0.0, initial or {})]
    for e in rec.events:
        if e.get("type") == kind:
            out.append((e.get("ts", 0.0), e.get(key) or {}))
    return out


def _at(timeline: list[tuple[float, dict]], ts: float) -> dict:
    value = timeline[0][1]
    for t, v in timeline:
        if t <= ts:
            value = v
    return value


def replay(rec: Recording, params: DetectionParams | None = None, overrides: dict | None = None,
           autocal: bool = False, tracking: bool = False, only: set[str] | None = None,
           capture_dir: Path | None = None, progress=None, baseline: ReplayReport | None = None) -> ReplayReport:
    """Replay all analyses of a recording.

    params      fixed detection settings (default: the settings that were active in the recording)
    overrides   single settings on top, e.g. {"min_diff": 18}
    autocal     run the automatic edge refinement again on each recorded calibration first
    tracking    allow the drift tracking on takeouts (changes no later event: every event is replayed
                with its own recorded calibration)
    only        replay just these analysis ids
    capture_dir write annotated images of the events that are wrong in the replay
    baseline    compare with this earlier replay instead of the live results of the recording (JPEG frames
                differ a little from what the live detection saw; replay against replay compares like with like)
    """
    from .engine import CamState, DetectionEngine

    t_start = time.time()
    truth, missed = rec.truth()
    timeline = _timeline(rec, "params", "params", rec.manifest.get("params"))
    specs = _timeline(rec, "board_spec", "spec", rec.manifest.get("board_spec"))
    analyses = [e for e in rec.events if e.get("type") == "analysis" and (only is None or e["id"] in only)]

    async def _noop(_ev):
        return None

    engine = DetectionEngine({}, {}, params or DetectionParams(), _noop, capture_dir=None, spec=rec.spec,
                             keep_captures=100000, save_raw=False)
    engine.tracking_enabled = tracking

    refined: dict[str, CameraCalibration] = {}

    def calib_for(ref: str, empty_img: np.ndarray | None) -> CameraCalibration | None:
        cal = rec.calibration(ref)
        if cal is None or not autocal:
            return cal
        if ref not in refined:
            refined[ref] = cal
            if empty_img is not None:
                from .autocal import calibrate_with_image

                new, res = calibrate_with_image(cal, empty_img, rec.spec)
                if res is not None and res.accepted:
                    refined[ref] = new
        return refined[ref]

    def params_at(ts: float) -> DetectionParams:
        base = params.to_dict() if params is not None else _at(timeline, ts)
        return DetectionParams.from_dict({**base, **(overrides or {})})

    def run_one(e: dict) -> tuple[object, str]:
        cams = e.get("cams") or {}
        stills, ids = {}, {}
        engine.calibrations, engine.cams, engine.sources = {}, {}, {}
        for cid, c in cams.items():
            img = rec.image(c.get("image", ""))
            base = rec.image(c.get("baseline", ""))
            empty = rec.image(c.get("empty", "")) if c.get("empty") else None
            if img is None or base is None:
                return None, "Bild fehlt"
            cal = calib_for(c.get("calib"), empty if empty is not None else base)
            if cal is None:
                return None, "Kalibrierung fehlt"
            st = CamState(baseline=base, empty_ref=empty, baseline_id=c.get("baseline", ""),
                          empty_id=c.get("empty", ""))
            engine.cams[cid] = st
            engine.sources[cid] = _Still(cid)
            engine.calibrations[cid] = cal
            stills[cid] = img
            ids[cid] = c["image"]
        if not stills:
            return None, "keine Kameras"
        engine.params = params_at(e.get("ts", 0.0))
        engine.spec = BoardSpec.from_dict(_at(specs, e.get("ts", 0.0)))
        engine.status.darts_on_board = int(e.get("darts_before", 0))
        engine._disturbance_streak = 0
        t0 = time.perf_counter()
        r = engine._analyse_sync(stills, ids)
        r.analysis_ms = (time.perf_counter() - t0) * 1000
        return r, ""

    results: list[EventResult] = []
    rec_t, new_t = Tally(), Tally()
    per_cond: dict[str, tuple[Tally, Tally]] = {}
    kinds: dict[str, dict[str, int]] = {}
    unconfirmed_cmp: dict[str, int] = {}
    base = {r.id: r for r in baseline.events if not r.skipped} if baseline is not None else None
    for i, e in enumerate(analyses):
        rec_kind = e.get("kind", "none")
        rec_loc = e.get("located") if rec_kind == "dart" else None
        if base is not None:
            if e["id"] not in base:
                continue
            rec_kind, rec_loc = base[e["id"]].new_kind, base[e["id"]].new_located
        expected, point, extra = expectation(rec_kind, truth.get(e["id"]), missed.get(e["id"], []))
        rv, rerr = judge(rec_kind, rec_loc, expected, point)
        res = EventResult(e["id"], e.get("ts", 0.0), e.get("condition", ""), expected, rec_kind,
                          (rec_loc or {}).get("hit", {}).get("label"), rv, rec_err_mm=rerr, extra_missed=extra)
        r, why = run_one(e)
        if r is None:
            res.skipped = why
        else:
            new_loc = r.located if r.kind == "dart" else None
            res.new_kind, res.new_label = r.kind, (new_loc or {}).get("hit", {}).get("label")
            res.new_located = new_loc
            res.analysis_ms, res.cam_info = r.analysis_ms, r.cam_info
            if expected is None:
                # no truth: only a comparison with the recorded run is possible
                res.new_verdict = compare_unconfirmed(rec_kind, rec_loc, r.kind, new_loc)
                if res.new_verdict != "ok":
                    unconfirmed_cmp[res.new_verdict] = unconfirmed_cmp.get(res.new_verdict, 0) + 1
            else:
                res.new_verdict, res.new_err_mm = judge(r.kind, new_loc, expected, point)
            kinds.setdefault(rec_kind, {})
            kinds[rec_kind][r.kind] = kinds[rec_kind].get(r.kind, 0) + 1
            rec_t.add(rv, rerr, extra)
            new_t.add(res.new_verdict, res.new_err_mm, extra)
            a, b = per_cond.setdefault(res.condition or "–", (Tally(), Tally()))
            a.add(rv, rerr, extra)
            b.add(res.new_verdict, res.new_err_mm, extra)
        results.append(res)
        if progress:
            progress(i + 1, len(analyses))

    if capture_dir is not None:
        _write_captures(engine, run_one, analyses, results, Path(capture_dir))

    settings = {"Parameter": "fest" if params is not None else "wie aufgenommen",
                "Auto-Feinjustierung": "neu" if autocal else "wie aufgenommen",
                "Nachführung": "an" if tracking else "aus"}
    if overrides:
        settings["Änderungen"] = json.dumps(overrides)
    return ReplayReport(rec.name, rec.manifest.get("app_version", "?"), results, rec_t, new_t, per_cond, kinds,
                        unconfirmed_cmp, settings, time.time() - t_start,
                        reference="Basis" if baseline is not None else "Aufnahme")


def _write_captures(engine, run_one, analyses: list[dict], results: list[EventResult], out: Path) -> None:
    """Annotated images (change mask, dart line, result) of every event that is wrong in the replay."""
    out.mkdir(parents=True, exist_ok=True)
    by_id = {e["id"]: e for e in analyses}
    engine.capture_dir = out
    try:
        for res in results:
            if res.skipped or res.new_verdict not in BAD:
                continue
            before = set(out.glob("*.jpg"))
            r, _ = run_one(by_id[res.id])
            if r is None:
                continue
            for p in set(out.glob("*.jpg")) - before:
                cid = p.stem.split("_", 1)[-1]
                p.rename(out / f"{res.id}_{res.new_verdict}_{cid}.jpg")
    finally:
        engine.capture_dir = None
