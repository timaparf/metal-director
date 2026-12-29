"""Validated, versioned local presets."""
import json
import os
import tempfile
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


Unit = Annotated[float, Field(ge=0, le=1)]
Seconds = Annotated[float, Field(ge=0, le=3600)]
Name = Annotated[str, Field(min_length=1, max_length=60, pattern=r"\S")]
MAX_CAMERAS = 8
DEFAULT_DARK_FACE_LIMIT = 55


class Rect(Settings):
    x: Unit
    y: Unit
    w: Annotated[float, Field(ge=.01, le=1)]
    h: Annotated[float, Field(ge=.01, le=1)]

    @model_validator(mode="after")
    def bounds(self):
        if self.x + self.w > 1.000000001 or self.y + self.h > 1.000000001:
            raise ValueError("Rectangle must be inside the image")
        return self

    def contains(self, x: float, y: float, margin: float = 0) -> bool:
        return (self.x + margin <= x <= self.x + self.w - margin
                and self.y + margin <= y <= self.y + self.h - margin)

    def encloses(self, rect: "Rect") -> bool:
        return self.contains(rect.x, rect.y) and self.contains(rect.x + rect.w, rect.y + rect.h)


class Camera(Settings):
    name: Name
    source: Annotated[int, Field(ge=1, le=65535)]
    role: Literal["preferred", "alternate", "wide", "manual"]
    active: bool = True
    enabled: bool = True
    priority: Annotated[int, Field(ge=0, le=100)] = 50
    crop: Rect
    tracking: Rect
    exit: Rect
    select: Rect
    face_zone: Rect
    person_conf: Unit = .40
    person_min: Unit = .17
    person_max: Unit = 1
    face_required: bool = False
    face_conf: Unit = .65
    face_min: Unit = .07
    headroom_min: Unit = .025
    motion_limit: Annotated[float, Field(ge=0, le=300)] = 18
    check_exposure: bool = False
    dark_face_limit: Annotated[int, Field(ge=0, le=255)] = DEFAULT_DARK_FACE_LIMIT
    # Compact 64-bit difference hash of a calibrated loss-of-signal tile.
    signal_ref: Annotated[str, Field(pattern=r"^[a-f0-9]{16}$")] | None = None

    @model_validator(mode="after")
    def framing(self):
        if self.person_min > self.person_max:
            raise ValueError("Minimum subject height must be at most its maximum")
        if not self.tracking.encloses(self.exit) or not self.exit.encloses(self.select):
            raise ValueError("Return/selection must fit inside Exit, and Exit inside Tracking")
        return self


class Timing(Settings):
    framing: bool = True
    interval_mode: Literal["fixed", "random"] = "random"
    fixed: Annotated[float, Field(gt=0, le=3600)] = 30
    random_min: Annotated[float, Field(gt=0, le=3600)] = 20
    random_max: Annotated[float, Field(gt=0, le=3600)] = 40
    wide_interval_multiplier: Literal[0, 2, 3, 4, 5] = 3
    wide_fallback_only: bool = False
    edge_dwell: Seconds = .5
    return_dwell: Seconds = 2
    missing_grace: Seconds = 1.2
    eligible_dwell: Seconds = 1
    min_shot: Seconds = 4
    min_gap: Seconds = 1
    manual_hold: Seconds = 12
    avoid_repeat: bool = True
    frame_stale: Annotated[float, Field(gt=.1, le=30)] = 1.25
    detection_stale: Annotated[float, Field(gt=.1, le=30)] = 1.5
    atem_stale: Annotated[float, Field(gt=.25, le=30)] = 2
    confirm_timeout: Annotated[float, Field(gt=.1, le=30)] = 2
    edge_margin: Annotated[float, Field(ge=0, le=.25)] = .025

    @model_validator(mode="before")
    @classmethod
    def discard_saved_timer_switch(cls, data):
        # Older presets stored the enable switch. Timed cuts now require a session opt-in.
        if isinstance(data, dict) and "timed" in data:
            return {key: value for key, value in data.items() if key != "timed"}
        return data

    @model_validator(mode="after")
    def interval_order(self):
        if self.random_min > self.random_max:
            raise ValueError("Random minimum must be at most its maximum")
        return self


# These fields change timed switching without invalidating the current framing observations.
SHOT_TIMER_FIELDS = {
    "interval_mode", "fixed", "random_min", "random_max", "min_shot", "wide_interval_multiplier", "wide_fallback_only",
}


class Preset(Settings):
    version: Literal[1] = 1
    name: Name
    cameras: Annotated[list[Camera], Field(min_length=1, max_length=MAX_CAMERAS)]
    timing: Timing = Field(default_factory=Timing)
    program_crop: Rect | None = None
    preview_crop: Rect | None = None

    @model_validator(mode="after")
    def mapping(self):
        if len({camera.source for camera in self.cameras}) != len(self.cameras):
            raise ValueError("Each tile needs a unique ATEM source ID")
        for camera in self.cameras:
            if min(camera.exit.w, camera.exit.h) <= 2 * self.timing.edge_margin:
                raise ValueError(f"Exit margin leaves no interior for {camera.name}")
        if sum(camera.role == "preferred" and camera.active and camera.enabled for camera in self.cameras) > 1:
            raise ValueError("Enable at most one preferred camera")
        return self


def rect(x, y, w, h):
    return Rect(x=x, y=y, w=w, h=h)


