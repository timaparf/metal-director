from dataclasses import replace

import cv2
import numpy as np
import pytest

from director.detect import Box, checked_exposure, measure_exposure
from director.engine import assess
from director.stability import CameraMotion
from test_director import fixture, observations, tick


def test_background_motion_ignore_speaker_and_reset_on_rewind():
    texture = np.random.default_rng(143).integers(0, 256, (144, 256, 3), dtype=np.uint8)
    speaker = Box(.36, .1, .28, .8, .95)
    still = texture.copy()
    still[15:128, 93:163] = 0
    person_moved = texture.copy()
    person_moved[15:128, 93:163] = (100, 80, 220)
    moved = cv2.warpAffine(person_moved, np.float32([[1, 0, 9], [0, 1, 6]]), (256, 144))
    tracker = CameraMotion()

    assert tracker.measure(still, speaker, 0, 0, "tile") is None
    assert tracker.measure(person_moved, speaker, .1, .1, "tile") < .01
    assert tracker.measure(moved, speaker, .2, .2, "tile") > .25
    assert tracker.measure(still, speaker, .3, 0, "tile") is None
    assert tracker.measure(still, speaker, .4, .1, "tile") < .01


def test_stability_is_unverified_when_background_has_no_features():
    tracker = CameraMotion()
    blank = np.zeros((144, 256, 3), dtype=np.uint8)
    tracker.measure(blank, None, 0, 0, "tile")
    assert tracker.measure(blank, None, .1, .1, "tile") is None
    for sample in (.2, .3, .4, .5):
        tracker.measure(blank, None, sample, sample, "tile")
    assert not tracker.background_still


def test_low_texture_background_can_look_steady_without_a_motion_estimate():
    tracker = CameraMotion()
    wall = np.tile(np.linspace(100, 160, 256, dtype=np.uint8), (144, 1))
    pixels = cv2.cvtColor(wall, cv2.COLOR_GRAY2BGR)
    for sample in (0, .1, .2, .3, .4, .5):
        assert tracker.measure(pixels, None, sample, sample, "tile") is None
    assert tracker.background_still
    shifted = cv2.warpAffine(pixels, np.float32([[1, 0, 20], [0, 1, 0]]), (256, 144))
    tracker.measure(shifted, None, .6, .6, "tile")
    assert not tracker.background_still


def test_shake_blocks_candidate_and_triggers_framing_fallback():
    director, clock = fixture(timed=False)
    shots = observations()
    for time in (0, .3):
        tick(director, clock, time, shots)
    shots[1] = replace(shots[1], motion=35)
    shots[2] = replace(shots[2], motion=30)
    shots[3] = replace(shots[3], motion=1)
    assert tick(director, clock, .5, shots) is None
    assert not director.eligibility[2].eligible
    assert director.shot_quality[1].stability == "moving"
    cut = tick(director, clock, 1.05, shots)
    assert (cut.source, cut.reason) == (3, "Camera shake or fast movement")


def test_too_little_headroom_and_disabled_motion_limit():
    director, _ = fixture(timed=False)
    cam = director.preset.cameras[0]
    shot = observations()[1]
    shot = replace(shot, face=replace(shot.face, y=.01), motion=50)
    result = assess(cam, shot, .025)
    assert result.framing == "Too little headroom"
    assert result.stability == "moving"
    cam.motion_limit = 0
    assert assess(cam, shot, .025).stability == "off"


def test_intermittent_stability_measurements_keep_badge_without_masking_movement():
    director, clock = fixture(timed=False)
    shots = observations()
    shots[1] = replace(shots[1], motion=2.)
    tick(director, clock, 0., shots)
    shots[1] = replace(shots[1], motion=None)
    for at in (.2, .8, 1.4):
        tick(director, clock, at, shots)
        assert director.shot_quality[1].stability == "looks steady"
    tick(director, clock, 1.6, shots)
    assert director.shot_quality[1].stability == "unverified"
    shots[1] = replace(shots[1], background_still=True)
    tick(director, clock, 1.8, shots)
    shots[1] = replace(shots[1], motion=30, background_still=False)
    tick(director, clock, 2., shots)
    assert director.shot_quality[1].stability == "moving"
    shots[1] = replace(shots[1], motion=None)
    tick(director, clock, 2.2, shots)
    assert director.shot_quality[1].stability == "unverified"


