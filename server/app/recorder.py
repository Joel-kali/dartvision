"""Test recordings: everything the detection saw on a real board, plus the truth, for replay and tuning.

A recording is a folder (and exported as one ZIP file)::

    recordings/20261204-191500-abend-test/
        manifest.json          format, app version, board, detection settings, cameras, summary
        events.jsonl           one JSON object per line, append only (survives crashes and restarts)
        frames/<image>.jpg     the still images the detection analysed (each stored once)
        calibrations/<ref>.json  every calibration that was in use (deduplicated)

Event types in events.jsonl

    reference   empty board taken as reference        cams: {cid: {image, calib}}
    analysis    one analysis of the engine             kind, located, cams: {cid: {image, baseline, empty, calib}}
    truth       what really happened for an analysis   event, dart (bool), label, x, y, source
    missed      a dart the engine did not report       event, label, x, y
    retract     withdraw a truth / missed entry        uid
    late        analysis forced by the user ("dart not detected"); its frames show the missed dart   event
    condition   test condition from now on             text (e.g. "Tageslicht")
    note        free text
    params      detection settings changed             params
    board_spec  board dimensions changed               spec
    resume      server restarted during the recording
    stop        recording finished

With the referenced images, calibrations and settings every analysis can be replayed exactly
(`app/replay.py`, `tools/replay.py`).
"""

from __future__ import annotations

import hashlib
import json
import logging
import queue
import re
import shutil
import threading
import time
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from .calibration import CameraCalibration

log = logging.getLogger("dartvision.recorder")

FORMAT = "dartvision-recording"
FORMAT_VERSION = 1
MIN_FREE_BYTES = 400 * 1024 * 1024        # stop recording before the disk (SD card) runs full
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,80}$")
IMAGE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,120}$")
NEAR_WIRE_MM = 2.0

ZIP_README = """DartVision-Testaufnahme
=======================

Diese Datei enthält die Standbilder, die die DartVision-Erkennung bei einer Testaufnahme ausgewertet hat,
die verwendeten Kalibrierungen und Einstellungen sowie die bestätigten bzw. korrigierten Treffer.

Auswerten / nachspielen (im Repository):

    python tools/replay.py <diese-datei>.zip

Format: siehe server/app/recorder.py (format {version}).
"""


class RecordingError(ValueError):
    pass


def _slug(text: str) -> str:
    s = text.strip().lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        s = s.replace(a, b)
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s[:30].strip("-")


def _category(label: str | None) -> str | None:
    if not label:
        return None
    if label == "Miss":
        return "miss"
    if label == "Bull":
        return "bull"
    if label == "25":
        return "outer_bull"
    return {"S": "single", "D": "double", "T": "triple"}.get(label[0])


# =========================================================================== summary

