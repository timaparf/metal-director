import asyncio
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from director.bridge import Switcher
from director.config import Preset, PresetStore, eight_cameras, rect, sermon
from director.detect import Detections
from director.runtime import Runtime
from test_director import Clock, observations


class Control:
    def __init__(self):
        self.calls = []

    async def command(self, action, source, state):
        self.calls.append((action, source, state.program, state.guard))


def setup(tmp_path, *, sermon_timer=True):
    store = PresetStore(tmp_path / "presets.json")
    data = sermon().model_dump()
    data["timing"].update(framing=False, interval_mode="fixed", fixed=1, eligible_dwell=0,
                          manual_hold=2, min_shot=0, min_gap=0, confirm_timeout=.5)
    store.save(Preset.model_validate(data))
    capture = SimpleNamespace(latest=None, is_current_input=lambda seq: True)
    inference = SimpleNamespace(latest=None, error=None)
    clock = Clock()
    bridge = Control()
    runtime = Runtime(store, capture, inference, bridge, clock)
    state = Switcher(connected=True, program=1, preview=2, guard="test:0", received=0.)
    runtime.state_received(state)
    runtime.director.set_sermon_timer(sermon_timer)
    return runtime, bridge, clock, state


def feed(runtime, clock, at):
    clock.now = at
    seq = round(100 * at) + 1
    runtime.capture.latest = SimpleNamespace(captured=at)
    runtime.inference.latest = Detections(seq, at, at, .001, runtime.inference_settings[0], observations())
    runtime.tick()


def test_modes_only_send_when_armed_and_state_confirms(tmp_path):
    async def scenario():
        runtime, bridge, clock, state = setup(tmp_path)
        feed(runtime, clock, 1.05)
        assert not bridge.calls
        runtime.director.set_mode("suggest")
        runtime.state_received(replace(state, received=2.1))
        feed(runtime, clock, 2.11)
        feed(runtime, clock, 2.2)
        assert len([log for log in runtime.log if log["kind"] == "suggested"]) == 1
        assert not bridge.calls
        runtime.director.set_mode("auto")
        feed(runtime, clock, 2.25)
        assert not bridge.calls
        runtime.arm()
        runtime.state_received(replace(state, received=3.3))
        feed(runtime, clock, 3.35)
        await runtime.dispatch
        assert bridge.calls == [("direct", 2, 1, "test:0")]
        assert runtime.director.program == 1 and runtime.pending is not None
        feed(runtime, clock, 3.5)
        assert len(bridge.calls) == 1
        runtime.state_received(replace(state, program=2, guard="test:1", program_intent=2, received=3.55))
        assert runtime.director.program == 2 and runtime.pending is None
        assert runtime.log[0]["kind"] == "executed"
    asyncio.run(scenario())


def test_confirmation_timeout_does_not_retry(tmp_path):
    async def scenario():
        runtime, bridge, clock, state = setup(tmp_path)
        feed(runtime, clock, 0)
        runtime.director.set_mode("auto")
        runtime.arm()
        feed(runtime, clock, 1.1)
        await runtime.dispatch
        feed(runtime, clock, 1.65)
        assert runtime.pending is None
        assert runtime.director.fault == "Cut confirmation timed out"
        assert runtime.director.program == 1
        assert not runtime.director.armed
        feed(runtime, clock, 1.85)
        assert len(bridge.calls) == 1
    asyncio.run(scenario())


@pytest.mark.parametrize("external_destination", [2, 5])
def test_external_takeover_during_pending_cut(tmp_path, external_destination):
    async def scenario():
        runtime, bridge, clock, state = setup(tmp_path)
        feed(runtime, clock, 0)
        runtime.director.set_mode("auto")
        runtime.arm()
        feed(runtime, clock, 1.1)
        await runtime.dispatch
        runtime.state_received(replace(state, program=external_destination, guard="test:1", received=1.1))
        assert runtime.director.program == external_destination
        assert runtime.pending is None and not runtime.director.armed
        assert runtime.director.manual_until == pytest.approx(3.1)
        assert runtime.director.fault == "Unexpected Program state during switch confirmation"
    asyncio.run(scenario())