@pytest.mark.parametrize(("level", "expected"), [(20, "dark"), (250, "bright"), (128, "ok")])
def test_exposure_ignores_multiview_label_and_tally(level, expected):
    pixels = np.full((144, 256, 3), level, dtype=np.uint8)
    pixels[:8] = (80, 190, 30)
    pixels[109:, 40:210] = 255 - level
    assert measure_exposure(pixels) == expected
    pixels[30:93, 35:210] = 128
    assert measure_exposure(pixels) == "ok"


def test_clipped_background_is_too_bright_even_with_a_dark_subject():
    pixels = np.full((144, 256, 3), 253, dtype=np.uint8)
    pixels[:, 71:157] = 55
    assert measure_exposure(pixels) == "bright"
    pixels[:, 160:] = 222
    assert measure_exposure(pixels) == "ok"


def test_dark_face_can_flag_a_shot_with_a_well_lit_background():
    director, _ = fixture()
    camera = director.preset.cameras[0]
    camera.check_exposure = True
    pixels = np.full((144, 256, 3), 140, dtype=np.uint8)
    face = Box(.25, .34, .125, .25, .85)
    pixels[49:85, 64:96] = 50

    assert measure_exposure(pixels) == "ok"
    assert checked_exposure(pixels, camera, replace(face, score=.3)) == "ok"
    assert checked_exposure(pixels, camera, face) == "dark"
    camera.dark_face_limit = 45
    assert checked_exposure(pixels, camera, face) == "ok"
    camera.dark_face_limit = 0
    assert checked_exposure(pixels, camera, face) == "ok"
    camera.check_exposure = False
    assert checked_exposure(pixels, camera, face) is None


@pytest.mark.parametrize("exposure", ["dark", "bright"])
def test_program_exposure_fallback_and_stable_return(exposure):
    director, clock = fixture(timed=False)
    director.preset.cameras[0].check_exposure = True
    director.preset.cameras[1].check_exposure = True
    shots = observations()
    shots[1] = replace(shots[1], exposure="ok")
    tick(director, clock, 0, shots)
    tick(director, clock, .3, shots)
    shots[1] = replace(shots[1], exposure=exposure)
    shots[2] = replace(shots[2], exposure=exposure)
    assert tick(director, clock, .5, shots) is None
    assert not director.eligibility[2].eligible
    reason = f"Image too {exposure}"
    assert director.eligibility[2].reason == reason
    assert tick(director, clock, .8, shots) is None
    cut = tick(director, clock, 1.1, shots)
    assert (cut.source, cut.kind, cut.reason) == (3, "framing", reason)
    director.program_changed(3, cut)
    assert tick(director, clock, 1.4, shots) is None
    shots[1] = replace(shots[1], exposure="ok")
    assert tick(director, clock, 2., shots) is None
    assert tick(director, clock, 3., shots) is None
    assert tick(director, clock, 3.9, shots) is None
    cut = tick(director, clock, 4.1, shots)
    assert (cut.source, cut.kind) == (1, "return")


def test_exposure_excludes_timed_candidate_even_with_framing_protection_off():
    director, clock = fixture(framing=False, interval_mode="fixed", fixed=1, wide_interval_multiplier=0)
    shots = observations()
    shots[2] = replace(shots[2], exposure="bright")
    assert not director.preset.cameras[1].check_exposure
    tick(director, clock, 0., shots)
    assert tick(director, clock, .3, shots) is None
    assert director.eligibility[2].eligible
    director.preset.cameras[1].check_exposure = True
    assert tick(director, clock, 1.1, shots) is None
    assert director.reason == "Timer expired. No eligible alternate."
    shots[2] = replace(shots[2], exposure="ok")
    assert tick(director, clock, 1.2, shots) is None
    assert tick(director, clock, 1.6, shots).source == 2
