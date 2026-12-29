"""Replaceable, CPU-only detection with frame timestamps and per-tile observations."""
from dataclasses import dataclass
import logging
from pathlib import Path
import threading
import time
from typing import Literal, Protocol

import cv2
import numpy as np

from .config import DEFAULT_DARK_FACE_LIMIT, Camera, Preset, sermon
from .stability import CameraMotion
from .video import Capture, Frame, crop, signal_fingerprint

ROOT = Path(__file__).resolve().parents[1]
log = logging.getLogger(__name__)
Exposure = Literal["dark", "bright", "ok"]


@dataclass(frozen=True)
class Box:
    x: float
    y: float
    w: float
    h: float
    score: float

    @property
    def center(self):
        return self.x + self.w / 2, self.y + self.h / 2


@dataclass(frozen=True)
class Shot:
    signal: bool
    person: Box | None = None
    face: Box | None = None
    motion: float | None = None  # Percent of the tile diagonal per second.
    background_still: bool = False
    exposure: Exposure | None = None


@dataclass(frozen=True)
class Detections:
    seq: int
    captured: float
    completed: float
    elapsed: float
    epoch: int
    shots: dict[int, Shot]


class Detector(Protocol):
    label: str
    def analyze(self, frame: Frame, preset: Preset) -> dict[int, Shot]: ...