def test_external_preview_does_not_hold_and_program_does(tmp_path):
    runtime, bridge, clock, state = setup(tmp_path)
    clock.now = .1
    runtime.state_received(replace(state, preview=4, received=.1))
    assert runtime.director.program == 1
    assert runtime.director.manual_until == 0
    runtime.state_received(replace(state, program=4, guard="test:1", received=.1))
    assert runtime.director.program == 4
    assert runtime.director.manual_until == pytest.approx(2.1)


def test_preset_persistence_and_import_validation(tmp_path):
    path = tmp_path / "presets.json"
    store = PresetStore(path)
    data = store.active.model_dump()
    data["name"] = "Rehearsal"
    data["cameras"][4]["source"] = 7
    data["cameras"][4]["crop"]["w"] = .21
    data["cameras"][4]["select"]["x"] = .25
    preset = Preset.model_validate(data)
    store.save(preset, replace=False)
    reopened = PresetStore(path)
    assert reopened.active == preset
    with pytest.raises(ValueError, match="already exists"):
        reopened.save(preset, replace=False)
    data["cameras"][4]["source"] = 1
    with pytest.raises(ValueError, match="unique ATEM source"):
        Preset.model_validate(data)
    data["cameras"][4]["source"] = 7
    data["cameras"][4]["exit"]["w"] = .1
    with pytest.raises(ValueError, match="Return/selection"):
        Preset.model_validate(data)


def test_mini_layouts_are_selectable_in_an_existing_preset_library(tmp_path):
    path = tmp_path / "presets.json"
    custom = eight_cameras()
    custom.cameras[0].name = "Front camera"
    path.write_text(json.dumps({"active": custom.name, "presets": {custom.name: custom.model_dump()}}))

    store = PresetStore(path)
    assert store.active == custom
    for name, input_count in (("ATEM Mini Pro / Pro ISO", 4), ("ATEM Mini Extreme (10 views)", 8)):
        store.activate(name)
        preset = store.active
        assert [camera.source for camera in preset.cameras] == list(range(1, input_count + 1))
        assert preset.cameras[0].crop == rect(0, .5, .25, .25)
        assert preset.cameras[-1].crop == rect(.75, .75 if input_count == 8 else .5, .25, .25)
        assert preset.preview_crop == rect(0, 0, .5, .5)
        assert preset.program_crop == rect(.5, 0, .5, .5)
        assert all(camera.role == "manual" for camera in preset.cameras)
        assert PresetStore(path).active == preset
    assert store.library.presets[custom.name] == custom


def test_brief_disconnection_disarms_before_another_tick(tmp_path):
    runtime, _, clock, state = setup(tmp_path)
    feed(runtime, clock, 0)
    runtime.director.set_mode("auto")
    runtime.arm()
    runtime.state_received(replace(state, connected=False, guard="test:1"))
    runtime.state_received(replace(state, guard="test:2"))
    assert not runtime.director.armed
    assert runtime.director.fault == "ATEM disconnected"
    assert runtime.director.program == 1


def test_live_timer_edit_preserves_manual_hold_and_current_detection(tmp_path):
    async def scenario():
        runtime, bridge, clock, state = setup(tmp_path)
        feed(runtime, clock, 0)
        runtime.director.set_mode("auto")
        runtime.arm()
        clock.now = .4
        manual = replace(state, program=3, guard="test:1", received=.4)
        runtime.state_received(manual)
        feed(runtime, clock, .5)
        updated = runtime.store.active.model_dump()
        updated["timing"].update(fixed=.6, min_shot=2.5)
        runtime.store.save(Preset.model_validate(updated))
        runtime.change_settings()
        assert runtime.epoch == 1
        assert runtime.video_health() is None
        assert runtime.director.armed
        assert runtime.director.timer == pytest.approx(1.)
        assert runtime.director.manual_until == pytest.approx(2.4)
        runtime.state_received(replace(manual, received=2.8))
        feed(runtime, clock, 2.85)
        assert runtime.dispatch is None
        feed(runtime, clock, 2.95)
        await runtime.dispatch
        assert bridge.calls == [("direct", 1, 3, "test:1")]
        assert PresetStore(runtime.store.path).active.timing.fixed == pytest.approx(.6)

    asyncio.run(scenario())


