"""Serialized switch transactions, health checks and operator-visible state."""
import asyncio
from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime
import logging

from .bridge import Control, Switcher
from .config import SHOT_TIMER_FIELDS, PresetStore
from .engine import Decision, Director, assess

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Pending:
    action: str
    source: int
    before: Switcher
    deadline: float
    decision: Decision | None

    @property
    def staged_preview(self):
        return self.action == "preview" and self.decision is not None


class Runtime:
    def __init__(self, store: PresetStore, capture, inference, bridge: Control, clock, rng=None):
        self.store = store
        self.capture = capture
        self.inference = inference
        self.bridge = bridge
        self.clock = clock
        self.director = Director(store.active, clock, rng)
        self.switcher = Switcher()
        self.pending: Pending | None = None
        self.dispatch: asyncio.Task | None = None
        self.epoch = 0
        self.inference_settings = self.epoch, store.active
        self.log = deque(maxlen=60)
        self.log_id = 0
        self.last_proposal = None
        self.last_skip = None
        self.auto_preview = False
        self.preview_held = False

    def add(self, kind, reason, source=None):
        self.log_id += 1
        self.log.appendleft({
            "id": self.log_id, "time": datetime.now().astimezone().isoformat(timespec="seconds"),
            "kind": kind, "reason": reason, "source": source,
        })
        log.info("%s source=%s %s", kind, source, reason)

    def atem_health(self):
        state = self.switcher
        if not state.connected or state.received is None:
            return "ATEM disconnected"
        if self.clock() - state.received + state.contact_age > self.store.active.timing.atem_stale:
            return "ATEM state is stale"
        return None

    def video_health(self):
        timing = self.store.active.timing
        now = self.clock()
        frame, detection = self.capture.latest, self.inference.latest
        if frame is None or now - frame.captured > timing.frame_stale:
            return "Capture is stale"
        if self.inference.error:
            return "Detector failed"
        if detection is None or detection.epoch != self.inference_settings[0] or not self.capture.is_current_input(detection.seq):
            return "Waiting for current detections"
        if now - detection.captured > timing.detection_stale:
            return "Detections are stale"
        active = [cam.source for cam in self.store.active.cameras if cam.active]
        if not active:
            return "Enable a camera input"
        if detection.shots and not any(detection.shots.get(source) and detection.shots[source].signal for source in active):
            return "No usable camera signal"
        return None

    def state_received(self, state: Switcher):
        previous = self.switcher
        self.switcher = state
        transaction = self.pending
        if transaction and (not state.connected or (previous.guard and
                state.guard.split(":")[0] != transaction.before.guard.split(":")[0])):
            self.fail("ATEM disconnected during switch confirmation")
            transaction = None
        if not state.connected:
            if self.director.armed:
                self.fail("ATEM disconnected")
            return
        if state.program is None:
            return
        if state.program == self.director.program:
            if (transaction and transaction.action == "preview" and state.preview == transaction.source
                    and state.guard == transaction.before.guard):
                self.pending = None
                if transaction.staged_preview:
                    self.add("state", "Next camera staged on Preview", state.preview)
                else:
                    self.hold_preview(state.preview)
                    self.add("manual", "Preview selected", state.preview)
            elif previous.connected and previous.preview != state.preview and state.preview is not None:
                self.hold_preview(state.preview)
                if transaction and transaction.action == "preview":
                    self.pending = None
            if previous.guard and state.guard != previous.guard and previous.connected and not transaction:
                # Reconnecting to a new bridge or a resync can bypass an intermediate bus update.
                if self.director.armed:
                    self.director.pause("ATEM bus state resynchronized. Re-arm Auto.")
                    self.add("fault", self.director.fault)
            return
        self.preview_held = False
        if (transaction and transaction.action != "preview" and state.program == transaction.source
                and state.program_intent == transaction.source):
            self.pending = None
            self.director.program_changed(state.program, transaction.decision)
            reason = transaction.decision.reason if transaction.decision else "Operator cut"
            self.add("executed", reason, state.program)
        else:
            existed = self.director.program is not None
            if transaction:
                self.fail("Unexpected Program state during switch confirmation")
            self.director.program_changed(state.program)
            if existed:
                self.add("manual", "External Program change. Manual hold started.", state.program)
            else:
                self.add("state", "ATEM Program state received", state.program)

    def fail(self, reason):
        transaction, self.pending = self.pending, None
        if transaction and transaction.staged_preview:
            self.preview_held = True
            self.add("skipped", f"Preview staging stopped: {reason}", transaction.source)
            return
        if self.director.mode == "auto" or (transaction and transaction.decision):
            self.director.pause(reason)
        self.add("fault", reason, transaction.source if transaction else None)

    def change_settings(self):
        previous, active = self.director.preset, self.store.active
        self.epoch += 1
        exclude = {"timing": SHOT_TIMER_FIELDS}
        if previous.model_dump(exclude=exclude) == active.model_dump(exclude=exclude):
            self.inference_settings = self.inference_settings[0], active
            if previous.timing != active.timing:
                self.director.update_shot_timer(active)
                self.last_skip = None
                self.add("preset", "Shot timer adjusted")
            return
        self.inference_settings = self.epoch, active
        self.director.configure(active)
        self.last_proposal = self.last_skip = None
        self.add("preset", f"Loaded {active.name}")

    def arm_blocker(self):
        if self.pending or self.switcher.busy or self.switcher.transitioning or self.dispatch:
            return "Wait for the switcher to finish"
        health = self.atem_health() or self.video_health()
        if health:
            return health
        if self.director.program not in {cam.source for cam in self.store.active.cameras if cam.active}:
            return "Select an enabled camera on Program before arming"
        return None

    def arm(self):
        if self.director.armed:
            return
        blocker = self.arm_blocker()
        if blocker:
            raise ValueError(blocker)
        self.director.arm(None)
        self.preview_held = False
        self.add("state", "Auto armed")

    def set_auto_preview(self, enabled: bool):
        if self.auto_preview != enabled:
            self.auto_preview = enabled
            self.preview_held = False
            self.add("state", f"Automatic Preview staging {'enabled' if enabled else 'disabled'}")

    def hold_preview(self, source):
        if self.auto_preview and self.director.armed and not self.preview_held:
            self.preview_held = True
            self.add("manual", "Operator Preview held until the next Program change", source)

    def send(self, action, source=None, decision=None):
        state = self.switcher
        health = self.atem_health()
        if health or state.program is None:
            raise ValueError(health or "Program state is unavailable")
        if self.pending or self.dispatch or state.busy or state.transitioning:
            raise ValueError("Switcher busy")
        if action in ("cut", "transition"):
            source = state.preview
        else:
            if source not in {cam.source for cam in self.store.active.cameras if cam.active}:
                raise ValueError("Source is not an enabled camera")
        if any(cam.source == source and not cam.active for cam in self.store.active.cameras):
            raise ValueError("This camera is disabled in the active preset")
        if source is None:
            raise ValueError("Preview state is unavailable")
        if action == "transition" and not state.transition_supported:
            raise ValueError(state.transition_note)
        if action != "preview" and source == state.program:
            raise ValueError("Source is already on Program")
        if action == "preview" and source == state.preview:
            if decision is None:
                self.hold_preview(source)
            return
        timeout = self.store.active.timing.confirm_timeout
        if action == "transition":
            timeout = max(timeout, 5)
        transaction = Pending(action, source, state, self.clock() + timeout, decision)
        self.pending = transaction
        self.dispatch = asyncio.create_task(self._send(transaction))

    async def _send(self, transaction):
        try:
            if self.pending is not transaction:
                return
            if transaction.decision:
                health = self.atem_health() or self.video_health()
                if health:
                    self.fail(health)
                    return
                if not self.director.armed or self.director.mode != "auto":
                    self.pending = None
                    self.add("skipped", "Auto paused before dispatch", transaction.source)
                    return
                current = self.director.tick(self.inference.latest, None)
                if transaction.staged_preview:
                    upcoming = self.director.upcoming
                    if not self.auto_preview or self.preview_held or current or not upcoming:
                        self.pending = None
                        return
                    current = upcoming.decision
                if current != transaction.decision:
                    self.pending = None
                    self.add("skipped", "Shot eligibility changed before dispatch", transaction.source)
                    return
            await self.bridge.command(transaction.action, transaction.source, transaction.before)
        except RuntimeError as exc:
            if self.pending is transaction:
                self.fail(str(exc))
        finally:
            self.dispatch = None

    def tick(self):
        health = self.atem_health() or self.video_health()
        if self.pending:
            if self.clock() >= self.pending.deadline:
                self.fail("Cut confirmation timed out" if self.pending.action != "preview"
                          else "Preview confirmation timed out")
            elif health and self.pending.decision:
                self.fail(health)
        was_fault = self.director.fault
        decision = self.director.tick(self.inference.latest, health, pending=self.pending is not None,
                                      staging_preview=bool(self.pending and self.pending.staged_preview))
        if self.director.fault and self.director.fault != was_fault:
            self.add("fault", self.director.fault)
        if decision and self.director.mode == "suggest":
            key = (self.director.last_cut, self.director.framing_episode, decision.kind, decision.source)
            if key != self.last_proposal:
                self.add("suggested", decision.reason, decision.source)
                self.last_proposal = key
        if decision and self.director.armed and self.clock() >= self.director.manual_until:
            if not (self.pending or self.dispatch or self.switcher.busy or self.switcher.transitioning):
                try:
                    self.send("direct", decision.source, decision)
                except ValueError as exc:
                    self.fail(str(exc))
            elif self.last_skip != "Switcher busy":
                self.add("skipped", "Switcher busy", decision.source)
                self.last_skip = "Switcher busy"
        elif self.auto_preview and not self.preview_held and self.director.armed and not health:
            upcoming = self.director.upcoming
            if (upcoming and upcoming.decision.kind == "timed"
                    and upcoming.ready_at - self.clock() > min(self.store.active.timing.confirm_timeout, 3.2) + .25
                    and upcoming.decision.source != self.switcher.preview
                    and not (self.pending or self.dispatch or self.switcher.busy or self.switcher.transitioning)):
                try:
                    self.send("preview", upcoming.decision.source, upcoming.decision)
                except ValueError:
                    self.preview_held = True
        reason = self.director.reason
        if "No eligible" in reason:
            if reason != self.last_skip:
                self.add("skipped", reason)
                self.last_skip = reason
        elif not decision:
            self.last_skip = None

    async def run(self):
        while True:
            self.tick()
            await asyncio.sleep(.05)

    def snapshot(self):
        now = self.clock()
        frame, detections = self.capture.latest, self.inference.latest
        if detections and (detections.epoch != self.inference_settings[0] or not self.capture.is_current_input(detections.seq)):
            detections = None
        age = max(0., now - frame.captured) if frame else None
        state = asdict(self.switcher)
        state["connected"] = self.atem_health() is None
        state["busy"] = state["busy"] or self.pending is not None or self.dispatch is not None
        timing = self.store.active.timing
        detection_status = "Waiting"
        if self.inference.error:
            detection_status = "Error"
        elif detections:
            detection_status = "Current" if now - detections.captured <= timing.detection_stale else "Stale"
        director = self.director.status()
        director["auto_preview"] = self.auto_preview
        director["preview_held"] = self.preview_held
        director["resume_blocked"] = self.arm_blocker() if director["mode"] == "auto" and not director["armed"] else None
        if not director["shot_quality"] and detection_status == "Current" and age is not None and age <= timing.frame_stale:
            director["shot_quality"] = {
                cam.source: asdict(assess(cam, detections.shots.get(cam.source), timing.edge_margin))
                for cam in self.store.active.cameras
            }
        return {
            "epoch": self.epoch, "switcher": state, "director": director, "log": list(self.log),
            "capture": {
                "label": self.capture.source.label, "fps": self.capture.fps, "age": age,
                "live": age is not None and age <= timing.frame_stale, "paused": self.capture.paused,
                "width": frame.pixels.shape[1] if frame else None, "height": frame.pixels.shape[0] if frame else None,
                "position": frame.position if frame else None, "recording": self.capture.recording_status,
            },
            "detection": {
                "label": self.inference.detector.label, "status": detection_status, "paused": self.inference.paused,
                "frame_seq": detections.seq if detections else None,
                "elapsed": detections.elapsed if detections else None, "age": max(0., now - detections.captured) if detections else None,
                "shots": {k: asdict(v) for k, v in detections.shots.items()} if detections and detection_status == "Current" else {},
            },
            "health": self.atem_health() or self.video_health(),
        }
