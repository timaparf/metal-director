"""Deterministic director. Hardware and wall-clock time stay outside this module."""
from dataclasses import asdict, dataclass
from math import ceil
from typing import Literal
import random

from .config import Camera, Preset
from .detect import Detections, Exposure, Shot


STEADINESS_GRACE = 1.5


@dataclass(frozen=True)
class Decision:
    source: int
    kind: Literal["framing", "return", "timed"]
    reason: str


@dataclass(frozen=True)
class UpcomingCut:
    decision: Decision
    ready_at: float


@dataclass(frozen=True)
class Eligibility:
    eligible: bool
    reason: str
    quality: float = 0


@dataclass(frozen=True)
class ShotQuality:
    framing: str | None
    stability: Literal["unverified", "steady", "looks steady", "moving", "off"]
    exposure: Exposure | None = None

    @property
    def exposure_issue(self) -> str | None:
        if self.exposure == "dark":
            return "Image too dark"
        if self.exposure == "bright":
            return "Image too bright"
        return None


def present(camera: Camera, shot: Shot | None) -> str | None:
    if not shot or not shot.signal:
        return "No signal"
    person = shot.person
    if not person or person.score < camera.person_conf or not camera.tracking.contains(*person.center):
        return "No stable person in tracking region"
    return None


def usable(camera: Camera, shot: Shot) -> str | None:
    person = shot.person
    if not camera.person_min <= person.h <= camera.person_max:
        return "Subject size outside limits"
    if camera.face_required:
        face = shot.face
        if not face:
            return "Face absent"
        if face.score < camera.face_conf:
            return "Face confidence too low"
        if face.h < camera.face_min:
            return "Face too small"
        if not camera.face_zone.contains(*face.center):
            return "Face outside position zone"
    head = shot.face if shot.face and shot.face.score >= camera.face_conf else person
    if head.y < camera.headroom_min:
        return "Too little headroom"
    return None


def framing_inside(zone, shot, margin=0):
    x, y = shot.person.center
    pad = shot.person.w * .15
    return zone.contains(x - pad, y, margin) and zone.contains(x + pad, y, margin)


def assess(camera, shot, margin):
    if not camera.active:
        return ShotQuality("Input disabled", "off")
    framing = present(camera, shot)
    if framing is None:
        framing = "Speaker at exit boundary" if not framing_inside(camera.exit, shot, margin) else usable(camera, shot)
    if not camera.motion_limit:
        stability = "off"
    elif not shot or shot.motion is None:
        stability = "looks steady" if shot and shot.background_still else "unverified"
    else:
        stability = "moving" if shot.motion > camera.motion_limit else "steady"
    exposure = shot.exposure if camera.check_exposure and shot and shot.signal else None
    return ShotQuality(framing, stability, exposure)