def test_sermon_timer_is_session_opt_in(tmp_path):
    async def scenario():
        runtime, bridge, clock, state = setup(tmp_path, sermon_timer=False)
        feed(runtime, clock, 0)
        runtime.director.set_mode("auto")
        runtime.arm()
        feed(runtime, clock, 1.2)
        assert runtime.director.armed
        assert runtime.director.status()["next_in"] is None
        assert runtime.dispatch is None

        runtime.director.set_sermon_timer(True)
        assert runtime.director.status()["next_in"] == pytest.approx(1.)
        feed(runtime, clock, 1.9)
        assert runtime.dispatch is None
        runtime.state_received(replace(state, received=2.25))
        feed(runtime, clock, 2.25)
        await runtime.dispatch
        assert bridge.calls == [("direct", 2, 1, "test:0")]

        runtime.director.pause()
        assert runtime.director.status()["next_in"] is None
        runtime.director.set_sermon_timer(False)
        assert not runtime.director.status()["sermon_timer"]

    asyncio.run(scenario())


def test_legacy_preset_keeps_interval_without_enabling_timer():
    legacy = sermon().model_dump()
    legacy["timing"].update(timed=True, interval_mode="fixed", fixed=27)
    preset = Preset.model_validate(legacy)
    assert preset.timing.fixed == 27
    assert "timed" not in preset.model_dump()["timing"]


def test_eight_camera_preset_and_disabled_input(tmp_path):
    preset = eight_cameras()
    assert [camera.source for camera in preset.cameras] == list(range(1, 9))
    assert preset.cameras[7].crop.x == .75
    runtime, _, clock, _ = setup(tmp_path)
    data = runtime.store.active.model_dump()
    data["cameras"][1]["active"] = False
    runtime.store.save(Preset.model_validate(data))
    runtime.change_settings()
    feed(runtime, clock, 0)
    assert runtime.director.eligibility[2].reason == "Input disabled"
    with pytest.raises(ValueError, match="not an enabled camera"):
        runtime.send("preview", 2)
    with pytest.raises(ValueError, match="disabled in the active preset"):
        runtime.send("cut")
    assert not PresetStore(runtime.store.path).active.cameras[1].active


def test_resume_explains_blocker_and_duplicate_arm_keeps_countdown(tmp_path):
    runtime, _, clock, state = setup(tmp_path)
    runtime.director.set_mode("auto")
    assert runtime.arm_blocker() == "Capture is stale"
    feed(runtime, clock, 0)
    runtime.state_received(replace(state, transitioning=True))
    assert runtime.arm_blocker() == "Wait for the switcher to finish"
    runtime.state_received(state)
    runtime.arm()
    deadline = runtime.director.timer
    clock.now = .25
    runtime.arm()
    assert runtime.director.timer == deadline


def test_auto_preview_stages_candidate_then_yields_to_operator(tmp_path):
    async def scenario():
        runtime, bridge, clock, state = setup(tmp_path)
        state = replace(state, preview=4)
        runtime.state_received(state)
        preset = runtime.store.active.model_dump()
        preset["timing"]["fixed"] = 4
        runtime.store.save(Preset.model_validate(preset))
        runtime.change_settings()
        feed(runtime, clock, 0)
        runtime.director.set_mode("auto")
        runtime.arm()
        runtime.set_auto_preview(True)
        feed(runtime, clock, .1)
        await runtime.dispatch
        assert bridge.calls == [("preview", 2, 1, "test:0")]
        assert runtime.director.program == 1
        runtime.state_received(replace(state, preview=2, received=.2))
        assert not runtime.preview_held
        runtime.state_received(replace(state, preview=3, received=.3))
        assert runtime.preview_held
        feed(runtime, clock, .4)
        assert runtime.dispatch is None
        assert len(bridge.calls) == 1

    asyncio.run(scenario())
