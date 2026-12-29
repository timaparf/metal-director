"""Latest-frame capture and encoding. Inference owns its current reference only."""
import logging
import math
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np

from .config import Rect

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Frame:
    seq: int
    captured: float
    position: float
    pixels: np.ndarray


class Source(Protocol):
    label: str
    def run(self, publish, stop: threading.Event): ...


def crop(pixels: np.ndarray, box: Rect) -> np.ndarray:
    h, w = pixels.shape[:2]
    x, y = min(w - 1, round(w * box.x)), min(h - 1, round(h * box.y))
    return pixels[y:max(y + 1, round(h * (box.y + box.h))),
                  x:max(x + 1, round(w * (box.x + box.w)))]


def signal_fingerprint(pixels: np.ndarray) -> str:
    gray = cv2.cvtColor(pixels, cv2.COLOR_BGR2GRAY)
    small = cv2.resize(gray, (9, 8), interpolation=cv2.INTER_AREA)
    bits = np.packbits(small[:, 1:] > small[:, :-1])
    return bits.tobytes().hex()


class OpenCVSource:
    def __init__(self, value: Path | int | None, *, backend: int = cv2.CAP_ANY, width=0, height=0, fps=0):
        self._input = value, backend
        self._input_lock = threading.Lock()
        self.width, self.height, self.fps = width, height, fps
        self.playback = isinstance(value, Path)
        self.label = value.name if self.playback else "Select a capture device"
        if isinstance(value, int):
            self.label = f"Capture device {value}"
        self._rewind = threading.Event()

    @property
    def device_index(self):
        value, _ = self._input
        return value if isinstance(value, int) else None

    def select_device(self, index, backend, label, clear_frames):
        if self.playback:
            raise ValueError("Live device selection requires live capture mode")
        with self._input_lock:
            self._input = index, backend
            self.label = label
            clear_frames()

    def rewind(self):
        if not self.playback:
            raise ValueError("Rewind requires recorded playback")
        self._rewind.set()

    def run(self, publish, stop: threading.Event):
        while not stop.is_set():
            # Opening [and retrying] is isolated from the dashboard and director.
            selection = self._input
            value, backend = selection
            if value is None:
                stop.wait(.2)
                continue
            device = cv2.VideoCapture(str(value) if self.playback else value, backend)
            try:
                if device.isOpened():
                    self._read(device, publish, stop, selection)
            finally:
                device.release()
            stop.wait(1 if self._input is selection else .1)

    def _read(self, device, publish, stop, selection):
        if not self.playback:
            for prop, value in ((cv2.CAP_PROP_FRAME_WIDTH, self.width),
                                (cv2.CAP_PROP_FRAME_HEIGHT, self.height),
                                (cv2.CAP_PROP_FPS, self.fps), (cv2.CAP_PROP_BUFFERSIZE, 1)):
                if value:
                    device.set(prop, value)
        fps = device.get(cv2.CAP_PROP_FPS)
        if not math.isfinite(fps) or fps <= 0:
            fps = 25
        start = time.monotonic()
        index = 0
        while not stop.is_set() and self._input is selection:
            if self.playback:
                if self._rewind.is_set():
                    self._rewind.clear()
                    if not device.set(cv2.CAP_PROP_POS_FRAMES, 0):
                        return
                    start = time.monotonic()
                    index = 0
                if stop.wait(max(0, start + index / fps - time.monotonic())):
                    return
            ok, pixels = device.read()
            if not ok:
                if not self.playback or index == 0:
                    return
                if not device.set(cv2.CAP_PROP_POS_FRAMES, 0):
                    return
                start = time.monotonic()
                index = 0
                continue
            with self._input_lock:
                if self._input is not selection:
                    return
                publish(pixels, index / fps if self.playback else time.monotonic() - start)
            index += 1


class Capture:
    def __init__(self, source: Source, recording: Path | None = None):
        self.source = source
        self.recording = recording
        self.latest: Frame | None = None
        self.jpeg: tuple[int, bytes] | None = None
        self.fps = 0.0
        self.paused = False
        self.recording_status = "Off" if recording is None else "Waiting for video"
        self._stop = threading.Event()
        self._condition = threading.Condition()
        self._samples = deque()
        self._seq = 0
        self._first_input_seq = 0
        self._recorder: threading.Thread | None = None

    def clear_input(self):
        with self._condition:
            self.latest = self.jpeg = None
            self._samples.clear()
            self.fps = 0.
            self._first_input_seq = self._seq + 1

    def is_current_input(self, seq):
        return seq >= self._first_input_seq

    def start(self):
        for task in (self._capture, self._render):
            threading.Thread(target=task, daemon=True, name=task.__name__).start()
        if self.recording:
            self._recorder = threading.Thread(target=self._record, daemon=True, name="diagnostic-recording")
            self._recorder.start()

    def stop(self):
        with self._condition:
            self._stop.set()
            self._condition.notify_all()
        if self._recorder is not None:
            self._recorder.join(timeout=2)

    def after(self, seq: int) -> Frame | None:
        with self._condition:
            self._condition.wait_for(
                lambda: self._stop.is_set() or (self.latest is not None and self.latest.seq > seq), timeout=.2
            )
            if not self._stop.is_set() and self.latest is not None and self.latest.seq > seq:
                return self.latest
            return None

    def _publish(self, pixels, position):
        if self.paused:
            return
        now = time.monotonic()
        self._seq += 1
        self._samples.append(now)
        while self._samples[0] < now - 2:
            self._samples.popleft()
        if len(self._samples) > 1:
            self.fps = (len(self._samples) - 1) / (now - self._samples[0])
        with self._condition:
            self.latest = Frame(self._seq, now, position, pixels)
            self._condition.notify_all()

    def _capture(self):
        self.source.run(self._publish, self._stop)

    def _render(self):
        seq = 0
        while not self._stop.is_set():
            frame = self.after(seq)
            if frame is None:
                continue
            seq = frame.seq
            h, w = frame.pixels.shape[:2]
            scale = min(1.0, 1600 / w)
            pixels = frame.pixels
            if scale < 1:
                pixels = cv2.resize(pixels, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)
            ok, data = cv2.imencode(".jpg", pixels, [cv2.IMWRITE_JPEG_QUALITY, 82])
            if ok:
                with self._condition:
                    if self.is_current_input(seq):
                        self.jpeg = seq, data.tobytes()

    def _record(self):
        fps = 12
        writer = None
        frame_size = None
        try:
            while not self._stop.wait(1 / fps):
                frame = self.latest
                if frame is None or time.monotonic() - frame.captured > 1:
                    continue
                if writer is None:
                    h, w = frame.pixels.shape[:2]
                    frame_size = w, h
                    if self.recording.exists():
                        raise OSError("Diagnostic recording already exists")
                    self.recording.parent.mkdir(parents=True, exist_ok=True)
                    writer = cv2.VideoWriter(str(self.recording), cv2.VideoWriter_fourcc(*"mp4v"), fps, frame_size)
                    if not writer.isOpened():
                        raise OSError("Could not open diagnostic recording")
                    self.recording_status = f"Recording {self.recording.name}"
                h, w = frame.pixels.shape[:2]
                pixels = frame.pixels if (w, h) == frame_size else cv2.resize(frame.pixels, frame_size)
                writer.write(pixels)
        except (OSError, cv2.error) as exc:
            self.recording_status = str(exc)
            log.error("Recording: %s", exc)
        finally:
            if writer is not None:
                writer.release()