def summarize(events: list[dict]) -> dict:
    """Statistics of a recording from its events (live and for stored recordings)."""
    analyses = [e for e in events if e.get("type") == "analysis"]
    truths: dict[str, dict] = {}
    missed: dict[str, dict] = {}
    retracted = {e["uid"] for e in events if e.get("type") == "retract" and e.get("uid")}
    for e in events:
        if e.get("uid") in retracted:
            continue
        if e.get("type") == "truth" and e.get("event"):
            truths[e["event"]] = e                        # the latest truth for an event wins
        elif e.get("type") == "missed" and e.get("uid"):
            missed[e["uid"]] = e
    kinds: dict[str, int] = {}
    correct = wrong = false_alarm = unconfirmed = 0
    missed_n = len(missed)
    coverage = {"single": 0, "double": 0, "triple": 0, "bull": 0, "outer_bull": 0, "miss": 0, "near_wire": 0}
    per_cond: dict[str, dict] = {}

    def cond_row(c):
        return per_cond.setdefault(c or "–", {"darts": 0, "correct": 0, "wrong": 0, "missed": 0, "false_alarm": 0})

    by_id = {a["id"]: a for a in analyses}
    for a in analyses:
        k = a.get("kind", "none")
        kinds[k] = kinds.get(k, 0) + 1
        t = truths.get(a["id"])
        if k == "dart":
            if t is None:
                unconfirmed += 1
                continue
            row = cond_row(a.get("condition"))
            if not t.get("dart", True):
                false_alarm += 1
                row["false_alarm"] += 1
                continue
            row["darts"] += 1
            detected = ((a.get("located") or {}).get("hit") or {}).get("label")
            if t.get("label") == detected:
                correct += 1
                row["correct"] += 1
            else:
                wrong += 1
                row["wrong"] += 1
            cat = _category(t.get("label"))
            if cat:
                coverage[cat] += 1
            if (a.get("located") or {}).get("wire_distance_mm", 99) < NEAR_WIRE_MM:
                coverage["near_wire"] += 1
        elif t is not None and t.get("dart", True) and t.get("label"):
            # the user said: there was a dart, the engine did not report it
            missed_n += 1
            row = cond_row(a.get("condition"))
            row["darts"] += 1
            row["missed"] += 1
            cat = _category(t.get("label"))
            if cat:
                coverage[cat] += 1
    for m in missed.values():
        cat = _category(m.get("label"))
        if cat:
            coverage[cat] += 1
        row = cond_row((by_id.get(m.get("event")) or {}).get("condition"))
        row["darts"] += 1
        row["missed"] += 1
    references = [e for e in events if e.get("type") == "reference"]
    manual_takeouts = sum(1 for e in references if e.get("reason") == "manual" and e.get("darts_before", 0) > 0)
    judged = correct + wrong + missed_n
    ts = [e.get("ts", 0) for e in events if e.get("ts")]
    return {
        "analyses": len(analyses), "kinds": kinds,
        "darts_detected": kinds.get("dart", 0),
        "confirmed": correct + wrong + false_alarm, "unconfirmed": unconfirmed,
        "correct": correct, "wrong": wrong, "missed": missed_n, "false_alarms": false_alarm,
        "darts_known": judged,
        "accuracy": round(correct / judged, 4) if judged else None,
        "takeouts": kinds.get("takeout", 0), "takeouts_manual": manual_takeouts,
        "references": len(references),
        "conditions": sorted({e.get("text", "") for e in events if e.get("type") == "condition" and e.get("text")}),
        "per_condition": per_cond,
        "coverage": coverage,
        "notes": sum(1 for e in events if e.get("type") == "note"),
        "late": sum(1 for e in events if e.get("type") == "late"),
        "duration_s": round(max(ts) - min(ts), 1) if len(ts) > 1 else 0.0,
    }


def load_events(path: Path) -> list[dict]:
    out = []
    if not path.exists():
        return out
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                log.warning("skipping broken line in %s", path)   # e.g. power loss while writing
    return out


def _json_default(o):
    if isinstance(o, (np.floating, np.integer)):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    raise TypeError(f"not serialisable: {type(o)}")


def _write_json_atomic(path: Path, data: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=_json_default), encoding="utf-8")
    tmp.replace(path)


# =========================================================================== one recording

@dataclass
class _Session:
    id: str
    dir: Path
    manifest: dict
    events: list[dict] = field(default_factory=list)
    images: set[str] = field(default_factory=set)            # image ids already stored (or queued)
    calib_refs: dict[str, str] = field(default_factory=dict)  # content hash -> ref
    calib_by_obj: dict[int, tuple[object, str]] = field(default_factory=dict)
    condition: str = ""
    size_bytes: int = 0
    params: dict = field(default_factory=dict)
    _summary: dict | None = None

    @property
    def image_ext(self) -> str:
        return ".png" if self.manifest.get("image_format") == "png" else ".jpg"

    def summary(self) -> dict:
        if self._summary is None:
            self._summary = summarize(self.events)
        return self._summary