def signal_present(pixels: np.ndarray, camera: Camera) -> bool:
    height, width = pixels.shape[:2]
    interior = pixels[height // 8:height - height // 8, width // 12:width - width // 12]
    thumb = cv2.resize(interior, (32, 18), interpolation=cv2.INTER_AREA)
    if np.max(thumb.std(axis=(0, 1))) < 3:
        return False
    if camera.signal_ref:
        current = int(signal_fingerprint(pixels), 16)
        if (current ^ int(camera.signal_ref, 16)).bit_count() <= 4:
            return False
    return True


def measure_exposure(pixels: np.ndarray, *, face: Box | None = None,
                     dark_face_limit: int = DEFAULT_DARK_FACE_LIMIT) -> Exposure:
    height, width = pixels.shape[:2]
    # Leave out the tally borders and the lower band where Multiview draws source names.
    interior = pixels[height // 10:max(height // 10 + 1, height * 3 // 4),
                      width // 10:width - width // 10]
    thumbnail = cv2.resize(interior, (48, 27), interpolation=cv2.INTER_AREA)
    luma = cv2.cvtColor(thumbnail, cv2.COLOR_BGR2GRAY)
    if np.mean(luma <= 35) >= .80:
        return "dark"
    if face is not None and dark_face_limit:
        # Sample inside the face box to avoid hair, clothing and the wall around the speaker.
        x0, x1 = (round((face.x + fraction * face.w) * width) for fraction in (.22, .78))
        y0, y1 = (round((face.y + fraction * face.h) * height) for fraction in (.28, .81))
        if x1 - x0 >= 8 and y1 - y0 >= 8:
            face_luma = cv2.cvtColor(pixels[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
            if np.mean(face_luma <= dark_face_limit) >= .75:
                return "dark"
    # A dark subject can keep a shot below the broad brightness limit even when the
    # surrounding picture has lost highlight detail.
    if np.mean(luma >= 230) >= .80 or np.mean(luma >= 245) >= .50:
        return "bright"
    return "ok"


def checked_exposure(pixels: np.ndarray, camera: Camera, face: Box | None) -> Exposure | None:
    if not camera.check_exposure:
        return None
    reliable_face = face if face and face.score >= camera.face_conf else None
    return measure_exposure(pixels, face=reliable_face, dark_face_limit=camera.dark_face_limit)


def normalized(x, y, w, h, score, width, height) -> Box | None:
    x1, y1 = max(0., x), max(0., y)
    x2, y2 = min(width, x + w), min(height, y + h)
    if x2 <= x1 or y2 <= y1:
        return None
    return Box(float(x1 / width), float(y1 / height), float((x2 - x1) / width),
               float((y2 - y1) / height), float(score))


class OpenCVDetector:
    label = "YOLOX-Nano + YuNet"
    size = 416

    def __init__(self, model_dir=ROOT / "models"):
        cv2.setNumThreads(2)
        self.person = cv2.dnn.readNetFromONNX(str(model_dir / "yolox_nano.onnx"))
        self.face = cv2.FaceDetectorYN.create(str(model_dir / "yunet.onnx"), "", (320, 192), .3, .3, 100)
        self.motion: dict[int, CameraMotion] = {}
        grids, strides = [], []
        for stride in (8, 16, 32):
            y, x = np.mgrid[:self.size // stride, :self.size // stride]
            grids.append(np.stack((x.ravel(), y.ravel()), axis=1))
            strides.append(np.full((x.size, 1), stride))
        self.grid = np.concatenate(grids)
        self.strides = np.concatenate(strides)

    def _people(self, pixels):
        h, w = pixels.shape[:2]
        ratio = min(self.size / w, self.size / h)
        padded = np.full((self.size, self.size, 3), 114, dtype=np.uint8)
        rw, rh = max(1, int(w * ratio)), max(1, int(h * ratio))
        padded[:rh, :rw] = cv2.resize(pixels, (rw, rh))
        self.person.setInput(cv2.dnn.blobFromImage(padded))
        predictions = self.person.forward()[0]
        scores = predictions[:, 4] * predictions[:, 5]  # COCO person is class 0.
        keep = scores >= .08
        scores = scores[keep]
        if not len(scores):
            return []
        sizes = np.exp(predictions[keep, 2:4]) * self.strides[keep] / ratio
        centers = (predictions[keep, :2] + self.grid[keep]) * self.strides[keep] / ratio
        boxes = np.hstack((centers - sizes / 2, sizes))
        indexes = cv2.dnn.NMSBoxes(boxes.tolist(), scores.tolist(), .079, .45)
        return [box for i in indexes if (box := normalized(*boxes[i], scores[i], w, h)) is not None]

    def _faces(self, pixels):
        h, w = pixels.shape[:2]
        ratio = min(1., 480 / max(h, w))
        w1, h1 = max(16, round(w * ratio)), max(16, round(h * ratio))
        self.face.setInputSize((w1, h1))
        _, faces = self.face.detect(cv2.resize(pixels, (w1, h1)))
        if faces is None:
            return []
        return [box for face in faces if (box := normalized(*face[:4], face[-1], w1, h1)) is not None]

    def analyze(self, frame, preset):
        results = {}
        self.motion = {camera.source: self.motion.get(camera.source) or CameraMotion() for camera in preset.cameras}
        for camera in preset.cameras:
            pixels = crop(frame.pixels, camera.crop)
            if not camera.active or not signal_present(pixels, camera):
                self.motion[camera.source].reset()
                results[camera.source] = Shot(False)
                continue
            people = [person for person in self._people(pixels) if camera.tracking.contains(*person.center)]
            person = max(people, key=lambda p: p.score, default=None)
            faces = self._faces(pixels)
            if person:
                faces = [face for face in faces
                         if person.x - .02 <= face.center[0] <= person.x + person.w + .02
                         and person.y - .06 <= face.center[1] <= person.y + person.h * .68]
            else:
                faces = []
            face = max(faces, key=lambda f: f.score, default=None)
            tracker = self.motion[camera.source]
            motion = tracker.measure(
                pixels, person if person and person.score >= camera.person_conf else None,
                frame.captured, frame.position, camera.crop,
            )
            results[camera.source] = Shot(True, person, face, 100 * motion if motion is not None else None,
                                          tracker.background_still, checked_exposure(pixels, camera, face))
        return results


class ScriptedDetector:
    label = "Scripted demo detections"
    tiles = sermon().cameras

    def analyze(self, frame, preset):
        t = frame.position
        # These are normalized tile coordinates for the authored demo timeline.
        close_x = float(np.interp(t, [0, 5, 6.1, 7, 7.2, 11, 11.15, 11.95, 15, 15.4, 69],
                                  [.50, .50, .95, .95, .50, .50, .50, .50, .50, .50, .50]))
        close_visible = t < 7.3 or 11.15 <= t < 11.95 or t >= 15.4
        person_face = [
            (Box(close_x - .12, .14, .24, .77, .97), Box(close_x - .053, .15, .106, .22, .94))
            if close_visible else (None, None),
            (Box(.31, .12, .28, .73, .93), Box(.36, .14, .16, .24, .96)),
            (Box(.15, .11, .20, .55, .89), Box(.234, .11, .045, .10, .88)),
            (Box(.35, .09, .23, .68, .92), Box(.42, .13, .07, .14, .88) if t >= 22 else None),
            (None, None),
        ]
        shots = {}
        for camera in preset.cameras:
            if not camera.active:
                shots[camera.source] = Shot(False)
                continue
            tile_index = max(range(len(self.tiles)), key=lambda i: self._overlap(camera.crop, self.tiles[i].crop))
            origin = self.tiles[tile_index].crop
            person, face = person_face[tile_index]
            person = self._rebase(person, origin, camera.crop)
            face = self._rebase(face, origin, camera.crop)
            pixels = crop(frame.pixels, camera.crop)
            signal = signal_present(pixels, camera)
            shots[camera.source] = Shot(signal, person, face,
                                        exposure=checked_exposure(pixels, camera, face) if signal else None)
        return shots

    @staticmethod
    def _overlap(a, b):
        return (max(0, min(a.x + a.w, b.x + b.w) - max(a.x, b.x))
                * max(0, min(a.y + a.h, b.y + b.h) - max(a.y, b.y)))

    @staticmethod
    def _rebase(box, origin, target):
        if box is None:
            return None
        return normalized(origin.x + box.x * origin.w - target.x,
                          origin.y + box.y * origin.h - target.y,
                          box.w * origin.w, box.h * origin.h, box.score, target.w, target.h)


class Inference:
    def __init__(self, capture: Capture, detector: Detector, settings):
        self.capture, self.detector, self.settings = capture, detector, settings
        self.latest: Detections | None = None
        self.error: str | None = None
        self._stop = threading.Event()
        self.paused = False

    def start(self):
        threading.Thread(target=self._run, daemon=True, name="inference").start()

    def stop(self):
        self._stop.set()

    def _run(self):
        seq = 0
        while not self._stop.is_set():
            frame = self.capture.after(seq)
            if frame is None:
                continue
            seq = frame.seq
            if self.paused:
                continue
            epoch, preset = self.settings()
            start = time.monotonic()
            try:
                shots = self.detector.analyze(frame, preset)
                completed = time.monotonic()
                self.latest = Detections(seq, frame.captured, completed, completed - start, epoch, shots)
                self.error = None
            except (cv2.error, ValueError) as exc:
                if self.error != str(exc):
                    log.exception("Detector failure")
                self.error = str(exc)