class Director:
    def __init__(self, preset: Preset, clock, rng=None):
        self.clock = clock
        self.rng = rng if rng is not None else random.Random()
        self.preset = preset
        self.mode = "off"
        self.armed = False
        self.sermon_timer = False
        self.fault: str | None = None
        self.program: int | None = None
        self.previous: int | None = None
        self.last_cut = clock()
        self._reset_sermon_timers(self.last_cut)
        self.manual_until = self.last_cut
        self.fallback = False
        self.reason = "Automation off"
        self.proposal: Decision | None = None
        self.upcoming: UpcomingCut | None = None
        self.eligibility: dict[int, Eligibility] = {}
        self.shot_quality: dict[int, ShotQuality] = {}
        self._stable: dict[int, float] = {}
        self._last_steady: dict[int, float] = {}
        self._subjects = {}
        self.framing_episode = 0
        self._hazard_latch: str | None = None
        self._recovery: float | None = None
        self._hazard: tuple[str, float] | None = None
        self._observed: float | None = None
        self._seq = 0

    def interval(self):
        timing = self.preset.timing
        return timing.fixed if timing.interval_mode == "fixed" else self.rng.uniform(timing.random_min, timing.random_max)

    def _reset_sermon_timers(self, now):
        self._wide_anchor = now
        self._wide_period = self.interval()
        self.timer = now + self._wide_period
        self._timed_camera = None

    def clear_observations(self):
        self._stable.clear()
        self._last_steady.clear()
        self._subjects.clear()
        self._reset_hazard()
        self._observed = None
        self._seq = 0
        self.proposal = None
        self._timed_camera = None
        self.shot_quality.clear()

    def _reset_hazard(self):
        if self._hazard_latch is not None:
            self.framing_episode += 1
        self._hazard = None
        self._hazard_latch = None
        self._recovery = None

    def configure(self, preset: Preset):
        self.preset = preset
        self.clear_observations()
        self.eligibility = {}
        self._reset_sermon_timers(self.clock())
        self.fallback = False
        if self.armed:
            self.pause("Preset changed. Re-arm Auto when calibration is ready.")

    def update_shot_timer(self, preset: Preset):
        fields = ("interval_mode", "fixed") if preset.timing.interval_mode == "fixed" else (
            "interval_mode", "random_min", "random_max"
        )
        interval_changed = any(getattr(self.preset.timing, field) != getattr(preset.timing, field) for field in fields)
        self.preset = preset
        if interval_changed:
            self._wide_period = self.interval()
            self.timer = self.last_cut + self._wide_period
        self.proposal = None

    def set_sermon_timer(self, enabled: bool):
        if self.sermon_timer == enabled:
            return
        self.sermon_timer = enabled
        if enabled:
            self._reset_sermon_timers(self.clock())
        elif self.proposal and self.proposal.kind == "timed":
            self.proposal = None

    def set_mode(self, mode: str):
        if mode == self.mode:
            return
        self.mode = mode
        self.armed = False
        self.proposal = None
        if mode == "suggest" and self.sermon_timer:
            self._reset_sermon_timers(self.clock())
        if mode != "auto":
            self.fault = None

    def arm(self, health: str | None):
        if self.mode != "auto":
            raise ValueError("Select Auto mode before arming")
        if health:
            raise ValueError(health)
        if self.program is None:
            raise ValueError("Waiting for Program state")
        self.armed = True
        self.fault = None
        self._reset_sermon_timers(self.clock())

    def pause(self, cause: str | None = None):
        self.armed = False
        self.fault = cause
        self.proposal = None

    def reset_for_replay(self):
        self.previous = None
        self.fallback = False
        self.last_cut = self.manual_until = self.clock()
        self.clear_observations()

    def program_changed(self, source: int, decision: Decision | None = None):
        if source == self.program:
            return
        now = self.clock()
        if self.program is not None and decision is None:
            self.manual_until = now + self.preset.timing.manual_hold
        self.previous, self.program = self.program, source
        self._timed_camera = None
        self.last_cut = now
        if any(cam.source == source and cam.role == "wide" for cam in self.preset.cameras):
            self._reset_sermon_timers(now)
        else:
            self.timer = now + self.interval()
        self.fallback = decision is not None and decision.kind == "framing"
        self._reset_hazard()
        self.proposal = None

    def _eligibility(self, camera, shot, at, quality):
        if not camera.active:
            reason = "Input disabled"
        elif not camera.enabled or camera.role == "manual":
            reason = "Manual only" if camera.role == "manual" else "Automation disabled"
        else:
            reason = quality.exposure_issue or quality.framing
            if reason is None and quality.stability == "moving":
                reason = "Camera shake or fast movement"
            if reason is None and not framing_inside(camera.select, shot):
                reason = "Outside return / selection zone"
        if reason:
            self._stable.pop(camera.source, None)
            self._subjects.pop(camera.source, None)
            return Eligibility(False, reason)
        last_person = self._subjects.get(camera.source)
        self._subjects[camera.source] = shot.person
        if last_person:
            x, y = last_person.center
            next_x, next_y = shot.person.center
            if abs(x - next_x) > .22 or abs(y - next_y) > .22:
                self._stable.pop(camera.source, None)
        started = self._stable.setdefault(camera.source, at)
        if at - started < self.preset.timing.eligible_dwell:
            return Eligibility(False, "Building eligibility")
        x, y = shot.person.center
        zone = camera.select
        distance = abs(x - zone.x - zone.w / 2) + abs(y - zone.y - zone.h / 2)
        return Eligibility(True, "Eligible", max(0., 1 - distance) * shot.person.score)

    def _observe(self, detections: Detections):
        if detections.seq == self._seq:
            return
        at = detections.captured
        if self._observed is not None and at - self._observed > self.preset.timing.detection_stale:
            self.clear_observations()
        self._seq, self._observed = detections.seq, at
        self.shot_quality = {}
        for camera in self.preset.cameras:
            shot = detections.shots.get(camera.source)
            quality = assess(camera, shot, self.preset.timing.edge_margin)
            source = camera.source
            if quality.stability in ("steady", "looks steady"):
                self._last_steady[source] = at
            elif quality.stability == "unverified" and shot and shot.signal:
                last_steady = self._last_steady.get(source)
                if last_steady is not None and at - last_steady <= STEADINESS_GRACE:
                    quality = ShotQuality(quality.framing, "looks steady", quality.exposure)
            else:
                self._last_steady.pop(source, None)
            self.shot_quality[camera.source] = quality
            self.eligibility[camera.source] = self._eligibility(camera, shot, at, quality)
        camera = next((cam for cam in self.preset.cameras if cam.source == self.program), None)
        if camera is None or not camera.active or not camera.enabled or camera.role == "manual":
            self._reset_hazard()
            return
        quality = self.shot_quality[camera.source]
        reason = quality.exposure_issue
        if reason is None:
            reason = "Camera shake or fast movement" if quality.stability == "moving" else quality.framing
        if reason is None:
            self._hazard = None
            if self._hazard_latch:
                self._recovery = at if self._recovery is None else self._recovery
                if at - self._recovery >= self.preset.timing.return_dwell:
                    self._reset_hazard()
            return
        self._recovery = None
        if self._hazard is None or self._hazard[0] != reason:
            self._hazard = reason, at
        if self._hazard_latch is None and at - self._hazard[1] >= self._hazard_dwell(reason):
            self._hazard_latch = reason

    def _hazard_dwell(self, reason):
        timing = self.preset.timing
        return (timing.edge_dwell if reason in ("Speaker at exit boundary", "Camera shake or fast movement",
                                               "Image too dark", "Image too bright")
                else timing.missing_grace)

    def _rank(self, *, timed_roles: tuple[str, ...] = ()):
        candidates = [cam for cam in self.preset.cameras if cam.source != self.program
                      and self.eligibility.get(cam.source, Eligibility(False, "")).eligible]
        if timed_roles:
            candidates = [cam for cam in candidates if cam.role in timed_roles
                          and (not self.preset.timing.avoid_repeat or cam.source != self.previous)]
        preferred_role = "preferred" if timed_roles else "wide"
        return sorted(candidates, key=lambda cam: (cam.role == preferred_role, cam.priority,
                                                    self.eligibility[cam.source].quality, -cam.source), reverse=True)

    def tick(self, detections: Detections | None, health: str | None, *, pending: bool = False,
             staging_preview: bool = False):
        now = self.clock()
        last_upcoming = self.upcoming
        self.proposal = None
        self.upcoming = None
        if health or detections is None:
            self.clear_observations()
            self.eligibility = {cam.source: Eligibility(False, health or "Waiting for detections")
                                for cam in self.preset.cameras}
            if self.armed:
                self.pause(health or "Waiting for detections")
        else:
            self._observe(detections)

        if self.mode == "off":
            self.reason = "Automation off"
        elif self.fault:
            self.reason = self.fault
        elif health or detections is None:
            self.reason = health or "Waiting for detections"
        elif self.program is None:
            self.reason = "Waiting for Program state"
        elif pending:
            self.reason = "Waiting for switch confirmation"
            if staging_preview and last_upcoming:
                eligibility = self.eligibility.get(last_upcoming.decision.source)
                if eligibility and eligibility.eligible:
                    self.upcoming = last_upcoming
        elif now < self.manual_until:
            self.reason = "Manual Program hold"
        elif self.mode == "auto" and not self.armed:
            self.reason = "Auto paused"
        else:
            self.proposal, self.reason = self._decide(now)
        return self.proposal

    def _decide(self, now):
        timing = self.preset.timing
        program_camera = next((cam for cam in self.preset.cameras if cam.source == self.program), None)
        if program_camera is None or not program_camera.active:
            return None, "Program input is disabled or unmapped. Holding Program."
        if timing.framing and self._hazard:
            hazard, started = self._hazard
            reason = self._hazard_latch or hazard
            ranked = self._rank()
            if ranked:
                dwell_until = now if self._hazard_latch else started + self._hazard_dwell(hazard)
                decision = Decision(ranked[0].source, "framing", reason)
                self.upcoming = UpcomingCut(decision, max(dwell_until, self.last_cut + timing.min_gap))
            if self._hazard_latch is None:
                return None, f"{reason}. Waiting for sustained loss."
            if now - self.last_cut < timing.min_gap:
                return None, "Minimum cut gap (framing protection waiting)"
            if self.upcoming:
                return self.upcoming.decision, reason
            return None, f"{reason}. No eligible framing fallback."

        if timing.framing and self._hazard_latch and not self.fallback:
            return None, "Checking sustained recovery from the framing event"
        if timing.framing and self.fallback:
            preferred = next((cam for cam in self.preset.cameras if cam.role == "preferred" and cam.active and cam.enabled), None)
            if preferred and preferred.source != self.program:
                eligible = self.eligibility[preferred.source].eligible
                stable_at = max(self.last_cut, self._stable.get(preferred.source, now))
                reason = "Preferred framing stable in return zone"
                if eligible:
                    self.upcoming = UpcomingCut(Decision(preferred.source, "return", reason),
                                                max(stable_at + timing.return_dwell, self.last_cut + timing.min_gap))
                if not eligible or self._observed - stable_at < timing.return_dwell:
                    return None, "Waiting for stable return to preferred shot"
                if now - self.last_cut < timing.min_gap:
                    return None, "Minimum cut gap (return waiting)"
                return Decision(preferred.source, "return", reason), reason

        if not self.sermon_timer:
            return None, "Watching framing" if timing.framing else "Framing and timed cuts disabled"
        ready_at = self.timer_ready_at
        self.upcoming = self._timed_candidate(now, ready_at)
        if now < ready_at:
            return None, "Timed cut scheduled"
        if self.upcoming is None:
            return None, "Timer expired. No eligible alternate."
        if now < self.upcoming.ready_at:
            return None, f"Waiting for wide shot timer ({ceil(self.upcoming.ready_at - now)} s)"
        return self.upcoming.decision, self.upcoming.decision.reason

    def _timed_candidate(self, now, ready_at):
        timing = self.preset.timing
        multiplier = timing.wide_interval_multiplier
        regular = self._rank(timed_roles=("preferred", "alternate"))
        if timing.wide_fallback_only:
            wide = self._rank(timed_roles=("wide",)) if not regular else []
            wide_ready_at = ready_at
            wide_reason = "Sermon interval elapsed and only wide fallback is eligible"
        else:
            wide = self._rank(timed_roles=("wide",)) if multiplier else []
            wide_ready_at = max(ready_at, self._wide_anchor + self._wide_period * multiplier)
            wide_reason = "Sermon wide interval elapsed and wide fallback is stable"
        if wide and (not regular or wide_ready_at <= max(now, ready_at)):
            camera = self._pick_timed_camera(wide)
            return UpcomingCut(Decision(camera.source, "timed", wide_reason), wide_ready_at)
        if regular:
            camera = self._pick_timed_camera(regular)
            role = "preferred shot" if camera.role == "preferred" else "alternate"
            reason = f"Sermon interval elapsed and {role} is stable"
            return UpcomingCut(Decision(camera.source, "timed", reason), ready_at)
        return None

    def _pick_timed_camera(self, ranked):
        leader = ranked[0]
        # With equal configured priority, small movements can constantly reverse the framing scores.
        # Keep the announced shot until it becomes ineligible or a higher-priority role is ready.
        camera = next((cam for cam in ranked if cam.source == self._timed_camera
                       and cam.role == leader.role and cam.priority == leader.priority), leader)
        self._timed_camera = camera.source
        return camera

    @property
    def timer_ready_at(self):
        timing = self.preset.timing
        return max(self.timer, self.last_cut + timing.min_shot, self.last_cut + timing.min_gap, self.manual_until)

    def status(self):
        now = self.clock()
        timer_running = self.sermon_timer and (self.mode == "suggest" or self.armed)
        upcoming = self.upcoming if self.mode == "suggest" or self.armed else None
        return {
            "mode": self.mode, "armed": self.armed, "fault": self.fault, "reason": self.reason,
            "shot_age": max(0, now - self.last_cut) if self.program is not None else None,
            "manual_left": max(0, self.manual_until - now),
            "sermon_timer": self.sermon_timer,
            "next_in": max(0, self.timer_ready_at - now) if timer_running else None,
            "proposal": asdict(self.proposal) if self.proposal else None,
            "next_candidate": {**asdict(upcoming.decision), "in": max(0, upcoming.ready_at - now)} if upcoming else None,
            "eligibility": {source: asdict(status) for source, status in self.eligibility.items()},
            "shot_quality": {source: asdict(quality) for source, quality in self.shot_quality.items()},
        }