class Recorder:
    """Writes test recordings. All public methods are called from the event loop; files are written by a
    background thread so that the detection never waits for the SD card."""

    def __init__(self, data_dir: Path, app_version: str, min_free_bytes: int = MIN_FREE_BYTES,
                 on_active_change: Callable[[str | None], None] | None = None):
        self.root = data_dir / "recordings"
        self.app_version = app_version
        self.min_free_bytes = min_free_bytes
        self.on_active_change = on_active_change      # e.g. remember the active recording across restarts
        self.active: _Session | None = None
        self.message = ""                     # e.g. why a recording was stopped automatically
        self._q: queue.Queue = queue.Queue()
        self._lock = threading.Lock()
        self._worker = threading.Thread(target=self._run, name="recorder", daemon=True)
        self._worker.start()
        for p in self.root.glob(".export-*.zip") if self.root.exists() else []:
            p.unlink(missing_ok=True)          # left over from an interrupted export

    # ------------------------------------------------------------------ lifecycle
    def start(self, name: str, notes: str = "", image_format: str = "jpg", context: dict | None = None,
              initial_images: dict[str, np.ndarray] | None = None) -> dict:
        if self.active is not None:
            raise RecordingError("Es läuft bereits eine Aufnahme")
        if image_format not in ("jpg", "png"):
            raise RecordingError("Bildformat muss jpg oder png sein")
        self.root.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(self.root).free
        if free < self.min_free_bytes:
            raise RecordingError(f"Zu wenig Speicherplatz ({free / 1e6:.0f} MB frei)")
        name = (name or "").strip()[:80] or time.strftime("Test %d.%m.%Y %H:%M")
        rid = time.strftime("%Y%m%d-%H%M%S")
        slug = _slug(name)
        if slug:
            rid += "-" + slug
        d = self.root / rid
        (d / "frames").mkdir(parents=True)
        (d / "calibrations").mkdir()
        ctx = context or {}
        manifest = {
            "format": FORMAT, "format_version": FORMAT_VERSION, "id": rid, "name": name,
            "notes": (notes or "").strip()[:2000], "created": time.time(), "stopped": None,
            "app_version": self.app_version, "image_format": image_format,
            "board_spec": ctx.get("board_spec"), "params": ctx.get("params") or {},
            "cameras": ctx.get("cameras") or [], "simulation": bool(ctx.get("simulation")),
            "summary": None,
        }
        _write_json_atomic(d / "manifest.json", manifest)
        self.active = _Session(rid, d, manifest, params=dict(manifest["params"]))
        self.message = ""
        self._active_changed()
        if initial_images:
            # the engine's current baseline / empty-board images: the first analyses refer to them
            for img_id, img in initial_images.items():
                self._queue_image(self.active, img_id, img)
        log.info("recording %s started", rid)
        return self.status()

    def stop(self, reason: str = "") -> str:
        """Finish the active recording; returns its id. The files are complete after flush()."""
        s = self.active
        if s is None:
            raise RecordingError("Keine Aufnahme aktiv")
        self._append(s, {"type": "stop", "reason": reason})
        self.active = None
        self._q.put(("finish", s))
        self._active_changed()
        log.info("recording %s stopped (%s)", s.id, reason or "user")
        return s.id

    def _active_changed(self) -> None:
        if self.on_active_change is not None:
            try:
                self.on_active_change(self.active.id if self.active else None)
            except Exception:
                log.exception("on_active_change failed")

    def resume(self, rid: str) -> bool:
        """Continue a recording that was active when the server stopped."""
        if self.active is not None or not ID_RE.match(rid or ""):
            return False
        d = self.root / rid
        try:
            manifest = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return False
        if manifest.get("stopped"):
            return False
        s = _Session(rid, d, manifest, events=load_events(d / "events.jsonl"))
        s.images = {p.stem for p in (d / "frames").glob("*") if p.is_file()}
        for p in (d / "calibrations").glob("*.json"):
            s.calib_refs[p.stem.rsplit("-", 1)[-1]] = p.stem
        s.size_bytes = sum(p.stat().st_size for p in d.rglob("*") if p.is_file())
        s.params = dict(manifest.get("params") or {})
        for e in s.events:
            if e.get("type") == "condition":
                s.condition = e.get("text", "")
            elif e.get("type") == "params":
                s.params = dict(e.get("params") or {})
        self.active = s
        self._append(s, {"type": "resume"})
        log.info("recording %s resumed", rid)
        return True

    def flush(self, timeout: float = 30.0) -> None:
        """Wait until everything queued so far is on disk."""
        done = threading.Event()
        self._q.put(("barrier", done))
        done.wait(timeout)

    def close(self) -> None:
        self.flush()

    # ------------------------------------------------------------------ input from the engine
    def on_engine(self, ev: dict) -> None:
        s = self.active
        if s is None:
            return
        if not self._space_ok():
            self.message = "Aufnahme automatisch beendet: zu wenig Speicherplatz"
            self.stop("disk_full")
            return
        if ev["type"] == "reference":
            cams = {}
            for cid, img in ev["stills"].items():
                img_id = ev["ids"][cid]
                self._queue_image(s, img_id, img)
                cams[cid] = {"image": img_id, "calib": self._calib_ref(s, cid, ev["calibrations"].get(cid)),
                             "size": [int(img.shape[1]), int(img.shape[0])]}
            self._append(s, {"type": "reference", "id": ev["id"], "reason": ev.get("reason", ""),
                             "darts_before": ev.get("darts_before", 0), "cams": cams,
                             "tracking": _strip_tracking(ev.get("tracking")), "condition": s.condition})
        elif ev["type"] == "analysis":
            rec = ev["record"]
            cams = {}
            for cid, img in ev["stills"].items():
                inp = rec.inputs.get(cid, {})
                img_id = inp.get("image") or f"{rec.id}_{cid}"
                self._queue_image(s, img_id, img)
                cams[cid] = {"image": img_id, "baseline": inp.get("baseline", ""), "empty": inp.get("empty", ""),
                             "calib": self._calib_ref(s, cid, rec.calibrations.get(cid)),
                             "size": [int(img.shape[1]), int(img.shape[0])]}
            self._append(s, {"type": "analysis", "id": rec.id, "ts": rec.ts, "kind": rec.kind,
                             "darts_before": rec.darts_before, "analysis_ms": round(rec.analysis_ms, 1),
                             "located": rec.located, "observations": rec.observations, "cam_info": rec.cam_info,
                             "tracking": _strip_tracking(rec.tracking), "cams": cams, "condition": s.condition})

    def on_params(self, params: dict) -> None:
        s = self.active
        if s is not None and params != s.params:
            s.params = dict(params)
            self._append(s, {"type": "params", "params": params})

    def on_board_spec(self, spec: dict) -> None:
        s = self.active
        if s is not None:
            self._append(s, {"type": "board_spec", "spec": spec})

    # ------------------------------------------------------------------ input from the user
    def _analysis(self, s: _Session, event_id: str) -> dict:
        for e in reversed(s.events):
            if e.get("type") == "analysis" and e.get("id") == event_id:
                return e
        raise RecordingError("Analyse nicht in dieser Aufnahme")

    def add_truth(self, event_id: str, dart: bool = True, label: str | None = None, x: float | None = None,
                  y: float | None = None, source: str = "user") -> dict:
        s = self._require()
        a = self._analysis(s, event_id)
        if dart and not label:
            if a.get("kind") != "dart":
                raise RecordingError("Treffer angeben")
            label = a["located"]["hit"]["label"]
        e = {"type": "truth", "uid": uuid.uuid4().hex[:10], "event": event_id, "dart": bool(dart),
             "label": label if dart else None, "source": source}
        if dart and x is not None and y is not None:
            e["x"], e["y"] = round(float(x), 2), round(float(y), 2)
        self._append(s, e)
        return e

    def add_missed(self, label: str, x: float | None = None, y: float | None = None,
                   event_id: str | None = None, source: str = "user") -> dict:
        """A dart that is in the board but was not reported. Attached to the latest analysis."""
        s = self._require()
        if event_id is None:
            last = next((e for e in reversed(s.events) if e.get("type") == "analysis"), None)
            if last is None:
                raise RecordingError("Noch keine Analyse in dieser Aufnahme – erst werfen")
            event_id = last["id"]
        else:
            self._analysis(s, event_id)
        e = {"type": "missed", "uid": uuid.uuid4().hex[:10], "event": event_id, "label": label, "source": source}
        if x is not None and y is not None:
            e["x"], e["y"] = round(float(x), 2), round(float(y), 2)
        self._append(s, e)
        return e

    def retract(self, uid: str) -> None:
        s = self._require()
        if not any(e.get("uid") == uid for e in s.events):
            raise RecordingError("Eintrag nicht gefunden")
        self._append(s, {"type": "retract", "uid": uid})

    def set_condition(self, text: str) -> None:
        s = self._require()
        s.condition = (text or "").strip()[:60]
        self._append(s, {"type": "condition", "text": s.condition})

    def add_note(self, text: str) -> None:
        s = self._require()
        text = (text or "").strip()[:2000]
        if not text:
            raise RecordingError("Notiz ist leer")
        self._append(s, {"type": "note", "text": text})

    def game_truth(self, detection_id: str | None, label: str) -> bool:
        """Input in the game view while recording: a corrected detection, or a dart typed in by hand
        (= the detection missed it)."""
        s = self.active
        if s is None:
            return False
        try:
            if detection_id:
                if not any(e.get("type") == "analysis" and e.get("id") == detection_id for e in s.events):
                    return False
                self.add_truth(detection_id, True, label, source="game")
            else:
                self.add_missed(label, source="game")
        except RecordingError:
            return False
        return True

    # ------------------------------------------------------------------ queries
    def status(self) -> dict | None:
        s = self.active
        if s is None:
            return {"active": False, "message": self.message} if self.message else None
        return {"active": True, "id": s.id, "name": s.manifest["name"], "started": s.manifest["created"],
                "condition": s.condition, "size_bytes": s.size_bytes, "image_format": s.manifest["image_format"],
                "summary": s.summary(), "message": self.message}

    def _dir(self, rid: str) -> Path:
        if not ID_RE.match(rid or ""):
            raise RecordingError("Ungültige Aufnahme")
        d = self.root / rid
        if not (d / "manifest.json").exists():
            raise FileNotFoundError(rid)
        return d

    def _manifest(self, d: Path) -> dict:
        return json.loads((d / "manifest.json").read_text(encoding="utf-8"))

    def list(self) -> list[dict]:
        out = []
        if not self.root.exists():
            return out
        for d in sorted((p for p in self.root.iterdir() if p.is_dir()), reverse=True):
            try:
                m = self._manifest(d)
            except (OSError, json.JSONDecodeError):
                continue
            active = self.active is not None and self.active.id == d.name
            summary = self.active.summary() if active else (m.get("summary") or summarize(load_events(d / "events.jsonl")))
            size = self.active.size_bytes if active else m.get("size_bytes") or _dir_size(d)
            out.append({"id": d.name, "name": m.get("name"), "created": m.get("created"), "stopped": m.get("stopped"),
                        "active": active, "app_version": m.get("app_version"), "simulation": m.get("simulation"),
                        "size_bytes": size, "summary": summary})
        return out

    def detail(self, rid: str) -> dict:
        d = self._dir(rid)
        m = self._manifest(d)
        active = self.active is not None and self.active.id == rid
        events = self.active.events if active else load_events(d / "events.jsonl")
        return {**m, "active": active, "summary": summarize(events),
                "size_bytes": self.active.size_bytes if active else _dir_size(d)}

    def _events_of(self, rid: str) -> tuple[Path, list[dict]]:
        d = self._dir(rid)
        if self.active is not None and self.active.id == rid:
            with self._lock:
                return d, list(self.active.events)
        return d, load_events(d / "events.jsonl")

    @staticmethod
    def _answers(events: list[dict]) -> tuple[dict, dict, set]:
        retracted = {e["uid"] for e in events if e.get("type") == "retract"}
        truth: dict[str, dict] = {}
        missed: dict[str, list] = {}
        for e in events:
            if e.get("uid") in retracted:
                continue
            if e.get("type") == "truth":
                truth[e["event"]] = e
            elif e.get("type") == "missed":
                missed.setdefault(e["event"], []).append(e)
        late = {e["event"] for e in events if e.get("type") == "late"}
        return truth, missed, late

    @staticmethod
    def _item(e: dict, truth: dict, missed: dict, late: set) -> dict:
        loc = e.get("located") or {}
        return {"type": "analysis", "id": e["id"], "ts": e.get("ts"), "kind": e.get("kind"),
                "label": (loc.get("hit") or {}).get("label"), "confidence": loc.get("confidence"),
                "x": loc.get("x"), "y": loc.get("y"), "wire_distance_mm": loc.get("wire_distance_mm"),
                "uncertainty_mm": loc.get("uncertainty_mm"), "condition": e.get("condition", ""),
                "cams": {cid: c["image"] for cid, c in (e.get("cams") or {}).items()},
                "truth": truth.get(e["id"]), "missed": missed.get(e["id"], []), "late": e["id"] in late}

    def events(self, rid: str, limit: int = 100) -> list[dict]:
        """Analyses (without the uneventful ones), newest first, with their truth and missed darts."""
        _, events = self._events_of(rid)
        truth, missed, late = self._answers(events)
        out = []
        for e in reversed(events):
            if e.get("type") == "reference":
                out.append({"type": "reference", "id": e["id"], "ts": e.get("ts"), "reason": e.get("reason"),
                            "darts_before": e.get("darts_before", 0), "condition": e.get("condition", "")})
            elif e.get("type") == "analysis" and (e.get("kind") != "none" or e["id"] in truth or e["id"] in missed
                                                  or e["id"] in late):
                out.append(self._item(e, truth, missed, late))
            elif e.get("type") in ("condition", "note"):
                out.append({"type": e["type"], "ts": e.get("ts"), "text": e.get("text", "")})
            if len(out) >= limit:
                break
        return out

    def event_summary(self, event_id: str, rid: str | None = None) -> dict:
        rid = rid or self._require().id
        _, events = self._events_of(rid)
        truth, missed, late = self._answers(events)
        for e in reversed(events):
            if e.get("type") == "analysis" and e.get("id") == event_id:
                return self._item(e, truth, missed, late)
        raise RecordingError("Analyse nicht in dieser Aufnahme")

    def mark_late(self, event_id: str) -> None:
        """This analysis was forced by the user because a dart had not been detected."""
        s = self._require()
        self._analysis(s, event_id)
        self._append(s, {"type": "late", "event": event_id})

    def _calibration(self, d: Path, ref: str) -> CameraCalibration:
        s = self.active
        if s is not None and s.dir == d:
            for calib, r in s.calib_by_obj.values():
                if r == ref:
                    return calib
        p = d / "calibrations" / f"{ref}.json"
        if not ref or not ID_RE.match(ref) or not p.is_file():
            raise RecordingError("Kalibrierung nicht gefunden")
        return CameraCalibration.from_dict(json.loads(p.read_text(encoding="utf-8")))

    def event_detail(self, rid: str, event_id: str) -> dict:
        """One analysis with, per camera, the image and where the detected / true point lies in it."""
        d, events = self._events_of(rid)
        item = self.event_summary(event_id, rid)
        e = next(x for x in reversed(events) if x.get("type") == "analysis" and x.get("id") == event_id)
        points = {"detected": (item["x"], item["y"]) if item["x"] is not None and item["kind"] == "dart" else None}
        t = item["truth"] or (item["missed"][0] if item["missed"] else None)
        points["truth"] = (t["x"], t["y"]) if t and "x" in t else None
        cams = {}
        for cid, c in (e.get("cams") or {}).items():
            size = tuple(c.get("size") or ())
            info = {"image": c["image"], "size": list(size) if size else None, "points": {}}
            try:
                calib = self._calibration(d, c.get("calib"))
                size = size or tuple(calib.image_size)
                info["size"] = list(size)
                for k, pt in points.items():
                    if pt is not None:
                        px = calib.board_to_image(np.array([pt], float), size)[0]
                        info["points"][k] = [round(float(px[0]), 1), round(float(px[1]), 1)]
            except RecordingError:
                pass
            cams[cid] = info
        return {**item, "camera": cams}

    def locate(self, rid: str, event_id: str, cam: str, px: float, py: float, spec) -> dict:
        """A point marked in a camera image of an analysis (the dart tip, which lies on the board) in board mm."""
        from .board import score_point

        d, events = self._events_of(rid)
        e = next((x for x in reversed(events) if x.get("type") == "analysis" and x.get("id") == event_id), None)
        if e is None or cam not in (e.get("cams") or {}):
            raise RecordingError("Analyse oder Kamera nicht gefunden")
        c = e["cams"][cam]
        calib = self._calibration(d, c.get("calib"))
        size = tuple(c.get("size") or calib.image_size)
        x, y = calib.image_to_board(np.array([[px, py]], float), size)[0]
        hit = score_point(float(x), float(y), spec)
        return {"x": round(float(x), 2), "y": round(float(y), 2), "label": hit.label,
                "r": round(float(np.hypot(x, y)), 1)}

    def image_path(self, rid: str, image: str) -> Path:
        d = self._dir(rid)
        if not IMAGE_RE.match(image or "") or ".." in image:
            raise RecordingError("Ungültiges Bild")
        for ext in (".jpg", ".png"):
            p = d / "frames" / f"{image}{ext}"
            if p.is_file():
                return p
        raise FileNotFoundError(image)

    def delete(self, rid: str) -> None:
        d = self._dir(rid)
        if self.active is not None and self.active.id == rid:
            raise RecordingError("Laufende Aufnahme erst beenden")
        shutil.rmtree(d)

    def export(self, rid: str) -> Path:
        """Write the recording into one ZIP file (images stored, text compressed). Caller deletes the file."""
        d = self._dir(rid)
        if self.active is not None and self.active.id == rid:
            self.flush()
        out = self.root / f".export-{rid}-{uuid.uuid4().hex[:6]}.zip"
        with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            z.writestr(f"{rid}/LIESMICH.txt", ZIP_README.format(version=FORMAT_VERSION))
            for p in sorted(d.rglob("*")):
                if not p.is_file() or p.name.endswith(".tmp"):
                    continue
                arc = f"{rid}/{p.relative_to(d).as_posix()}"
                if p.suffix in (".jpg", ".png"):
                    z.write(p, arc, compress_type=zipfile.ZIP_STORED)
                else:
                    z.write(p, arc)
        return out

    # ------------------------------------------------------------------ internals
    def _require(self) -> _Session:
        if self.active is None:
            raise RecordingError("Keine Aufnahme aktiv")
        return self.active

    def _space_ok(self) -> bool:
        try:
            return shutil.disk_usage(self.root).free >= self.min_free_bytes
        except OSError:
            return True

    def _append(self, s: _Session, event: dict) -> None:
        event = {"ts": time.time(), **event} if "ts" not in event else event
        with self._lock:
            s.events.append(event)
            s._summary = None
        self._q.put(("line", s, json.dumps(event, ensure_ascii=False, default=_json_default)))

    def _queue_image(self, s: _Session, img_id: str, img: np.ndarray) -> None:
        if not img_id or img_id in s.images or not IMAGE_RE.match(img_id):
            return
        s.images.add(img_id)
        self._q.put(("image", s, img_id, img))

    def _calib_ref(self, s: _Session, cid: str, calib) -> str | None:
        if calib is None:
            return None
        cached = s.calib_by_obj.get(id(calib))
        if cached is not None and cached[0] is calib:
            return cached[1]
        data = calib.to_dict()
        text = json.dumps(data, sort_keys=True, default=_json_default)
        h = hashlib.sha1(text.encode()).hexdigest()[:10]
        ref = s.calib_refs.get(h)
        if ref is None:
            ref = f"{cid}-{h}"
            s.calib_refs[h] = ref
            self._q.put(("calib", s, ref, data))
        s.calib_by_obj[id(calib)] = (calib, ref)
        return ref

    def _run(self) -> None:
        while True:
            item = self._q.get()
            try:
                self._handle(item)
            except Exception:
                log.exception("recorder write failed")
            finally:
                self._q.task_done()

    def _handle(self, item: tuple) -> None:
        kind = item[0]
        if kind == "barrier":
            item[1].set()
            return
        s: _Session = item[1]
        if kind == "image":
            _, _, img_id, img = item
            ext = s.image_ext
            # JPEG: q95 with full colour resolution (4:4:4). Subsampled chroma blurs the red/green rings and
            # makes replays of borderline analyses deviate; PNG reproduces every analysis bit for bit.
            params = ([cv2.IMWRITE_PNG_COMPRESSION, 3] if ext == ".png" else
                      [cv2.IMWRITE_JPEG_QUALITY, 95, cv2.IMWRITE_JPEG_SAMPLING_FACTOR,
                       cv2.IMWRITE_JPEG_SAMPLING_FACTOR_444])
            ok, buf = cv2.imencode(ext, img, params)
            if ok:
                p = s.dir / "frames" / f"{img_id}{ext}"
                p.write_bytes(buf.tobytes())
                s.size_bytes += len(buf)
        elif kind == "calib":
            _, _, ref, data = item
            p = s.dir / "calibrations" / f"{ref}.json"
            text = json.dumps(data, indent=1, default=_json_default)
            p.write_text(text, encoding="utf-8")
            s.size_bytes += len(text)
        elif kind == "line":
            line = item[2] + "\n"
            with (s.dir / "events.jsonl").open("a", encoding="utf-8") as f:
                f.write(line)
                f.flush()
            s.size_bytes += len(line.encode())
        elif kind == "finish":
            m = dict(s.manifest)
            m["stopped"] = time.time()
            m["summary"] = summarize(s.events)
            m["size_bytes"] = _dir_size(s.dir)
            _write_json_atomic(s.dir / "manifest.json", m)


def _strip_tracking(tracking: dict | None) -> dict:
    """Tracking info without the (large, separately stored) calibration."""
    return {cid: {k: v for k, v in (info or {}).items() if k != "calibration"} for cid, info in (tracking or {}).items()}


def _dir_size(d: Path) -> int:
    return sum(p.stat().st_size for p in d.rglob("*") if p.is_file())