def sermon() -> Preset:
    cameras = []
    defaults = [
        ("Center Close", "preferred", 90, True, .22),
        ("Stage Left", "alternate", 80, True, .20),
        ("Stage Wide", "wide", 65, False, .12),
        ("Stage Right", "alternate", 70, True, .20),
        ("Room", "manual", 0, False, .14),
    ]
    for index, (name, role, priority, require_face, minimum) in enumerate(defaults):
        tracking, exit_zone, select = rect(.04, .01, .92, .98), rect(.10, .04, .80, .92), rect(.24, .11, .52, .78)
        face_zone = rect(.14, .03, .72, .60)
        if role == "preferred":
            exit_zone, face_zone = rect(.17, .04, .66, .92), rect(.10, .03, .80, .60)
        elif role == "wide":
            tracking, exit_zone, select = rect(.12, .02, .46, .95), rect(.14, .04, .41, .91), rect(.165, .10, .355, .80)
        cameras.append(Camera(
            name=name, source=index + 1, role=role, priority=priority,
            crop=rect((index % 4) / 4, .5 + (index // 4) / 4, .25, .25),
            tracking=tracking, exit=exit_zone, select=select, face_zone=face_zone,
            face_required=require_face, person_min=minimum,
        ))
    return Preset(name="Sermon", cameras=cameras, timing=Timing(avoid_repeat=False))


def eight_cameras() -> Preset:
    preset = sermon()
    preset.name = "8 Cameras"
    for source in range(6, MAX_CAMERAS + 1):
        camera = preset.cameras[-1].model_dump()
        camera.update(name=f"Camera {source}", source=source,
                      crop=rect((source - 5) * .25, .75, .25, .25).model_dump())
        preset.cameras.append(Camera.model_validate(camera))
    return Preset.model_validate(preset.model_dump())


def mini_multiview(*, extreme: bool = False) -> Preset:
    inputs = 8 if extreme else 4
    cameras = [
        Camera(
            name=f"HDMI {index + 1}", source=index + 1, role="manual",
            crop=rect((index % 4) / 4, .5 + (index // 4) / 4, .25, .25),
            tracking=rect(.04, .01, .92, .98),
            exit=rect(.10, .04, .80, .92),
            select=rect(.24, .11, .52, .78),
            face_zone=rect(.14, .03, .72, .60),
        )
        for index in range(inputs)
    ]
    return Preset(
        name="ATEM Mini Extreme (10 views)" if extreme else "ATEM Mini Pro / Pro ISO",
        cameras=cameras,
        preview_crop=rect(0, 0, .5, .5),
        program_crop=rect(.5, 0, .5, .5),
    )


def demo_preset(scene: str) -> Preset:
    preset = sermon()
    if scene == "stability":
        preset.name = "Camera shake"
        wide = preset.cameras[2]
        wide.tracking = rect(.10, .20, .54, .43)
        wide.exit = rect(.12, .23, .50, .38)
        wide.select = rect(.16, .25, .42, .34)
        close = preset.cameras[0]
        close.tracking = rect(.12, .18, .79, .60)
        close.exit = rect(.15, .20, .73, .56)
        close.select = rect(.18, .23, .66, .50)
        close.face_zone = rect(.13, .02, .75, .70)
    elif scene == "seminar":
        preset.name = "Seminar"
        wide = preset.cameras[2]
        wide.tracking = rect(.13, .03, .37, .93)
        wide.exit = rect(.15, .06, .33, .88)
        wide.select = rect(.18, .10, .27, .80)
    elif scene == "lectern":
        preset.name = "Lectern"
        preset.cameras[3].headroom_min = .09
        wide = preset.cameras[2]
        wide.tracking = rect(.16, .02, .69, .95)
        wide.exit = rect(.19, .04, .63, .91)
        wide.select = rect(.25, .09, .51, .80)
    return Preset.model_validate(preset.model_dump())


def built_in_presets() -> dict[str, Preset]:
    presets = (sermon(), eight_cameras(), mini_multiview(), mini_multiview(extreme=True))
    return {preset.name: preset for preset in presets}


class Library(Settings):
    active: Name = "Sermon"
    presets: dict[str, Preset] = Field(default_factory=built_in_presets)

    @model_validator(mode="after")
    def names(self):
        if self.active not in self.presets or any(key != value.name for key, value in self.presets.items()):
            raise ValueError("Preset library has an invalid name or active preset")
        return self


class PresetStore:
    def __init__(self, path: Path, default: Preset | None = None):
        self.path = path
        if path.exists():
            self.library = Library.model_validate_json(path.read_bytes())
            for name, preset in built_in_presets().items():
                self.library.presets.setdefault(name, preset)
        elif default:
            self.library = Library(active=default.name, presets={**built_in_presets(), default.name: default})
        else:
            self.library = Library()

    @property
    def active(self) -> Preset:
        return self.library.presets[self.library.active]

    def save(self, preset: Preset, *, replace: bool = True):
        presets = self.library.presets.copy()
        if not replace and preset.name in presets:
            raise ValueError("A preset with that name already exists")
        presets[preset.name] = preset
        self._commit(Library(active=preset.name, presets=presets))

    def activate(self, name: str):
        if name not in self.library.presets:
            raise KeyError(name)
        self._commit(Library(active=name, presets=self.library.presets))

    def _commit(self, library: Library):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                json.dump(library.model_dump(), file, indent=2)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, self.path)
        finally:
            Path(temporary).unlink(missing_ok=True)
        self.library = library
